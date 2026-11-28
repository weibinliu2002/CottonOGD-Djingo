#!/usr/bin/env python3
"""Build per-group protein FASTA files for MEME.

Two group families are produced, each group completely independent:

* iTAK: per-genome groups for each TF/TR/Kinase family and subfamily.
  Classification rows come from the workflow's
  ``annotation/itak/tf_classification.txt`` when present, otherwise from the
  legacy iTAK result directory (``<species>.pro/tf_classification.txt``).
* OrthoFinder: one group per orthogroup, reusing
  ``Orthogroup_Sequences/OG*.fa`` unchanged.

The script is idempotent: every run rebuilds the group tree under ``--out``
(only files created by this script are touched, never outside that directory).

Output::

    <out>/groups.tsv          manifest consumed by the MEME rule
    <out>/groups.meta.json    counts / skipped groups
    <out>/groups.done         sentinel

Group FASTA headers keep the original protein ID.  iTAK headers are prefixed
with the genome id (``>{species}|{gene_id}``) because families are pooled
across genomes; OrthoFinder headers are already species-prefixed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - workflow venv always has PyYAML
    yaml = None

HEADER = [
    "group_id", "kind", "group_type", "category", "family", "subfamily",
    "species", "species_count", "sequence_count", "fasta", "sequence_source",
]

_SAFE_RE = re.compile(r"[^A-Za-z0-9_.-]+")
_CDS_RE = re.compile(r"_cds_\d+$")
_VERSION_RE = re.compile(r"\.\d+$")


def log(msg: str) -> None:
    print(msg, flush=True)


def slug(text: str, *, limit: int = 60) -> str:
    """Filesystem/wildcard-safe slug; collisions are avoided by a hash."""
    text = str(text or "").strip()
    safe = _SAFE_RE.sub("_", text).strip("._-") or "x"
    safe = safe[:limit]
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return f"{safe}__{digest}"


def clean_group_id(name: str) -> str:
    """Filesystem-safe group id using only the family/subfamily name."""
    name = str(name or "").strip()
    safe = _SAFE_RE.sub("_", name).strip("._-") or "x"
    return safe


def resolve_path(base_dir: str, path: str) -> str:
    path = os.path.expanduser(str(path))
    return path if os.path.isabs(path) else os.path.join(base_dir, path)


def load_samples(samples_file: str, base_dir: str) -> list[dict]:
    with open(samples_file, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    entries = data.get("samples", []) if isinstance(data, dict) else data
    out = []
    for item in entries or []:
        if not item or not item.get("id"):
            continue
        if not item.get("enabled", True):
            continue
        sample = dict(item)
        sample["id"] = str(sample["id"])
        for key in ("genome", "gff", "protein", "transcripts", "cds", "metadata"):
            if sample.get(key):
                sample[key] = resolve_path(base_dir, sample[key])
        out.append(sample)
    return out


# ---------------------------------------------------------------------------
# iTAK classification
# ---------------------------------------------------------------------------
def _classification_candidates(species: str, results_genome: str,
                               legacy_dir: str, legacy_dirname: str):
    yield os.path.join(results_genome, species, "annotation", "itak",
                       "tf_classification.txt")
    if legacy_dir:
        dirname = legacy_dirname.format(species=species)
        yield os.path.join(legacy_dir, dirname, "tf_classification.txt")


def find_classification(species: str, results_genome: str, legacy_dir: str,
                        legacy_dirname: str) -> str:
    for path in _classification_candidates(species, results_genome,
                                           legacy_dir, legacy_dirname):
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    return ""


def find_kinase_classification(species: str, results_genome: str,
                                legacy_dir: str, legacy_dirname: str) -> str:
    paths = [os.path.join(results_genome, species, "annotation", "itak",
                          "shiu_classification.txt")]
    if legacy_dir:
        paths.append(os.path.join(legacy_dir, legacy_dirname.format(species=species),
                                  "shiu_classification.txt"))
    return next((p for p in paths if os.path.exists(p) and os.path.getsize(p) > 0), "")


def read_classification(path: str):
    """Yield (gene_id, family, category, subfamily).

    Legacy iTAK ``tf_classification.txt`` columns:
        gene_id, family/class, TF|TR, subclass
    The subclass often reads ``family->subfamily``; only the right-hand side
    is used as the subfamily name.
    """
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            row = line.rstrip("\n").split("\t")
            if len(row) < 2 or not row[0].strip():
                continue
            gene_id = row[0].strip()
            family = row[1].strip() if len(row) > 1 else ""
            category = row[2].strip() if len(row) > 2 else "TF"
            raw_sub = row[3].strip() if len(row) > 3 else family
            subfamily = raw_sub.split("->")[-1].strip() or family
            if not family:
                continue
            yield gene_id, family, category or "TF", subfamily


def read_kinase_classification(path: str):
    """Yield kinase rows from iTAK shiu_classification.txt."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            row = line.rstrip("\n").split("\t")
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                yield row[0].strip(), row[1].strip(), "kinase", row[1].strip()


