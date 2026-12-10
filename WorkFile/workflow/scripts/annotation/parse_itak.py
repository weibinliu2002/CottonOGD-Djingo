#!/usr/bin/env python3
"""把 iTAK 的 TF/TR 与激酶分类整理成单一 TSV，供 db_upload 入库。

真实输入（均为无表头制表符文件）：
  * tf_classification.txt：4 列 gene_id / class_name / TF_class(TF|TR) / TF_name
  * shiu_classification.txt：2 列 gene_id / kinase_name

输出列：gene_id / TF_class / TF_name / class_name / category。
本脚本只做解析，不写数据库，也不会 TRUNCATE genefamily。
"""
import argparse
import os
import sys

HEADER = ["gene_id", "TF_class", "TF_name", "class_name", "category"]


def parse_tf(path, rows):
    """读取 tf_classification.txt（固定 4 列）。"""
    n = 0
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 4 or not parts[0].strip():
                continue
            gene_id, class_name, tf_class, tf_name = (p.strip() for p in parts)
            rows.append([gene_id, tf_class, tf_name, class_name, tf_class])
            n += 1
    return n


def parse_shiu(path, rows):
    """读取 shiu_classification.txt（固定 2 列），category 记为 kinase。"""
    n = 0
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 2 or not parts[0].strip():
                continue
            gene_id, gene_name = parts[0].strip(), parts[1].strip()
            class_name = gene_name.split("_")[0] if "_" in gene_name else gene_name
            rows.append([gene_id, "kinase", gene_name, class_name, "kinase"])
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description="整理 iTAK 分类结果")
    ap.add_argument("--tf", required=True)
    ap.add_argument("--shiu", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    rows = []
    n_tf = parse_tf(args.tf, rows)
    n_kinase = parse_shiu(args.shiu, rows)
    if not rows:
        print(f"[ERROR] 未从 {args.tf} / {args.shiu} 解析到任何记录", file=sys.stderr)
        return 3

    # 按整行去重，保持首次出现顺序。
    unique = list(dict.fromkeys(tuple(row) for row in rows))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(HEADER) + "\n")
        for row in unique:
            fh.write("\t".join(row) + "\n")
    print(f"[OK] iTAK: {n_tf} TF/TR, {n_kinase} kinase, {len(unique)} unique")
    return 0


if __name__ == "__main__":
    sys.exit(main())
