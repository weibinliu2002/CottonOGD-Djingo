#!/usr/bin/env python3
"""Split iTAK's selected proteins into TF, TR, and kinase FASTA files."""
from __future__ import annotations

import argparse
import os


def fasta_records(path):
    header, seq = None, []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(seq)
                header, seq = line[1:].strip(), []
            elif line.strip():
                seq.append(line.strip())
    if header is not None:
        yield header, "".join(seq)


def ids_from_table(path, types):
    found = set()
    if not path or not os.path.exists(path):
        return found
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            row = line.rstrip("\n").split("\t")
            if not row or row[0] in {"gene_id", ""}:
                continue
            # tf_classification: gene_id, class, TF|TR, subclass
            # combined table: gene_id, class, type, ...
            kind = row[2].strip().lower() if len(row) > 2 else ""
            if kind in types:
                found.add(row[0].strip())
    return found


def aliases(value):
    value = value.split()[0]
    yield value
    for suffix in ("_cds_", "."):
        if suffix in value:
            yield value.split(suffix, 1)[0]


def write_subset(records, ids, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as out:
        for header, seq in records:
            if any(alias in ids for alias in aliases(header)):
                out.write(f">{header}\n{seq}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selected", required=True)
    ap.add_argument("--proteins", required=True)
    ap.add_argument("--classification", required=True)
    ap.add_argument("--kinase", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()

    selected = list(fasta_records(args.selected))
    proteins = list(fasta_records(args.proteins))
    tf_ids = ids_from_table(args.classification, {"tf"})
    tr_ids = ids_from_table(args.classification, {"tr"})
    write_subset(selected, tf_ids, os.path.join(args.outdir, "tf_sequence.fasta"))
    write_subset(selected, tr_ids, os.path.join(args.outdir, "tr_sequence.fasta"))
    # iTAK emits the kinase-selected FASTA directly as pk_sequence.fasta.
    kinase_records = list(fasta_records(args.kinase))
    with open(os.path.join(args.outdir, "kinase_sequence.fasta"), "w", encoding="utf-8") as out:
        for header, seq in kinase_records:
            out.write(f">{header}\n{seq}\n")


if __name__ == "__main__":
    main()