def id_candidates(gene_id: str):
    """Yield plausible protein IDs for an iTAK classification row.

    Some annotations classify transcripts whose FASTA headers only carry the
    gene-level ID (e.g. wanted ``Chr01000230.1_cds_7`` vs header
    ``Chr01000230.1``), and vice versa; yield both the ID as-is and stripped
    variants so either side can match.
    """
    seen = set()

    def emit(value: str):
        if value and value not in seen:
            seen.add(value)
            yield value

    yield from emit(gene_id)
    cds = _CDS_RE.sub("", gene_id)
    yield from emit(cds)
    version = _VERSION_RE.sub("", gene_id)
    yield from emit(version)
    version2 = _VERSION_RE.sub("", cds)
    if version2 not in {gene_id, cds, version}:
        yield from emit(version2)


def protein_fasta(species: str, sample: dict, results_genome: str,
                  legacy_dir: str, legacy_dirname: str) -> str:
    """Return the smallest FASTA that already contains iTAK sequences.

    iTAK writes ``tf_sequence.fasta`` after selecting the proteins it
    classified. Reading that file avoids scanning the complete
    ``sequences/pro.fa`` for every species. The old ``tf.fa`` name is accepted
    as a compatibility fallback for legacy results.
    """
    current_itak = os.path.join(
        results_genome, species, "annotation", "itak", "tf_sequence.fasta"
    )
    if os.path.exists(current_itak) and os.path.getsize(current_itak) > 0:
        return current_itak
    if legacy_dir:
        legacy_root = os.path.join(legacy_dir, legacy_dirname.format(species=species))
        for name in ("tf_sequence.fasta", "tf.fa"):
            tf_path = os.path.join(legacy_root, name)
            if os.path.exists(tf_path) and os.path.getsize(tf_path) > 0:
                return tf_path

    path = os.path.join(results_genome, species, "sequences", "pro.fa")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    path = os.path.join(results_genome, species, "longest", "pro_longest.fasta")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    for key in ("protein", "transcripts", "cds"):
        candidate = sample.get(key)
        if candidate and os.path.exists(candidate) and os.path.getsize(candidate) > 0:
            return candidate
    return ""


def build_id_alias(wanted: set[str]) -> dict[str, str]:
    """Map every candidate form of a classification ID to that ID.

    Bridges ID-shape differences between the classification table and the
    FASTA headers (gene-level ``Chr01000230.1`` vs transcript-level
    ``Chr01000230.1_cds_7``).  Exact IDs are included; on collision the first
    classification row in iteration order wins.
    """
    alias: dict[str, str] = {}
    for gene_id in wanted:
        for candidate in id_candidates(gene_id):
            alias.setdefault(candidate, gene_id)
    return alias


def index_needed_sequences(path: str, wanted: set[str]) -> dict[str, str]:
    """Read a FASTA once, keeping only IDs needed for this genome."""
    found: dict[str, str] = {}
    if not wanted:
        return found
    alias = build_id_alias(wanted)
    alias_lower = {k.lower(): v for k, v in alias.items()}
    header, chunks = "", []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            if line.startswith(">"):
                if header:
                    _keep_sequence(found, header, chunks, alias, alias_lower)
                header, chunks = line[1:].strip(), []
            else:
                chunks.append(line.strip())
        if header:
            _keep_sequence(found, header, chunks, alias, alias_lower)
    return found


def _keep_sequence(found, header, chunks, alias, alias_lower):
    seq = "".join(chunks)
    if not seq:
        return
    first = header.split()[0]
    key = alias.get(first)
    if key is None:
        key = alias_lower.get(first.lower())
    if key is None:
        for candidate in id_candidates(first):
            key = alias.get(candidate) or alias_lower.get(candidate.lower())
            if key is not None:
                break
    if key is not None and key not in found:
        found[key] = seq


