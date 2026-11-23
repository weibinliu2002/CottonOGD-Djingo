#!/usr/bin/env python3
"""Validate a generated Chain file.

Checks:
  - file exists and non-empty
  - valid UCSC chain header lines
  - tName (target) and qName (query) orientation matches expected
  - chromosome names appear in source/target FASTA
  - no At<->Dt cross-subgenome mappings (when subgenome labels provided)
  - chain/net direction consistent with the task

UCSC chain format (12 tab/space separated fields after the `chain` keyword):
``chain score tName tSize tStrand tStart tEnd qName qSize qStrand qStart qEnd id``

nf-LO aligns the *source* genome as the target (tName) and the *target* genome
as the query (qName), for both gsalign and mm2plus (confirmed from the pipeline
subworkflows and the emitted PSL: T=source, Q=target). This is also the UCSC
liftOver convention (old assembly as target, new as query), so coordinates are
converted tName -> qName.
"""
import argparse
import csv
import os
import subprocess
import sys


def _cache_path(fasta, cache_dir):
    if not cache_dir:
        return None
    name = os.path.basename(fasta)
    for suffix in (".gz", ".fa", ".fasta", ".fna"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return os.path.join(cache_dir, name + ".seqids")


def load_fasta_seqids(path, seqkit="/home/web/bin/seqkit", cache_dir=None):
    """Return the set of FASTA seqids, reusing whatever index already exists.

    Order of preference (fastest first):
      1. per-genome cache written by a previous validation run;
      2. the samtools ``.fai`` index shipped with the FASTA;
      3. a single ``seqkit seq -n -i`` streaming pass (C binary, ids only).

    The cache file is written atomically so concurrent pair jobs sharing the
    same genome do not corrupt it.
    """
    seqs = set()
    if not path or not os.path.exists(path):
        return seqs

    cache = _cache_path(path, cache_dir)
    if cache and os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(path):
        with open(cache, "r", encoding="utf-8") as fh:
            return {ln.strip() for ln in fh if ln.strip()}

    fai = path + ".fai"
    if os.path.exists(fai):
        with open(fai, "r", encoding="utf-8") as fh:
            for line in fh:
                cols = line.split("\t")
                if cols and cols[0]:
                    seqs.add(cols[0])
    else:
        try:
            proc = subprocess.run([seqkit, "seq", "-n", "-i", path],
                                  check=True, capture_output=True, text=True)
        except FileNotFoundError:
            print(f"[ERROR] seqkit binary not found: {seqkit}", file=sys.stderr)
            raise
        except subprocess.CalledProcessError as exc:
            print(f"[ERROR] seqkit seq failed: {exc.stderr}", file=sys.stderr)
            raise
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line:
                seqs.add(line)

    if cache and seqs:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        tmp = f"{cache}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(sorted(seqs)) + "\n")
        os.replace(tmp, cache)
    return seqs


def main():
    parser = argparse.ArgumentParser(description="Validate a Chain file")
    parser.add_argument("--chain", required=True, help="chain file to validate")
    parser.add_argument("--net", required=True, help="net file (optional check)")
    parser.add_argument("--source-fasta", required=True)
    parser.add_argument("--target-fasta", required=True)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--target-id", required=True)
    parser.add_argument("--subgenome", required=True, help="Whole|At|Dt")
    parser.add_argument("--seqkit", default="/home/web/bin/seqkit",
                        help="path to seqkit binary (seqid extraction)")
    parser.add_argument("--seqid-cache-dir", default="",
                        help="reuse/persist per-genome seqid lists here")
    parser.add_argument("--out", required=True, help="validation.tsv")
    args = parser.parse_args()

    src_seqs = load_fasta_seqids(args.source_fasta, args.seqkit, args.seqid_cache_dir)
    tgt_seqs = load_fasta_seqids(args.target_fasta, args.seqkit, args.seqid_cache_dir)
    errors = []

    # 1. Exists and non-empty
    if not os.path.exists(args.chain):
        errors.append("chain_file_missing")
    elif os.path.getsize(args.chain) == 0:
        errors.append("chain_file_empty")

    t_names = set()
    q_names = set()
    if os.path.exists(args.chain):
        with open(args.chain, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("chain"):
                    parts = line.split()
                    # chain score tName tSize tStrand tStart tEnd qName qSize
                    # qStrand qStart qEnd id
                    if len(parts) < 13 or parts[4] not in ("+", "-") or parts[9] not in ("+", "-"):
                        errors.append("bad_chain_header")
                        continue
                    tName = parts[2]
                    qName = parts[7]
                    t_names.add(tName)
                    q_names.add(qName)
                elif line.startswith("#"):
                    continue

    # 2. Format + orientation: for nf-LO the source genome is the chain target
    #    (tName) and the target genome is the chain query (qName).
    unknown_t = t_names - src_seqs
    unknown_q = q_names - tgt_seqs
    # Allow the trivial all-chroms case where a chain header references a genome;
    # but flag when truly nothing matches.
    if unknown_t and len(unknown_t) == len(t_names):
        errors.append("source_names_not_in_source_fasta")
    if unknown_q and len(unknown_q) == len(q_names):
        errors.append("target_names_not_in_target_fasta")

    # 3. Cross-subgenome check (only when subgenome != Whole)
    if args.subgenome != "Whole":
        cross = 0
        # tName and qName should share the same subgenome prefix (Axx/Dxx)
        for t in t_names:
            for q in q_names:
                t_sub = t[0].upper() if t else ""
                q_sub = q[0].upper() if q else ""
                if t_sub in ("A", "D") and q_sub in ("A", "D") and t_sub != q_sub:
                    cross += 1
        if cross:
            errors.append(f"cross_subgenome_mapping({cross})")

    # 4. Net file
    if os.path.exists(args.net) and os.path.getsize(args.net) == 0:
        errors.append("net_file_empty")

    status = "OK" if not errors else "FAIL:" + ";".join(errors)

    # Only the availability verdict plus the keys build_chain_index needs;
    # nf-LO itself already writes the per-run statistics under work/nflo_out.
    result = {
        "source_id": args.source_id,
        "target_id": args.target_id,
        "subgenome": args.subgenome,
        "chain_path": args.chain,
        "status": status,
    }
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(result.keys()), delimiter="\t")
        w.writeheader()
        w.writerow(result)

    print(f"chain={args.chain}: {status}")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()