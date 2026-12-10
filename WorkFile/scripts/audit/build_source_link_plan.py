#!/usr/bin/env python3
"""第三步（规划）：为每个物种挑选“最原始”的基因组 FASTA 与 GFF。

输入
----
* WorkFile/data/audit/genome_inventory.tsv  第一步盘点结果
* WorkFile/data/species/<id>/{genome.fasta,genes.gff3}  当前工作流软链接

输出
----
* WorkFile/data/audit/species_source_files.tsv
  每个物种一行：选中的原始 genome / gff、当前链接目标、是否需要更新。

选择规则
--------
* 基因组：优先未压缩的 .fa/.fasta；排除 gene/cds/cdna/pep 等派生文件。
* GFF：优先 gene model（文件名含 gene/model/final），排除 repeat、纯 cds、
  仅 exon 的 gff。
* 目录内没有实体基因组时，使用统一命名软链接解析到的真实文件。
"""
import csv
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
GENOME_ROOT = os.path.join(ROOT, "backend", "data", "genome")
SPECIES_ROOT = os.path.join(ROOT, "WorkFile", "data", "species")
INV = os.path.join(ROOT, "WorkFile", "data", "audit", "genome_inventory.tsv")
OUT = os.path.join(ROOT, "WorkFile", "data", "audit",
                   "species_source_files.tsv")

GENOME_BAD = ("gene", "cds", "cdna", "mrna", "transcript", "pep", "protein",
              "upstream", "downstream", "orf")


def split(field):
    return [x for x in (field or "").split(";") if x]


def choose_genome(rec):
    files = split(rec["genome"])
    if files:
        # 未压缩优先
        files.sort(key=lambda f: (f.endswith(".gz"), len(f), f))
        return files[0], ""
    sym = (rec.get("genome_via_symlink") or "").replace("[Genome] ", "")
    if " -> " in sym:
        _, _, target = sym.partition(" -> ")
        if os.path.exists(target):
            return os.path.basename(target), target
    return "", ""


def gff_score(f):
    low = f.lower()
    score = 0
    if "repeat" in low:
        score -= 10
    if ".cds." in low or low.endswith(".cds.gff"):
        score -= 5
    if "exon" in low and "gene" not in low:
        score -= 4
    if "transcript" in low:
        score -= 2
    if "gene" in low:
        score += 4
    if "model" in low:
        score += 3
    if "final" in low:
        score += 2
    if low.endswith((".gff3", ".gff")):
        score += 1
    return score


def choose_gff(rec):
    files = split(rec["gff"])
    if not files:
        return ""
    files.sort(key=lambda f: (-gff_score(f), len(f), f))
    return files[0]


def main():
    rows = []
    for rec in csv.DictReader(open(INV), delimiter="\t"):
        sid = rec["genome_dir"]
        sdir = os.path.join(SPECIES_ROOT, sid)
        if not os.path.isdir(sdir):
            continue
        gfile, gtarget = choose_genome(rec)
        gpath = gtarget or (os.path.join(GENOME_ROOT, sid, gfile)
                            if gfile else "")
        gff = choose_gff(rec)
        gff_path = os.path.join(GENOME_ROOT, sid, gff) if gff else ""

        cur_genome = os.path.join(sdir, "genome.fasta")
        cur_gff = os.path.join(sdir, "genes.gff3")
        cur_gt = os.path.realpath(cur_genome) if os.path.exists(cur_genome) else ""
        cur_ft = os.path.realpath(cur_gff) if os.path.exists(cur_gff) else ""
        want_gt = os.path.realpath(gpath) if gpath and os.path.exists(gpath) else ""
        want_ft = os.path.realpath(gff_path) if gff_path and os.path.exists(gff_path) else ""

        actions = []
        if not want_gt:
            actions.append("genome_missing")
        elif cur_gt != want_gt:
            actions.append("genome_update")
        if not want_ft:
            actions.append("gff_missing")
        elif cur_ft != want_ft:
            actions.append("gff_update")
        rows.append({
            "id": sid,
            "original_genome": os.path.relpath(gpath, ROOT) if gpath else "",
            "original_gff": os.path.relpath(gff_path, ROOT) if gff_path else "",
            "current_genome_target": os.path.relpath(cur_gt, ROOT) if cur_gt else "",
            "current_gff_target": os.path.relpath(cur_ft, ROOT) if cur_ft else "",
            "action": ";".join(actions) or "ok",
        })

    cols = ["id", "original_genome", "original_gff", "current_genome_target",
            "current_gff_target", "action"]
    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    print("[plan]", Counter(r["action"] for r in rows))
    print("[plan] ->", OUT)


if __name__ == "__main__":
    main()
