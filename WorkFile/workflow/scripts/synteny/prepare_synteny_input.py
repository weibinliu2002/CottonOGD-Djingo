#!/usr/bin/env python3
"""Build jcvi inputs from a protein FASTA + gene GFF, using jcvi's own tools.

We delegate the two conversions to jcvi so the resulting ids match exactly what
jcvi expects downstream:

  * BED  : ``jcvi.formats.gff bed --type=mRNA --key=ID --primary_only``
           提取 transcript 坐标，再把第 4 列换成该 mRNA 对应的 gene ID。
  * PEP  : ``pro_longest.fasta`` 里每个蛋白的 transcript ID 用同一份 GFF
           映射回 gene ID，重写 FASTA header 后再交给 jcvi。

这样 BED 和 PEP 的 ID 口径完全一致：都是 gene-level，且一一对应。jcvi 的
``catalog ortholog --no-strip-names`` 保证比对结果不再二次截掉名字。
"""
import argparse
import importlib.util
import os
import re
import subprocess
import sys

JCVI_PY = os.environ.get(
    "JCVI_PYTHON",
    "/data/web/CottonOGD/OGD/backend/venv/bin/python",
)
LONGEST_TOOL = os.environ.get(
    "LONGEST_PROTEIN_TOOL",
    "/home/web/bin/longest_protein_by_gene.py",
)


def _run(cmd):
    print(f"[run] {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True)


def _load_longest_mapping(gff):
    """复用用户指定的 longest_protein_by_gene.py 的 GFF 映射函数。"""
    spec = importlib.util.spec_from_file_location("_ogd_longest_tool", LONGEST_TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    alias_to_gene, gene_ids, _ = mod.build_gff_mapping(gff, False)
    return mod, alias_to_gene, gene_ids


def _remap_pef(pep_fmt, pep_out, mod, alias_to_gene):
    """把格式化后蛋白 FASTA 的 header 改成 gene ID，并按 gene ID 去重。"""
    seen = set()
    written = 0
    missing = 0
    with open(pep_fmt, "r", encoding="utf-8", errors="replace") as fh, \
         open(pep_out, "w", encoding="utf-8") as out:
        header = None
        seq_lines = []
        for line in fh:
            if line.startswith(">"):
                if header is not None:
                    sid, aliases, attrs = mod.parse_fasta_header(header)
                    gene, _reason = mod.map_fasta_to_gene(sid, aliases, attrs, alias_to_gene)
                    if not gene:
                        missing += 1
                    elif gene not in seen:
                        seen.add(gene)
                        out.write(">" + gene + "\n")
                        out.writelines(seq_lines)
                        written += 1
                header = line
                seq_lines = []
            else:
                seq_lines.append(line)
        if header is not None:
            sid, aliases, attrs = mod.parse_fasta_header(header)
            gene, _reason = mod.map_fasta_to_gene(sid, aliases, attrs, alias_to_gene)
            if not gene:
                missing += 1
            elif gene not in seen:
                seen.add(gene)
                out.write(">" + gene + "\n")
                out.writelines(seq_lines)
                written += 1
    if missing:
        print(f"[warn] {missing} protein headers could not be mapped to gene ids",
              file=sys.stderr)
    return written, missing


def _remap_bed(bed_raw, bed_out, mod, alias_to_gene):
    """把 jcvi BED 第 4 列从 mRNA ID 换成 gene ID，并按 gene ID 去重。"""
    seen = set()
    written = 0
    missing = 0
    with open(bed_raw, "r", encoding="utf-8", errors="replace") as fh, \
         open(bed_out, "w", encoding="utf-8") as out:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 4:
                out.write(line)
                continue
            tid = parts[3]
            gene, _reason = mod.map_fasta_to_gene(tid, {tid}, {}, alias_to_gene)
            if not gene:
                missing += 1
                continue
            if gene in seen:
                continue
            seen.add(gene)
            parts[3] = gene
            out.write("\t".join(parts) + "\n")
            written += 1
    if missing:
        print(f"[warn] {missing} bed rows could not be mapped to gene ids",
              file=sys.stderr)
    return written, missing


def main():
    ap = argparse.ArgumentParser(description="jcvi GFF->bed + FASTA format")
    ap.add_argument("--pro", required=True,
                    help="protein FASTA (longest-per-gene, e.g. pro_longest.fasta)")
    ap.add_argument("--gff", required=True, help="filtered gene GFF")
    ap.add_argument("--out-bed", required=True, help="output bed path")
    ap.add_argument("--out-pep", required=True, help="output pep path")
    ap.add_argument("--bed-key", default="ID",
                    help="GFF attribute for the bed 4th column [default: ID]")
    ap.add_argument("--bed-type", default="mRNA",
                    help="GFF feature type to extract [default: mRNA]")
    args = ap.parse_args()

    out_dir = os.path.dirname(os.path.abspath(args.out_bed))
    os.makedirs(out_dir, exist_ok=True)
    bed_raw = args.out_bed + ".raw"
    pep_fmt = args.out_pep + ".fmt"

    mod, alias_to_gene, gene_ids = _load_longest_mapping(args.gff)

    # 1) BED via jcvi.formats.gff bed (--primary_only = one transcript per gene)
    _run([
        JCVI_PY, "-m", "jcvi.formats.gff", "bed",
        f"--type={args.bed_type}", f"--key={args.bed_key}", "--primary_only",
        args.gff, "-o", bed_raw,
    ])

    # 2) BED 第 4 列和 PEP header 都映射到 gene ID（同一套 GFF 映射）。
    n_bed, missing_bed = _remap_bed(bed_raw, args.out_bed, mod, alias_to_gene)
    _run([JCVI_PY, "-m", "jcvi.formats.fasta", "format", args.pro, pep_fmt])
    n_pep, missing_pep = _remap_pef(pep_fmt, args.out_pep, mod, alias_to_gene)
    os.remove(bed_raw)
    if os.path.abspath(pep_fmt) != os.path.abspath(args.out_pep):
        os.remove(pep_fmt)

    print(f"[OK] {n_bed} bed rows / {n_pep} proteins written with gene ids "
          f"({len(gene_ids)} genes in GFF; missing bed={missing_bed}, "
          f"missing pep={missing_pep})")
    return 0 if missing_bed == 0 and missing_pep == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
