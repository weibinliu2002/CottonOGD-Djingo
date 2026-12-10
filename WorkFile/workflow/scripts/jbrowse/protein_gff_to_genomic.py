#!/usr/bin/env python3
"""把“蛋白坐标”的注释 GFF 换成基因的基因组坐标。

eggNOG decorated GFF / InterProScan GFF3 的 seqid 是蛋白 ID，start/end 是
蛋白 aa 位置。本脚本按 ID 在 genes.fixed.gff 中找到对应 gene，把坐标
替换为该 gene 的 (chr, gene_start, gene_end, strand)。

两种模式：
* eggnog：每条记录直接替换坐标（同一 ID 的多条 CDS 块合并为一条）。
* interproscan：重组层级 —— 第一列蛋白 ID 抽象为 gene，每个数据库
  （col2，如 Pfam）抽象为一个 mRNA，同一数据库下的不同 domain 抽象为
  该 mRNA 下的子 feature（保留原 type，如 polypeptide_domain）。
"""
import argparse
import re
import sys

NUM_SUFFIX_RE = re.compile(r"\.\d+$")


def _open_text(path):
    if path.endswith(".gz"):
        import gzip
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def load_genes(gff_path):
    """gene_id -> (chr, strand, start, end)；mRNA ID -> gene_id。"""
    genes, tx2gene = {}, {}
    with _open_text(gff_path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9:
                continue
            ftype = parts[2].lower()
            attrs = parts[8]
            m_id = re.search(r"(?:^|;)ID=([^;]+)", attrs + ";")
            if ftype in ("gene", "pseudogene"):
                if m_id:
                    genes[m_id.group(1).strip()] = (
                        parts[0], int(parts[3]), int(parts[4]), parts[6])
            elif ftype in ("mrna", "transcript"):
                m_p = re.search(r"(?:^|;)Parent=([^;]+)", attrs + ";")
                if m_id and m_p:
                    tx2gene[m_id.group(1).strip()] = m_p.group(1).strip().split(",")[0]
    return genes, tx2gene


def resolve_tx(protein_id, genes, tx2gene):
    """蛋白/转录本 ID -> gene_id（容忍版本号后缀差异）。"""
    for cand in (protein_id, NUM_SUFFIX_RE.sub("", protein_id)):
        gene = tx2gene.get(cand)
        if gene is None and cand in genes:
            gene = cand
        if gene:
            return gene
    return None


def _set_attr(attrs, key, value):
    if re.search(rf"(?:^|;){key}=", attrs):
        return re.sub(rf"(?:^|;){key}=[^;]*", f"{key}={value}", attrs)
    return attrs + f";{key}={value}"


def convert_eggnog(gff_path, genes, tx2gene, rank, source_label, out_path):
    """每条记录直接替换为基因坐标；同一 ID 的多条块合并为一条。"""
    seen, rows, missing = set(), [], set()
    with _open_text(gff_path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9:
                continue
            protein_id = parts[0].strip()
            if protein_id in seen:
                continue
            gene = resolve_tx(protein_id, genes, tx2gene)
            if gene is None:
                missing.add(protein_id)
                continue
            seen.add(protein_id)
            chr_, start, end, strand = genes[gene]
            attrs = parts[8]
            attrs = _set_attr(attrs, "ID", protein_id)
            attrs = _set_attr(attrs, "Parent", gene)
            rows.append((rank.get(chr_, len(rank)), start, end,
                         f"{chr_}\t{source_label}\t{parts[2]}\t{start}\t{end}\t"
                         f"{parts[5]}\t{strand}\t.\t{attrs}\n"))
    return rows, missing


def convert_interproscan(gff_path, genes, tx2gene, rank, source_label, out_path):
    """层级重组：蛋白 ID -> gene；数据库 -> mRNA；domain -> 子 feature。

    坐标统一替换为 gene 的基因组坐标；同一 (数据库, domain 名) 的多行
    合并取并集坐标（此处统一为 gene 区间，故按条数编号区分 ID）。
    gene / mRNA 行去重；ID 内的空格等元字符替换为下划线。"""
    rows, missing = [], set()
    seen_gene, seen_mrna = set(), set()
    domain_idx = {}   # (mrna, name) -> 编号，保证同一 domain 多行有唯一 ID
    with _open_text(gff_path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9:
                continue
            protein_id = parts[0].strip()
            db = parts[1].strip()
            gene = resolve_tx(protein_id, genes, tx2gene)
            if gene is None:
                missing.add(protein_id)
                continue
            chr_, start, end, strand = genes[gene]
            r = rank.get(chr_, len(rank))
            m_name = re.search(r"(?:^|;)Name=([^;]+)", parts[8] + ";")
            name = m_name.group(1).strip() if m_name else db
            db_id = re.sub(r"[^\w.:-]+", "_", db)
            mrna_id = f"{db_id}:{protein_id}"
            if protein_id not in seen_gene:
                seen_gene.add(protein_id)
                rows.append((r, start, end,
                             f"{chr_}\t{source_label}\tgene\t{start}\t{end}\t.\t{strand}\t.\t"
                             f"ID={protein_id};Name={protein_id}\n"))
            if mrna_id not in seen_mrna:
                seen_mrna.add(mrna_id)
                rows.append((r, start, end,
                             f"{chr_}\t{source_label}\tmRNA\t{start}\t{end}\t.\t{strand}\t.\t"
                             f"ID={mrna_id};Parent={protein_id};Name={db}\n"))
            # domain 子 feature（保留原 type）
            key = (mrna_id, name)
            n = domain_idx.get(key, 0) + 1
            domain_idx[key] = n
            name_id = re.sub(r"[^\w.:-]+", "_", name)
            extra = "".join(f";{kv}" for kv in parts[8].split(";")
                            if kv and not kv.startswith(("Name=", "ID=", "Parent=")))
            rows.append((r, start, end,
                         f"{chr_}\t{source_label}\t{parts[2]}\t{start}\t{end}\t"
                         f"{parts[5]}\t{strand}\t.\t"
                         f"ID={mrna_id}:{name_id}:{n};Parent={mrna_id};"
                         f"Name={name}{extra}\n"))
    return rows, missing


def write_out(rows, source_label, out_path):
    rows.sort(key=lambda r: r[:3])
    with open(out_path, "w", encoding="utf-8") as out:
        out.write("##gff-version 3\n")
        out.write(f"##source {source_label}\n")
        out.writelines(r[3] for r in rows)


def load_fai_order(path):
    order = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            name = line.split("\t", 1)[0].strip()
            if name:
                order.append(name)
    return {name: i for i, name in enumerate(order)}


def convert(gff_path, fixed_gff, rank, source_label, mode, out_path):
    """返回 (写出条数, 未匹配 ID 数)。"""
    genes, tx2gene = load_genes(fixed_gff)
    if mode == "interproscan":
        rows, missing = convert_interproscan(
            gff_path, genes, tx2gene, rank, source_label, out_path)
    else:
        rows, missing = convert_eggnog(
            gff_path, genes, tx2gene, rank, source_label, out_path)
    write_out(rows, source_label, out_path)
    return len(rows), len(missing)


def main():
    ap = argparse.ArgumentParser(description="蛋白坐标注释 GFF -> 基因基因组坐标 GFF")
    ap.add_argument("--gff", required=True, help="蛋白坐标 GFF（decorated GFF / IPS GFF3）")
    ap.add_argument("--fixed-gff", required=True, help="genes.fixed.gff（基因坐标来源）")
    ap.add_argument("--fai", required=True, help="基因组 .fai（染色体排序）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--source", default="annotation")
    ap.add_argument("--mode", choices=("eggnog", "interproscan"), default="eggnog")
    args = ap.parse_args()
    rank = load_fai_order(args.fai)
    n, missing = convert(args.gff, args.fixed_gff, rank, args.source,
                         args.mode, args.out)
    if missing:
        print(f"[WARN] {len(missing)} ids not found in GFF", file=sys.stderr)
    print(f"[OK] wrote {n} records -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
