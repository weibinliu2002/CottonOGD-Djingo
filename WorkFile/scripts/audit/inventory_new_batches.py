#!/usr/bin/env python3
"""盘点 add/ 之外的新增批次：28Cotton（COT1–COT28）、Yuc、XLZ61。

输出 new_batches_inventory.tsv，并汇总到 add_inventory_all.tsv
（add/ 的 Phytozome 9 个 + 28Cotton 28 个 + Yuc/XLZ61 2 个）。
"""
import csv
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
GENOME_ROOT = os.path.join(ROOT, "backend", "data", "genome")
COTTON28 = os.path.join(GENOME_ROOT, "add", "28Cotton_assembly")
OUT = os.path.join(ROOT, "WorkFile", "data", "audit",
                   "new_batches_inventory.tsv")
OUT_ALL = os.path.join(ROOT, "WorkFile", "data", "audit",
                       "add_inventory_all.tsv")
ADD_INV = os.path.join(ROOT, "WorkFile", "data", "audit", "add_inventory.tsv")


def files_of(path):
    out = []
    for f in sorted(os.listdir(path)):
        p = os.path.join(path, f)
        if os.path.isfile(p) and not os.path.islink(p):
            out.append((f, os.path.getsize(p)))
    return out


def row(genome_id, batch, path, source_note=""):
    fs = files_of(path)
    fasta = [f for f, _ in fs if f.endswith((".fasta", ".fa", ".fna"))]
    gff = [f for f, _ in fs if f.endswith((".gff", ".gff3"))]
    md5 = [f for f, _ in fs if "md5" in f.lower()]
    return {
        "genome_id": genome_id,
        "batch": batch,
        "genome_file": fasta[0] if fasta else "",
        "n_files": len(fs),
        "gff": gff[0] if gff else "",
        "annotation": "",
        "has_gff": "yes" if gff else "no",
        "has_annotation": "no",
        "md5": md5[0] if md5 else "",
        "path": os.path.relpath(path, ROOT),
        "note": source_note,
    }


def main():
    rows = []
    # 28Cotton
    if os.path.isdir(COTTON28):
        for name in sorted(os.listdir(COTTON28),
                           key=lambda x: (len(x), x)):
            p = os.path.join(COTTON28, name)
            if not os.path.isdir(p) or not name.startswith("COT"):
                continue
            rows.append(row(name, "28Cotton", p, "GWH accession; only assembly"))
    # Yuc / XLZ61
    for name in ("Yuc", "XLZ61"):
        p = os.path.join(GENOME_ROOT, name)
        if os.path.isdir(p):
            rows.append(row(name, "yuc_xlz61", p, "only assembly; no GFF"))

    cols = ["genome_id", "batch", "genome_file", "n_files", "gff",
            "annotation", "has_gff", "has_annotation", "md5", "path", "note"]
    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    print(f"[new] {len(rows)} genomes -> {OUT}")

    # 合并总表
    all_rows = []
    if os.path.exists(ADD_INV):
        for r in csv.DictReader(open(ADD_INV), delimiter="\t"):
            all_rows.append({
                "genome_id": r["genome_id"], "batch": "add_phytozome",
                "genome_file": r["fa"], "n_files": r["n_files"],
                "gff": r["gff3"], "annotation": r["annotation_info"],
                "has_gff": "yes" if r["gff3"] else "no",
                "has_annotation": "yes" if r["annotation_info"] else "no",
                "md5": "", "path": "backend/data/genome/add",
                "note": f"missing={r['missing'] or '-'}",
            })
    for r in rows:
        all_rows.append({
            "genome_id": r["genome_id"], "batch": r["batch"],
            "genome_file": r["genome_file"], "n_files": r["n_files"],
            "gff": r["gff"], "annotation": r["annotation"],
            "has_gff": r["has_gff"], "has_annotation": r["has_annotation"],
            "md5": r["md5"], "path": r["path"], "note": r["note"],
        })
    with open(OUT_ALL, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(all_rows)
    from collections import Counter
    print(f"[all] {len(all_rows)} genomes -> {OUT_ALL}")
    print("[all]", Counter(r["batch"] for r in all_rows))


if __name__ == "__main__":
    main()
