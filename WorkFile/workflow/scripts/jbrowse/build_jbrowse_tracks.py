#!/usr/bin/env python3
"""Build the JBrowse annotation tracks for one genome.

Four track families are produced from the workflow's annotation outputs:

* GO  (molecular_function / biological_process / cellular_component) and
  KEGG  — built from `GOannotation.tsv` / `KOannotation.tsv` (gene level);
* eggNOG ortholog groups — the eggNOG-mapper decorated GFF;
* InterProScan domains — the InterProScan GFF3.

Both GFFs are protein-coordinate files (seqid = protein id, coords = aa
positions). `protein_gff_to_genomic.py` looks up each id in `genes.fixed.gff`
and replaces the coordinates with the gene's genomic coordinates —
eggNOG records are replaced 1:1; InterProScan is restructured
(protein -> gene, database -> mRNA, domain -> child feature).

Track registration and `config.json` writing live in
`update_jbrowse_config.py` — this script never rewrites the config itself.

GO/KEGG attribute conventions (matching the legacy SoybeanGDB R code):
  GO:   ID=<gene>;Gene ontology:0004615=<name>;...
  KEGG: ID=<gene>;Annotation=K12345:<description>,...
"""
import argparse
import gzip
import json
import os
import re
import subprocess
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from protein_gff_to_genomic import convert as convert_protein_gff  # noqa: E402
from protein_gff_to_genomic import load_fai_order  # noqa: E402
from update_jbrowse_config import register_gff_track  # noqa: E402

NAMESPACES = ("molecular_function", "biological_process", "cellular_component")
TRACK_NAMES = {
    "molecular_function": "GO: Molecular Function",
    "biological_process": "GO: Biological Process",
    "cellular_component": "GO: Cellular Component",
    "kegg": "KEGG Annotation",
    "eggnog": "eggNOG Ortholog Groups",
    "interproscan": "InterProScan Domains",
}
FINAL_NAMES = {
    "molecular_function": "{s}_molecular_function.sorted.gff.gz",
    "biological_process": "{s}_biological_process.sorted.gff.gz",
    "cellular_component": "{s}_cellular_component.sorted.gff.gz",
    "kegg": "{s}KO.sorted.gff.gz",
    "eggnog": "{s}_eggnog.sorted.gff.gz",
    "interproscan": "{s}_interproscan.sorted.gff.gz",
}
# 蛋白坐标 GFF 来源: (命令行参数名, GFF source 列, 转换模式)。
PROTEIN_SOURCES = {
    "eggnog": ("eggnog_gff", "eggnog", "eggnog"),
    "interproscan": ("interproscan_gff", "interproscan", "interproscan"),
}
SUFFIX_RE = re.compile(r"\.(mRNA|t|p)\d+$")
NUM_SUFFIX_RE = re.compile(r"\.\d+$")


def log(msg):
    print(msg, flush=True)


def sanitize(text):
    # Match the legacy R track preparation: commas, spaces and GFF metacharacters
    # are replaced with underscores so descriptions cannot break attributes.
    return re.sub(r"[;=,\s]+", "_", str(text))


def open_text(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "r", encoding="utf-8", errors="replace")


def load_go_obo(path):
    go_map = {}
    go_id = name = namespace = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if line == "[Term]":
                go_id = name = namespace = None
            elif line.startswith("id: GO:") and go_id is None:
                go_id = line[4:].strip()
            elif line.startswith("name: ") and go_id:
                name = line[6:].strip()
            elif line.startswith("namespace: ") and go_id:
                namespace = line[11:].strip()
            elif line == "" and go_id:
                if name and namespace:
                    go_map[go_id] = (name, namespace)
                go_id = name = namespace = None
    if go_id and name and namespace:
        go_map[go_id] = (name, namespace)
    return go_map


def load_kegg_desc(path):
    desc = {}
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2:
                    desc[parts[0].strip()] = parts[1].strip()
    return desc


