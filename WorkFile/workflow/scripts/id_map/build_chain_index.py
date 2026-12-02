#!/usr/bin/env python3
"""Build the unified chain index table from validated chain outputs.

Reads per-pair validation.tsv files plus registry data and emits a single
chain_index.tsv ready to be consumed by the CottonOGD web service.
"""
import argparse
import csv
import os
import re


def load_registry(path):
    reg = {}
    if not os.path.exists(path):
        return reg
    with open(path, "r", encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            reg[row["genome_id"]] = row
    return reg


def main():
    parser = argparse.ArgumentParser(description="Build chain index")
    parser.add_argument("--registry", required=True, help="genome_registry.tsv")
    parser.add_argument("--pairs-tsv", required=True, help="liftover pairs TSV")
    parser.add_argument("--chain-root", required=True, help="results/id_map/chain")
    parser.add_argument("--out", required=True, help="chain_index.tsv")
    parser.add_argument("--nflo-version", default="1.8.8")
    parser.add_argument("--aligner", default="",
                        help="legacy override: use this aligner for every pair")
    parser.add_argument("--same-species-aligner", default="gsalign")
    parser.add_argument("--different-species-aligner", default="mm2plus")
    args = parser.parse_args()

    registry = load_registry(args.registry)

    def species_key(genome_id, record):
        species = " ".join((record.get("species") or "").casefold().split())
        if species:
            return species
        match = re.match(r"^([A-Za-z]+\.[A-Za-z]+)", genome_id)
        return match.group(1).casefold() if match else ""

    rows = []
    with open(args.pairs_tsv, "r", encoding="utf-8") as fh:
        for pair in csv.DictReader(fh, delimiter="\t"):
            src = pair["source_id"]
            tgt = pair["target_id"]
            species = pair["species"]

            src_reg = registry.get(src, {})
            tgt_reg = registry.get(tgt, {})

            pair_dir = f"{src}_to_{tgt}"

            # Whole-genome alignment only (no At/Dt split): chain lives under
            # chain_root/{src}_to_{tgt}/Whole/, indexed by fasta_path from the
            # registry built by prepare_genome_pairs.
            sub_label = "Whole"
            sub_dir = "Whole"
            base = os.path.join(args.chain_root, pair_dir, sub_dir)
            chain = os.path.join(base, "liftover.chain")
            net = os.path.join(base, "netfile.net")
            src_fa = src_reg.get("fasta_path", "")
            tgt_fa = tgt_reg.get("fasta_path", "")
            val_path = os.path.join(base, "validation.tsv")
            same_species = bool(
                species_key(src, src_reg)
                and species_key(src, src_reg) == species_key(tgt, tgt_reg)
            )
            aligner = args.aligner or (
                args.same_species_aligner if same_species
                else args.different_species_aligner
            )

            status = "missing"
            if os.path.exists(chain):
                if os.path.exists(val_path):
                    # Read validation status
                    with open(val_path, "r", encoding="utf-8") as vfh:
                        for vr in csv.DictReader(vfh, delimiter="\t"):
                            status = vr.get("status", "unknown")
                else:
                    status = "chain_present_unvalidated"

            rows.append({
                "species": species,
                "source_id": src,
                "target_id": tgt,
                "subgenome": sub_label,
                "source_fasta": src_fa,
                "target_fasta": tgt_fa,
                "chain_path": chain,
                "net_path": net,
                "aligner": aligner,
                "nflo_version": args.nflo_version,
                "status": status,
            })

    fields = ["species", "source_id", "target_id", "subgenome", "source_fasta",
              "target_fasta", "chain_path", "net_path", "aligner", "nflo_version", "status"]
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t")
        w.writeheader()
        w.writerows(rows)

    ok = sum(1 for r in rows if r["status"] == "OK")
    done = sum(1 for r in rows if "chain" in r["status"] or r["status"] == "OK")
    print(f"chain_index: {len(rows)} rows total; OK={ok}; with-chain={done}")


if __name__ == "__main__":
    main()