#!/usr/bin/env python3
"""汇总各模块的统计表到 results/stats/。

每个模块一张表（TSV），便于直接查看或导入 MySQL：

* qc_stats.tsv        —— 基因组大小、连续性、BUSCO/LAI
* sequence_stats.tsv  —— 基因/转录本/CDS/蛋白数量、最长蛋白映射率
* annotation_stats.tsv—— eggNOG/GO/KEGG/UniProt/InterProScan/iTAK 注释量

统计直接读取各模块已有的产物（qc_report.json、longest/*.stats.json、
annotation/*.tsv），不重复解析原始数据。
"""
import argparse
import csv
import json
import os
import sys


def read_json(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def count_rows(path):
    """统计 TSV 的数据行数（不含表头）。"""
    if not path or not os.path.exists(path):
        return None
    n = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        header = None
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            if header is None:
                header = True
                continue
            n += 1
    return n


def count_distinct(path, column):
    """统计 TSV 中某列的去重值数量。"""
    if not path or not os.path.exists(path):
        return None
    values = set()
    header = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if header is None:
                header = [p.strip() for p in parts]
                if column not in header:
                    return None
                idx = header.index(column)
                continue
            if idx < len(parts):
                val = parts[idx].strip()
                if val:
                    values.add(val)
    return len(values)


def gff_counts(path):
    """统计 GFF 中各 feature type 的数量。"""
    counts = {}
    if not path or not os.path.exists(path):
        return counts
    opener = None
    if path.endswith(".gz"):
        import gzip
        opener = gzip.open
    else:
        opener = open
    with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.split("\t", 3)
            if len(parts) < 3:
                continue
            counts[parts[2]] = counts.get(parts[2], 0) + 1
    return counts


def collect(genome_dir):
    """逐物种收集统计数据，返回三张表的行。"""
    qc_rows, seq_rows, ann_rows = [], [], []
    if not os.path.isdir(genome_dir):
        return qc_rows, seq_rows, ann_rows

    for species in sorted(os.listdir(genome_dir)):
        sp_dir = os.path.join(genome_dir, species)
        if not os.path.isdir(sp_dir):
            continue

        qc = read_json(os.path.join(sp_dir, "qc", "qc_report.json"))
        stats = read_json(os.path.join(sp_dir, "qc", "assembly_stats.json"))
        lai = qc.get("lai") or {}
        busco = qc.get("busco") or {}
        qc_rows.append({
            "species": species,
            "genome_size": qc.get("genome_size"),
            "sequence_count": qc.get("sequence_count") or stats.get("sequence_count"),
            "n50": stats.get("N50"),
            "longest_scaffold": stats.get("longest"),
            "gene_count": qc.get("gene_count"),
            "transcript_count": qc.get("transcript_count"),
            "lai": lai.get("lai"),
            "busco_fraction": busco.get("busco_fraction"),
            "lai_source": lai.get("source"),
            "busco_source": busco.get("source"),
        })

        counts = gff_counts(os.path.join(sp_dir, "sequences", "genes.fixed.gff"))
        longest = read_json(os.path.join(sp_dir, "longest", "pro_longest.stats.json"))
        seq_rows.append({
            "species": species,
            "genes": counts.get("gene"),
            "mrna": counts.get("mRNA") or counts.get("transcript"),
            "cds": counts.get("CDS"),
            "exon": counts.get("exon"),
            "proteins_input": longest.get("input_records"),
            "proteins_longest": longest.get("selected_records"),
            "longest_unmapped": longest.get("unmapped_records"),
            "longest_mapping_rate": longest.get("mapping_rate"),
        })

        ann = os.path.join(sp_dir, "annotation")
        ann_rows.append({
            "species": species,
            "eggnog_genes": count_distinct(os.path.join(ann, "eggnog", "eggnog.tsv"), "query"),
            "go_terms": count_distinct(os.path.join(ann, "eggnog", "GOannotation.tsv"), "GO"),
            "ko_terms": count_distinct(os.path.join(ann, "eggnog", "KOannotation.tsv"), "KO"),
            "uniprot_hits": count_rows(os.path.join(ann, "uniprot", "Final_Annotation.tsv")),
            "interproscan_domains": count_rows(os.path.join(ann, "interproscan", "interproscan.tsv")),
            "itak_genes": count_rows(os.path.join(ann, "itak", "itak.tsv")),
        })

    return qc_rows, seq_rows, ann_rows


def write_table(path, rows, columns):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, delimiter="\t",
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    print(f"[OK] {path}: {len(rows)} rows")


QC_COLUMNS = ["species", "genome_size", "sequence_count", "n50", "longest_scaffold",
              "gene_count", "transcript_count", "lai", "busco_fraction",
              "lai_source", "busco_source"]
SEQ_COLUMNS = ["species", "genes", "mrna", "cds", "exon", "proteins_input",
               "proteins_longest", "longest_unmapped", "longest_mapping_rate"]
ANN_COLUMNS = ["species", "eggnog_genes", "go_terms", "ko_terms", "uniprot_hits",
               "interproscan_domains", "itak_genes"]


def main():
    ap = argparse.ArgumentParser(description="汇总各模块统计表")
    ap.add_argument("--genome-dir", required=True, help="results/genome/")
    ap.add_argument("--out-dir", required=True, help="results/stats/")
    args = ap.parse_args()

    qc_rows, seq_rows, ann_rows = collect(args.genome_dir)
    write_table(os.path.join(args.out_dir, "qc_stats.tsv"), qc_rows, QC_COLUMNS)
    write_table(os.path.join(args.out_dir, "sequence_stats.tsv"), seq_rows, SEQ_COLUMNS)
    write_table(os.path.join(args.out_dir, "annotation_stats.tsv"), ann_rows, ANN_COLUMNS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