def parse_gff_genes(path):
    genes, tx2gene = {}, {}
    with open_text(path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9:
                continue
            attrs = parts[8]
            ftype = parts[2].lower()
            if ftype in ("gene", "pseudogene"):
                m = re.search(r"(?:^|;)ID=([^;]+)", attrs + ";")
                if m:
                    genes[m.group(1).strip()] = (parts[0], int(parts[3]), int(parts[4]), parts[6])
            else:
                mid = re.search(r"(?:^|;)ID=([^;]+)", attrs + ";")
                mparent = re.search(r"(?:^|;)Parent=([^;]+)", attrs + ";")
                # gffread's GTF conversion puts the gene id in `geneID=`.
                if not mparent:
                    mparent = re.search(r"(?:^|;)geneID=([^;]+)", attrs + ";")
                if not mparent:
                    mparent = re.search(r"(?:^|;)gene_id=([^;]+)", attrs + ";")
                if mid and mparent:
                    parent = mparent.group(1).strip().split(",")[0]
                    if parent in genes:
                        tx2gene[mid.group(1).strip()] = parent
    return genes, tx2gene


def resolve_gene(gene_id, genes, tx2gene):
    if gene_id in genes:
        return gene_id
    if gene_id in tx2gene:
        return tx2gene[gene_id]
    base = SUFFIX_RE.sub("", gene_id)
    if base != gene_id and base in genes:
        return base
    base = NUM_SUFFIX_RE.sub("", gene_id)
    if base != gene_id:
        if base in genes:
            return base
        if base in tx2gene:
            return tx2gene[base]
    return None


def parse_fai_order(path):
    order = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            name = line.split("\t", 1)[0].strip()
            if name:
                order.append(name)
    return {name: i for i, name in enumerate(order)}


def write_gff(rows, rank, path):
    rows.sort(key=lambda r: (rank.get(r[0], len(rank)), r[1], r[2], r[4]))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("##gff-version 3\n")
        for chr_, start, end, strand, gene_id, attrs in rows:
            fh.write(f"{chr_}\tworkflow\tgene\t{start}\t{end}\t.\t{strand}\t.\t{attrs}\n")


def bgzip_and_index(plain, bgzip, tabix):
    gz = plain + ".gz"
    with open(plain, "rb") as inp, open(gz, "wb") as out:
        subprocess.run([bgzip, "-c"], stdin=inp, stdout=out, check=True)
    subprocess.run([tabix, "-p", "gff", gz], check=True)
    os.remove(plain)
    return gz


def read_tsv(path):
    if not path or not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        header = None
        rows = []
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if header is None:
                header = [p.lstrip("#") for p in parts]
                continue
            if len(parts) < len(header):
                parts += [""] * (len(header) - len(parts))
            rows.append(dict(zip(header, parts)))
    return rows


def build_go_rows(go_rows, go_annotation, genes, tx2gene, go_map):
    go_by_gene = defaultdict(lambda: defaultdict(dict))
    for row in go_annotation:
        go_id = (row.get("GO") or "").strip()
        gene = (row.get("gene") or row.get("Query") or "").strip()
        if not go_id or not gene:
            continue
        info = go_map.get(go_id)
        if not info:
            continue
        name, namespace = info
        if namespace not in NAMESPACES:
            continue
        if "=" in name:  # legacy R code drops names containing '='
            continue
        gid = resolve_gene(gene, genes, tx2gene)
        if gid is None:
            continue
        go_by_gene[gid][namespace][go_id] = name

    for gid, ns_map in go_by_gene.items():
        if gid not in genes:
            continue
        chr_, start, end, strand = genes[gid]
        for namespace, terms in ns_map.items():
            parts = [f"ID={gid}"]
            for go_id in sorted(terms):
                parts.append(f"Gene ontology:{go_id[3:]}={sanitize(terms[go_id])}")
            go_rows[namespace].append((chr_, start, end, strand, gid, ";".join(parts)))


def build_kegg_rows(kegg_annotation, genes, tx2gene, kegg_desc):
    ko_by_gene = defaultdict(set)
    pw_by_gene = defaultdict(set)
    pw_desc = {}
    for row in kegg_annotation:
        gene = (row.get("gene") or row.get("Query") or "").strip()
        ko = (row.get("KO") or "").strip()
        pw = (row.get("pathway") or row.get("pathway_id") or "").strip()
        if pw and not pw.startswith("map") and pw.isdigit():
            pw = "map" + pw
        gid = resolve_gene(gene, genes, tx2gene)
        if gid is None:
            continue
        if ko:
            ko_by_gene[gid].add(ko)
        if pw:
            pw_by_gene[gid].add(pw)
            if row.get("description"):
                pw_desc.setdefault(pw, row["description"])

    rows = []
    for gid in set(ko_by_gene) | set(pw_by_gene):
        if gid not in genes:
            continue
        chr_, start, end, strand = genes[gid]
        kos = sorted(ko_by_gene.get(gid, ()))
        anns = []
        for pw in sorted(pw_by_gene.get(gid, ())):
            desc = kegg_desc.get(pw) or pw_desc.get(pw)
            if not desc:
                continue
            desc = sanitize(desc)
            anns.append(f"{kos[0]}:{desc}" if len(kos) == 1 else desc)
        if not anns:
            continue
        rows.append((chr_, start, end, strand, gid,
                     f"ID={gid};Annotation={','.join(anns)}"))
    return rows


def link_file(src, jb_dir):
    """把 track 文件（及其 .tbi）软链到 JBrowse 数据目录。"""
    os.makedirs(jb_dir, exist_ok=True)
    for suffix in ("", ".tbi"):
        s = src + suffix
        if not os.path.exists(s):
            continue
        dst = os.path.join(jb_dir, os.path.basename(s))
        if os.path.islink(dst):
            os.remove(dst)
        elif os.path.exists(dst):
            continue  # never replace a real file
        os.symlink(os.path.relpath(s, jb_dir), dst)


def build_protein_track(key, gff_path, args, fixed_gff, out_dir):
    """蛋白坐标 GFF -> 基因坐标 GFF -> JBrowse track。

    返回生成的 track 文件名，失败/无数据时返回 ""。"""
    if not gff_path or not os.path.exists(gff_path):
        log(f"[WARN] {args.species}: {key} GFF missing: {gff_path}")
        return ""
    _arg_key, source_label, mode = PROTEIN_SOURCES[key]
    rank = load_fai_order(args.fai)
    tmp = os.path.join(out_dir, f".tmp_{args.species}_{key}.gff")
    n, missing = convert_protein_gff(gff_path, fixed_gff, rank,
                                     source_label, mode, tmp)
    if missing:
        log(f"[WARN] {args.species}: {key} {len(missing)} ids not matched")
    if not n:
        log(f"[WARN] {args.species}: no {key} features mapped")
        if os.path.exists(tmp):
            os.remove(tmp)
        return ""
    gz = bgzip_and_index(tmp, args.bgzip, args.tabix)
    fname = FINAL_NAMES[key].format(s=args.species)
    final = os.path.join(out_dir, fname)
    os.replace(gz, final)
    os.replace(gz + ".tbi", final + ".tbi")
    link_file(final, args.jbrowse_dir)
    log(f"[OK] {args.species}: {key} track {n} features -> {fname}")
    return fname


def main():
    ap = argparse.ArgumentParser(description="Build the JBrowse annotation tracks")
    ap.add_argument("--species", required=True)
    ap.add_argument("--gff", required=True,
                    help="genes.fixed.gff（基因坐标来源 + JBrowse gene 解析）")
    ap.add_argument("--fai", required=True)
    ap.add_argument("--go-annotation", default="")
    ap.add_argument("--ko-annotation", default="")
    ap.add_argument("--go-obo", required=True)
    ap.add_argument("--kegg-desc", default="")
    ap.add_argument("--eggnog-gff", default="", help="eggNOG decorated GFF（蛋白坐标）")
    ap.add_argument("--interproscan-gff", default="", help="InterProScan GFF3（蛋白坐标）")
    ap.add_argument("--out-dir", required=True, help="track 文件输出目录")
    ap.add_argument("--jbrowse-dir", required=True, help="backend/static/jbrowse/data/<species>")
    ap.add_argument("--bgzip", default="bgzip")
    ap.add_argument("--tabix", default="tabix")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--summary", default="")
    args = ap.parse_args()

    if not os.path.exists(args.gff) or not os.path.exists(args.fai):
        log(f"[ERROR] GFF or FAI missing for {args.species}")
        return 3
    if not os.path.exists(args.go_obo):
        log(f"[ERROR] GO OBO missing: {args.go_obo}")
        return 3

    out_dir = os.path.join(args.out_dir, args.species)
    os.makedirs(out_dir, exist_ok=True)
    genes, tx2gene = parse_gff_genes(args.gff)
    rank = parse_fai_order(args.fai)
    go_map = load_go_obo(args.go_obo)
    kegg_desc = load_kegg_desc(args.kegg_desc)
    log(f"[INFO] {args.species}: {len(genes)} genes, {len(go_map)} GO terms")

    files = {}

    go_rows = {ns: [] for ns in NAMESPACES}
    go_annotation = read_tsv(args.go_annotation)
    if go_annotation:
        build_go_rows(go_rows, go_annotation, genes, tx2gene, go_map)
    else:
        log(f"[WARN] no GO annotation for {args.species}")

    kegg_rows = []
    ko_annotation = read_tsv(args.ko_annotation)
    if ko_annotation:
        kegg_rows = build_kegg_rows(ko_annotation, genes, tx2gene, kegg_desc)
    else:
        log(f"[WARN] no KEGG annotation for {args.species}")

    for key, rows in list(go_rows.items()) + [("kegg", kegg_rows)]:
        if not rows:
            log(f"[WARN] {args.species}: empty {key} track")
            continue
        fname = FINAL_NAMES[key].format(s=args.species)
        final = os.path.join(out_dir, fname)
        if os.path.exists(final) and not args.force:
            files[key] = fname
        else:
            tmp = os.path.join(out_dir, f".tmp_{args.species}_{key}.gff")
            write_gff(rows, rank, tmp)
            gz = bgzip_and_index(tmp, args.bgzip, args.tabix)
            os.replace(gz, final)
            os.replace(gz + ".tbi", final + ".tbi")
            files[key] = fname
        link_file(final, args.jbrowse_dir)

    # 蛋白坐标 GFF（eggNOG decorated GFF / InterProScan GFF3）：
    # 按 ID 找到基因并替换为基因的基因组坐标。
    for key in ("eggnog", "interproscan"):
        gff_path = getattr(args, PROTEIN_SOURCES[key][0])
        if not gff_path:
            continue
        fname = build_protein_track(key, gff_path, args, args.gff, out_dir)
        if fname:
            files[key] = fname

    # config.json 由 update_jbrowse_config.py 统一维护。
    config_path = os.path.join(args.jbrowse_dir, "config.json")
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as fh:
            config = json.load(fh)
        for key, fname in files.items():
            register_gff_track(config, args.species, f"{key}_annotation",
                               TRACK_NAMES[key], fname)
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump(config, fh, ensure_ascii=False, indent=2)
    else:
        log(f"[WARN] JBrowse config not found: {config_path}")

    summary = {"species": args.species, "files": files, "gene_count": len(genes)}
    if args.summary:
        os.makedirs(os.path.dirname(os.path.abspath(args.summary)), exist_ok=True)
        with open(args.summary, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=2)
    log(f"[OK] tracks: {files}")
    return 0


if __name__ == "__main__":
    sys.exit(main())