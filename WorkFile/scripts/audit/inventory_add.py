#!/usr/bin/env python3
"""额外：盘点 add/ 下计划新增的基因组（Phytozome 包），并列出缺失文件。

标准文件集（Phytozome bundle）：
  fa.gz / gene_exons.gff3.gz / cds.fa.gz / protein.fa.gz / transcript.fa.gz
  / P14.annotation_info.txt.gz / readme.txt

输出 add_inventory.tsv
"""
import csv
import os
import re
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
ADD = os.path.join(ROOT, "backend", "data", "genome", "add")
OUT = os.path.join(ROOT, "WorkFile", "data", "audit", "add_inventory.tsv")

STANDARD = ["fa", "gene_exons.gff3", "cds.fa", "protein.fa", "transcript.fa",
            "P14.annotation_info.txt", "readme.txt"]


def genome_id(fname):
    """GhirsutumCSX8308_570_v1.1.cds.fa.gz -> (GhirsutumCSX8308, v1.1)"""
    m = re.match(r"^(.+?)_(\d+)_(v[0-9.]+)\.(.+)$", fname)
    if not m:
        return None
    return f"{m.group(1)}_{m.group(2)}_{m.group(3)}", m.group(1), m.group(2), m.group(3)


def kind(fname):
    # 先匹配更具体的后缀，最后才是裸 .fa.gz
    if fname.endswith(".gene_exons.gff3.gz"):
        return "gene_exons.gff3"
    if fname.endswith(".cds.fa.gz"):
        return "cds.fa"
    if fname.endswith(".protein.fa.gz"):
        return "protein.fa"
    if fname.endswith(".transcript.fa.gz"):
        return "transcript.fa"
    if fname.endswith(".P14.annotation_info.txt.gz"):
        return "P14.annotation_info.txt"
    if fname.endswith(".readme.txt"):
        return "readme.txt"
    if re.search(r"\.fa\.gz$", fname):
        return "fa"
    return None


def main():
    groups = defaultdict(lambda: {"files": {}, "prefix": "", "id": ""})
    for f in sorted(os.listdir(ADD)):
        p = os.path.join(ADD, f)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        g = genome_id(f)
        if not g:
            continue
        gid, prefix, num, ver = g
        k = kind(f)
        if not k:
            continue
        # 按 prefix+编号分组：基因组 fa 可能是 v1.0、注释是 v1.1，同属一个基因组
        gkey = f"{prefix}_{num}"
        groups[gkey]["files"][k] = f
        groups[gkey]["prefix"] = prefix
        groups[gkey]["id"] = gkey
        groups[gkey].setdefault("versions", set()).add(ver)

    rows = []
    for gid, info in sorted(groups.items()):
        have = info["files"]
        missing = [k for k in STANDARD if k not in have]
        rows.append({
            "genome_id": gid,
            "prefix": info["prefix"],
            "versions": ";".join(sorted(info.get("versions", []))),
            "n_files": len(have),
            "fa": have.get("fa", ""),
            "gff3": have.get("gene_exons.gff3", ""),
            "cds": have.get("cds.fa", ""),
            "protein": have.get("protein.fa", ""),
            "transcript": have.get("transcript.fa", ""),
            "annotation_info": have.get("P14.annotation_info.txt", ""),
            "readme": have.get("readme.txt", ""),
            "missing": ";".join(missing),
            "complete": "yes" if not missing else "no",
        })
    cols = ["genome_id", "prefix", "versions", "n_files", "fa", "gff3", "cds", "protein",
            "transcript", "annotation_info", "readme", "missing", "complete"]
    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"[add] {len(rows)} genomes -> {OUT}")
    for r in rows:
        print(f"  {r['genome_id']:<38} files={r['n_files']} "
              f"missing={r['missing'] or '-'}")


if __name__ == "__main__":
    main()