def prepare_itak(args, samples) -> tuple[list[dict], dict]:
    results_genome = os.path.abspath(args.results_genome)
    staging = os.path.join(args.out, "_staging")
    os.makedirs(staging, exist_ok=True)

    group_meta: dict[str, dict] = {}
    skipped = {"no_classification": [], "no_protein": [], "unmatched": 0}
    genome_hits = 0

    for sample in samples:
        species = sample["id"]
        class_path = find_classification(species, results_genome,
                                         args.itak_legacy_dir,
                                         args.itak_legacy_dirname)
        if not class_path:
            skipped["no_classification"].append(species)
            continue
        prot_path = protein_fasta(
            species, sample, results_genome,
            args.itak_legacy_dir, args.itak_legacy_dirname,
        )
        kinase_path = find_kinase_classification(
            species, results_genome, args.itak_legacy_dir, args.itak_legacy_dirname)
        if not prot_path:
            skipped["no_protein"].append(species)
            continue

        rows = list(read_classification(class_path))
        if kinase_path:
            rows.extend(read_kinase_classification(kinase_path))
        allowed_categories = {value.strip().lower() for value in
                              args.itak_categories.split(",") if value.strip()}
        if allowed_categories:
            rows = [row for row in rows if row[2].strip().lower() in allowed_categories]
        if not rows:
            skipped["no_classification"].append(species)
            continue
        # Map every classification ID to its FASTA header (the header ID is
        # authoritative; alias bridging handles ID-shape differences such as
        # gene-level vs `_cds_N` transcript-level IDs).
        wanted_rows = {gene for gene, *_ in rows}
        sequences = index_needed_sequences(prot_path, wanted_rows)
        kinase_ids = {gene for gene, _, category, _ in rows
                      if category.lower() == "kinase"}
        if kinase_ids:
            kinase_fasta = os.path.join(
                results_genome, species, "annotation", "itak", "kinase_sequence.fasta")
            if os.path.exists(kinase_fasta):
                sequences.update(index_needed_sequences(kinase_fasta, kinase_ids))
        if not sequences:
            skipped["no_protein"].append(species)
            continue

        # group_id -> [(gene_id, sequence)]
        per_group: dict[str, list[tuple[str, str]]] = {}
        group_info: dict[str, dict] = {}
        for gene_id, family, category, subfamily in rows:
            seq = sequences.get(gene_id)
            if not seq:
                skipped["unmatched"] += 1
                continue
            if args.itak_family:
                # Per-genome group: iTAK is displayed per genome, so each
                # genome runs its own family group (no pooled group here).
                gid = clean_group_id(family)
                per_group.setdefault(gid, []).append((gene_id, seq))
                group_info.setdefault(gid, {
                    "kind": "itak", "group_type": "family",
                    "category": category, "family": family,
                    "subfamily": "", "species": species,
                })
            if args.itak_subfamily:
                gid = clean_group_id(f"{family}_{subfamily}")
                per_group.setdefault(gid, []).append((gene_id, seq))
                group_info.setdefault(gid, {
                    "kind": "itak", "group_type": "subfamily",
                    "category": category, "family": family,
                    "subfamily": subfamily, "species": species,
                })

        for gid, rows_ in per_group.items():
            # `@@` cannot appear in a group id, so globbing later cannot
            # confuse one group with another whose id shares a prefix.
            path = os.path.join(staging, f"{gid}@@{slug(species)}.fa")
            with open(path, "w", encoding="utf-8") as fh:
                for gene_id, seq in rows_:
                    fh.write(f">{species}|{gene_id}\n")
                    fh.write(_wrap(seq))
            meta = group_meta.setdefault(gid, dict(
                group_info[gid], species_set=set(), count=0,
                source=class_path))
            meta["species_set"].add(species)
            meta["count"] += len(rows_)
        genome_hits += 1

    manifest = _finalise_groups(args.out, staging, group_meta,
                                min_sequences=args.itak_min_sequences)
    meta = {
        "datasets": genome_hits,
        "groups": len(manifest),
        "skipped": skipped,
    }
    return manifest, meta


# ---------------------------------------------------------------------------
# OrthoFinder
# ---------------------------------------------------------------------------
def locate_orthofinder_dir(path: str) -> str:
    """Accept Results_* dir or a parent; return Orthogroup_Sequences dir."""
    path = os.path.abspath(path)
    if os.path.basename(path) == "Orthogroup_Sequences" and os.path.isdir(path):
        return path
    direct = os.path.join(path, "Orthogroup_Sequences")
    if os.path.isdir(direct):
        return direct
    candidates = []
    for root, dirs, _ in os.walk(path):
        if root.count(os.sep) - path.count(os.sep) > 3:
            dirs[:] = []
            continue
        if "Orthogroup_Sequences" in dirs:
            candidates.append(os.path.join(root, "Orthogroup_Sequences"))
    if not candidates:
        return ""
    # Prefer the newest result directory.
    return max(candidates, key=os.path.getmtime)


