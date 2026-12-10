#!/usr/bin/env python3
"""按 iTAK 分类表从蛋白 FASTA 中切出 TF / TR / 激酶三个子集。

真实输入（与 parse_itak.py 相同）：
  * tf_classification.txt：4 列 gene_id / class_name / TF_class(TF|TR) / TF_name
  * shiu_classification.txt：2 列 gene_id / kinase_name
蛋白 FASTA 为流程的 sequences/pro.fa（或 legacy 结果里的同名 FASTA）。

输出（写进 --outdir）：
  tf_sequence.fasta / tr_sequence.fasta / kinase_sequence.fasta
MEME 规则直接读取这三个文件。
"""
import argparse
import os
import re

_CDS_SUFFIX = re.compile(r"_cds_\d+$")
_VERSION_SUFFIX = re.compile(r"\.\d+$")


def fasta_records(path):
    header, chunks = None, []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if line.startswith(">"):
                if header is not None:
                    yield header, "".join(chunks)
                header, chunks = line[1:].strip(), []
            elif line.strip():
                chunks.append(line.strip())
    if header is not None:
        yield header, "".join(chunks)


def ids_from_table(path, want):
    """返回分类表中 TF_class 属于 want 的 gene_id 集合。"""
    ids = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 3 and parts[2].strip().upper() in want:
                ids.add(parts[0].strip())
    return ids


def kinase_ids(path):
    ids = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 1 and parts[0].strip():
                ids.add(parts[0].strip())
    return ids


def header_keys(header):
    """FASTA header 的匹配候选：原 ID，以及去掉 _cds_N / .N 后的 gene ID。"""
    first = header.split()[0]
    yield first
    for candidate in (_CDS_SUFFIX.sub("", first), _VERSION_SUFFIX.sub("", first)):
        if candidate != first:
            yield candidate


def write_subset(records, wanted, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    n = 0
    with open(path, "w", encoding="utf-8") as out:
        for header, seq in records:
            if any(key in wanted for key in header_keys(header)):
                out.write(f">{header}\n{seq}\n")
                n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description="切分 iTAK TF/TR/激酶序列")
    ap.add_argument("--proteins", required=True)
    ap.add_argument("--tf-classification", required=True)
    ap.add_argument("--shiu-classification", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()

    records = list(fasta_records(args.proteins))
    tf_ids = ids_from_table(args.tf_classification, {"TF"})
    tr_ids = ids_from_table(args.tf_classification, {"TR"})
    kin_ids = kinase_ids(args.shiu_classification)

    n_tf = write_subset(records, tf_ids, os.path.join(args.outdir, "tf_sequence.fasta"))
    n_tr = write_subset(records, tr_ids, os.path.join(args.outdir, "tr_sequence.fasta"))
    n_kin = write_subset(records, kin_ids, os.path.join(args.outdir, "kinase_sequence.fasta"))
    print(f"[OK] iTAK split: TF={n_tf} TR={n_tr} kinase={n_kin}")
    return 0


if __name__ == "__main__":
    main()