def count_fasta(path: str) -> tuple[int, int, int]:
    count = residues = longest = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line or line.startswith(";"):
                continue
            if line.startswith(">"):
                count += 1
            else:
                n = len(line.strip())
                residues += n
                longest = max(longest, n)
    return count, residues, longest


def prepare_orthofinder(args) -> tuple[list[dict], dict]:
    root = locate_orthofinder_dir(args.orthofinder_dir)
    if not root:
        return [], {"error": f"Orthogroup_Sequences not found under {args.orthofinder_dir}"}
    files = sorted(f for f in os.listdir(root) if f.endswith(".fa"))
    if args.orthofinder_max_groups > 0:
        files = files[:args.orthofinder_max_groups]
    if args.orthofinder_shard_count > 1:
        files = [f for i, f in enumerate(files)
                 if i % args.orthofinder_shard_count == args.orthofinder_shard_index]
    if not files:
        return [], {"orthofinder_dir": root, "groups": 0,
                    "note": "no OG FASTA selected"}

    groups_dir = os.path.join(args.out, "groups")
    os.makedirs(groups_dir, exist_ok=True)
    manifest = []
    skipped_small = skipped_large = 0
    for name in files:
        og = os.path.splitext(name)[0]
        src = os.path.join(root, name)
        count, residues, longest = count_fasta(src)
        if count < args.orthofinder_min_sequences:
            skipped_small += 1
            continue
        if args.orthofinder_max_sequences > 0 and count > args.orthofinder_max_sequences:
            skipped_large += 1
            continue
        gid = f"og_{slug(og)}"
        gdir = os.path.join(groups_dir, gid)
        os.makedirs(gdir, exist_ok=True)
        dst = os.path.join(gdir, "sequences.fa")
        if os.path.lexists(dst):
            os.remove(dst)
        os.symlink(os.path.relpath(src, gdir), dst)
        manifest.append({
            "group_id": gid, "kind": "orthofinder", "group_type": "og",
            "category": "", "family": og, "subfamily": "",
            "species_count": 0, "sequence_count": count,
            "fasta": os.path.relpath(dst, args.out),
            "sequence_source": src,
        })
    meta = {
        "orthofinder_dir": root,
        "groups": len(manifest),
        "skipped_small": skipped_small,
        "skipped_large": skipped_large,
    }
    return manifest, meta


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def _wrap(seq: str, width: int = 60) -> str:
    return "\n".join(seq[i:i + width] for i in range(0, len(seq), width)) + "\n"


def _finalise_groups(out: str, staging: str, group_meta: dict,
                     *, min_sequences: int) -> list[dict]:
    groups_dir = os.path.join(out, "groups")
    os.makedirs(groups_dir, exist_ok=True)
    manifest = []
    skipped = 0
    for gid in sorted(group_meta):
        meta = group_meta[gid]
        paths = sorted(
            os.path.join(staging, f) for f in os.listdir(staging)
            if f.startswith(gid + "@@") and f.endswith(".fa")
        )
        if meta["count"] < min_sequences:
            skipped += 1
            continue
        gdir = os.path.join(groups_dir, gid)
        os.makedirs(gdir, exist_ok=True)
        dst = os.path.join(gdir, "sequences.fa")
        tmp = dst + ".tmp"
        with open(tmp, "w", encoding="utf-8") as out_fh:
            for path in paths:
                with open(path, "r", encoding="utf-8") as in_fh:
                    shutil.copyfileobj(in_fh, out_fh)
        os.replace(tmp, dst)
        manifest.append({
            "group_id": gid,
            "kind": meta["kind"],
            "group_type": meta["group_type"],
            "category": meta["category"],
            "family": meta["family"],
            "subfamily": meta["subfamily"],
            "species": meta.get("species", ""),
            "species_count": len(meta["species_set"]),
            "sequence_count": meta["count"],
            "fasta": os.path.relpath(dst, out),
            "sequence_source": meta["source"],
        })
    if skipped:
        log(f"[meme] skipped {skipped} iTAK group(s) with < {min_sequences} sequences")
    return manifest


def write_manifest(out: str, manifest: list[dict]) -> None:
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "groups.tsv")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\t".join(HEADER) + "\n")
        for row in manifest:
            fh.write("\t".join(str(row.get(k, "")) for k in HEADER) + "\n")
    os.replace(tmp, path)


def reset_output(out: str) -> None:
    """Remove only the subtrees this script owns, then recreate them."""
    for sub in ("groups", "_staging"):
        path = os.path.join(out, sub)
        if os.path.isdir(path):
            shutil.rmtree(path)
    os.makedirs(out, exist_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Prepare MEME group FASTA files")
    ap.add_argument("--base-dir", default=os.getcwd())
    ap.add_argument("--samples", default="samples.yaml")
    ap.add_argument("--species", default="",
                    help="optional comma-separated species ids to restrict")
    ap.add_argument("--results-genome", default="results/genome")
    ap.add_argument("--out", required=True)
    ap.add_argument("--itak", dest="itak", action="store_true", default=True)
    ap.add_argument("--no-itak", dest="itak", action="store_false")
    ap.add_argument("--itak-family", action="store_true", default=True)
    ap.add_argument("--no-itak-family", dest="itak_family", action="store_false")
    ap.add_argument("--itak-subfamily", action="store_true", default=True)
    ap.add_argument("--no-itak-subfamily", dest="itak_subfamily",
                    action="store_false")
    ap.add_argument("--itak-legacy-dir",
                    default="/data/wbliu/data/CottonOGD/iTAK/iTAK_result")
    ap.add_argument("--itak-legacy-dirname", default="{species}.pro")
    ap.add_argument("--itak-min-sequences", type=int, default=3)
    ap.add_argument("--itak-categories", default="TF",
                    help="Comma-separated iTAK categories to process")
    ap.add_argument("--orthofinder", action="store_true", default=False)
    ap.add_argument("--orthofinder-dir", default="")
    ap.add_argument("--orthofinder-min-sequences", type=int, default=3)
    ap.add_argument("--orthofinder-max-sequences", type=int, default=0)
    ap.add_argument("--orthofinder-max-groups", type=int, default=0)
    ap.add_argument("--orthofinder-shard-index", type=int, default=0)
    ap.add_argument("--orthofinder-shard-count", type=int, default=1)
    ap.add_argument("--force", action="store_true",
                    help="rebuild even when groups.done already exists")
    args = ap.parse_args()

    args.out = os.path.abspath(resolve_path(args.base_dir, args.out))
    args.results_genome = resolve_path(args.base_dir, args.results_genome)
    done = os.path.join(args.out, "groups.done")
    if os.path.exists(done) and not args.force:
        log(f"[meme] groups already prepared: {done}")
        return 0

    if yaml is None:
        raise RuntimeError("PyYAML is required to read samples.yaml")
    samples_path = resolve_path(args.base_dir, args.samples)
    samples = load_samples(samples_path, args.base_dir)
    if args.species:
        wanted = {x.strip() for x in args.species.split(",") if x.strip()}
        samples = [s for s in samples if s["id"] in wanted]
        missing = sorted(wanted - {s["id"] for s in samples})
        if missing:
            log(f"[meme] species not enabled in samples: {', '.join(missing)}")
    if not samples:
        log("[meme] no enabled samples")
        return 3

    reset_output(args.out)
    manifest: list[dict] = []
    meta: dict = {"samples": len(samples), "itak": {}, "orthofinder": {}}

    if args.itak:
        rows, itak_meta = prepare_itak(args, samples)
        manifest.extend(rows)
        meta["itak"] = itak_meta
    if args.orthofinder:
        if not args.orthofinder_dir:
            log("[meme] orthofinder requested but --orthofinder-dir is empty")
            return 4
        rows, of_meta = prepare_orthofinder(args)
        manifest.extend(rows)
        meta["orthofinder"] = of_meta

    # Remove staging before writing the manifest so a rerun starts clean.
    staging = os.path.join(args.out, "_staging")
    if os.path.isdir(staging):
        shutil.rmtree(staging)

    write_manifest(args.out, manifest)
    meta["groups"] = len(manifest)
    meta["sequences"] = sum(int(r["sequence_count"]) for r in manifest)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "groups.meta.json"), "w",
              encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    with open(done, "w", encoding="utf-8") as fh:
        fh.write(f"groups={len(manifest)}\n")
    log(f"[meme] prepared {len(manifest)} groups, "
        f"{meta['sequences']} sequences -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())