#!/usr/bin/env python3
"""第一步：盘点 backend/data/genome 下每个基因组目录的“原始文件”。

判定规则
--------
* 只统计目录内的**实体文件**（非软链接）；软链接是统一命名后的产物。
* 文件名与目录（统一物种 ID）不一致的即为“原始文件”，是最上游下载/来源文件。
* 用 cottongen-file-download-likn.csv 的 `nam` 列反查每个原始文件的
  来源物种 / genome key / 下载链接。

输出
----
* genome_inventory.tsv    每个基因组目录一行
* function_inventory.tsv  function/ 下每个注释文件一行
* genome_source_links.tsv 每个原始文件一行（含反查到的下载链接）
"""
import csv
import os
import re
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
GENOME_ROOT = os.path.join(ROOT, "backend", "data", "genome")
LINK_CSV = os.path.join(GENOME_ROOT, "cottongen-file-download-likn.csv")
OUT_DIR = os.path.join(ROOT, "WorkFile", "data", "audit")

SKIP_NAMES = {"add", "function", "gff", "add.sh", "ba.sh", "cotton_fam_all.conf",
              "cottongen-file-download-likn.csv", "assemblt_annoation.csv",
              "longest.R", "merge.txt", "test.fa", "Yuc", "XLZ61"}

# 索引/辅助文件，不算数据文件
INDEX_SUFFIX = (".fai", ".fai.gz", ".gzi", ".tbi", ".md5", ".sizes", ".bed",
                ".bam", ".bai")


def is_index(fname):
    low = fname.lower()
    return any(low.endswith(s) for s in INDEX_SUFFIX)


def classify(fname):
    """返回 (类别, 细分)。基于文件名后缀/关键词；不含大小上下文。"""
    n = fname.lower()
    base = n[:-3] if n.endswith(".gz") else n
    base = re.sub(r"(\.fai|\.gzi|\.tbi|\.md5|\.sizes|\.bed)$", "", base)

    if "annotation_info" in base:
        return "annotation", "annotation_info"
    if "readme" in base:
        return "annotation", "readme"
    if base.endswith((".xls", ".xlsx")):
        return "annotation", "excel"
    if base.endswith((".zip", ".tar.gz", ".tar")):
        return "annotation", "archive"

    if base.endswith((".gff", ".gff3")):
        return "gff", "gff"

    # 明确的序列类后缀（可能不带 .fa，如 N208.gff3.cds / N208.gff3.pep）
    if re.search(r"\.(cds|orf)$", base):
        return "cds", "cds"
    if re.search(r"\.(pep|protein|pro|faa)$", base):
        return "protein", "protein"
    if re.search(r"\.(cdna|mrna|transcript|rna)$", base):
        return "mrna", "mrna"

    if base.endswith(".faa"):
        return "protein", "faa"
    if base.endswith((".fa", ".fasta", ".fna", ".fas")):
        # NCBI 派生文件：*_cds_from_genomic.fa / *_rna_from_genomic.fa
        if "cds_from_genomic" in base or "cds_from_" in base:
            return "cds", "cds"
        if "rna_from_genomic" in base or "rna_from_" in base:
            return "mrna", "mrna"
        if re.search(r"(gene_genome|genegene)", base):
            return "genome", "gene_genome"
        if re.search(r"(chromosome|chr|genomic|genome|assembly|"
                     r"primary_assembly|pseudomolecule|whole_genome|scaffold)",
                     base):
            return "genome", "genome"
        if re.search(r"(protein|peptide|pep)", base):
            return "protein", "protein"
        if re.search(r"(cds|orf)", base):
            return "cds", "cds"
        if re.search(r"(cdna|transcript|rna|mrna)", base):
            return "mrna", "mrna"
        # 光秃秃的 xxx.fa —— 留给 size 启发式判定
        return "unknown_fa", "fa"
    return "other", "other"


def sniff(path):
    """无后缀文件：读开头判断类型。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096).decode("utf-8", "replace")
    except OSError:
        return "other", "other"
    for line in head.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(">"):
            # 可能是 fa；靠后续是否像 gff 再判断（这里已经是 fa）
            return "unknown_fa", "fa"
        cols = line.split("\t")
        if len(cols) >= 8 and re.match(r"^\d+$", cols[3] or "") \
                and re.match(r"^\d+$", cols[4] or ""):
            return "gff", "gff"
        break
    return "other", "other"


def classify_dir(real, path):
    """目录级判定：光秃秃的 .fa 里最大的那个视为基因组。"""
    sizes = {}
    for f in real:
        try:
            sizes[f] = os.path.getsize(os.path.join(path, f))
        except OSError:
            sizes[f] = 0
    fa_like = [f for f in real
               if f.lower().endswith((".fa", ".fasta", ".fna", ".fas",
                                      ".fa.gz", ".fasta.gz"))]
    unknown = [f for f in fa_like if classify(f)[0] == "unknown_fa"]
    # 目录里已经有明确判定为 genome 的文件时，不再把最大的 unknown_fa
    # 提升为 genome（否则 *gene.fa / *cds.fa 会被误当基因组）。
    has_named_genome = any(
        classify(f)[0] == "genome" and classify(f)[1] != "gene_genome"
        for f in real)
    genome_by_size = None
    if unknown and not has_named_genome:
        genome_by_size = max(unknown, key=lambda f: sizes[f])
    result = {}
    for f in real:
        cat, sub = classify(f)
        if cat == "other" and "." not in f:  # 无后缀文件，读内容判断
            cat, sub = sniff(os.path.join(path, f))
            if cat == "unknown_fa" and f == genome_by_size:
                cat, sub = "genome", "genome"
            elif cat == "unknown_fa":
                # 无后缀 fasta 再按大小/名称判 pep/cds
                low = f.lower()
                if re.search(r"(pep|protein|pro)$", low):
                    cat, sub = "protein", "protein"
                elif re.search(r"(cds|orf)$", low):
                    cat, sub = "cds", "cds"
                else:
                    cat, sub = "other", "fa"
        elif cat == "unknown_fa":
            cat, sub = ("genome", "genome") if f == genome_by_size \
                else ("other", "fa")
        result[f] = (cat, sub)
    return result


def nkey(fname):
    """归一化文件名用于匹配 CSV nam：去后缀、去标点。"""
    s = fname.lower()
    exts = (".gz", ".gff3", ".gff", ".fasta", ".fa", ".fna", ".fas", ".faa",
            ".txt", ".xlsx", ".pep", ".cds", ".md5")
    changed = True
    while changed:
        changed = False
        for suf in exts:
            if s.endswith(suf) and len(s) > len(suf):
                s = s[:-len(suf)]
                changed = True
                break
    return re.sub(r"[^a-z0-9]", "", s)


def build_link_index():
    rows = list(csv.DictReader(open(LINK_CSV)))
    idx = defaultdict(list)
    for r in rows:
        idx[nkey(r["nam"])].append(r)
        # CSV 里 gff3 / fasta 等后缀与本地不同，补几个变体
        base = r["nam"]
        for ext in (".gff3", ".gff", ".fasta", ".fa", ".txt", ".xlsx"):
            if base.endswith(ext):
                idx[nkey(base[:-len(ext)])].append(r)
    return rows, idx


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    _, link_idx = build_link_index()

    dirs = []
    for name in sorted(os.listdir(GENOME_ROOT)):
        p = os.path.join(GENOME_ROOT, name)
        if not os.path.isdir(p) or os.path.islink(p) or name in SKIP_NAMES:
            continue
        real = [f for f in os.listdir(p)
                if os.path.isfile(os.path.join(p, f))
                and not os.path.islink(os.path.join(p, f))]
        if real:
            dirs.append((name, p, sorted(real)))

    inv_rows, link_rows = [], []
    for name, path, real in dirs:
        buckets = defaultdict(list)
        key_votes = defaultdict(int)
        cls = classify_dir(real, path)
        for f in real:
            cat, sub = cls[f]
            if is_index(f):
                cat, sub = "index", "index"
            buckets[cat].append(f)
            for r in link_idx.get(nkey(f), []):
                key_votes[r["genome"]] += 1
                link_rows.append({
                    "genome_dir": name, "original_file": f,
                    "file_category": cat,
                    "cottongen_species": r["species"],
                    "cottongen_genome_key": r["genome"],
                    "cottongen_type": r["type"],
                    "cottongen_nam": r["nam"], "link": r["link"]})
        best_key = max(key_votes, key=key_votes.get) if key_votes else ""
        rec = {
            "genome_dir": name,
            "cotton_genome_key": best_key,
            "n_match_votes": key_votes.get(best_key, 0),
            "n_real_files": len(real),
            "n_data_files": sum(len(v) for k, v in buckets.items()
                                if k not in ("index", "other")),
        }
        for cat in ("genome", "gff", "mrna", "cds", "protein", "annotation",
                    "unknown_fa", "other", "index"):
            rec[cat] = ";".join(buckets.get(cat, []))
        rec["gene_genome"] = ";".join(
            f for f in buckets.get("genome", []) if "gene_genome" in f)
        rec["genome"] = ";".join(
            f for f in buckets.get("genome", []) if "gene_genome" not in f)

        # 若目录里没有实体基因组文件，看看软链接能否指回某个“原始”文件
        rec["genome_via_symlink"] = ""
        if not rec["genome"]:
            # 优先 <species>.fa / <species>.genome.fa，避免误取 cdna.fa/mrna.fa
            def _pref(f):
                if f == name + ".fa" or f == name + ".fasta":
                    return 0
                if ".genome." in f:
                    return 1
                if f.startswith(name + "."):
                    return 2
                return 3
            cands = []
            for f in os.listdir(path):
                fp = os.path.join(path, f)
                if not os.path.islink(fp):
                    continue
                if not re.search(r"(\.fa$|\.fasta$|\.fna$|\.fa\.gz$|"
                                 r"\.fasta\.gz$)", f):
                    continue
                if re.search(r"\.(cdna|cds|mrna|pro|pep|protein|gene|"
                             r"upstream|downstream|gene_genome)", f):
                    continue
                cands.append(f)
            for f in sorted(cands, key=_pref):
                target = os.path.realpath(os.path.join(path, f))
                if not os.path.exists(target):
                    continue
                tag = ""
                if target.startswith(
                        os.path.join(ROOT, "backend", "data", "Genome")):
                    tag = "[Genome] "
                rec["genome_via_symlink"] = f"{tag}{f} -> {target}"
                break
        inv_rows.append(rec)

    cols = ["genome_dir", "cotton_genome_key", "n_match_votes",
            "n_real_files", "n_data_files", "genome", "genome_via_symlink",
            "gff", "mrna", "cds", "protein", "gene_genome", "annotation",
            "unknown_fa", "other", "index"]
    out = os.path.join(OUT_DIR, "genome_inventory.tsv")
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(inv_rows)
    print(f"[inventory] {len(inv_rows)} genome dirs -> {out}")

    out3 = os.path.join(OUT_DIR, "genome_source_links.tsv")
    lcols = ["genome_dir", "original_file", "file_category",
             "cottongen_species", "cottongen_genome_key", "cottongen_type",
             "cottongen_nam", "link"]
    with open(out3, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=lcols, delimiter="\t",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(link_rows)
    print(f"[inventory] {len(link_rows)} original-file links -> {out3}")

    # ---- function/ 注释文件清单
    fdir = os.path.join(GENOME_ROOT, "function")
    frows = []
    for f in sorted(os.listdir(fdir)):
        p = os.path.join(fdir, f)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        base = f[:-3] if f.endswith(".gz") else f
        low = base.lower()
        if "genes2go" in low:
            kind = "GO"
        elif "genes2ipr" in low:
            kind = "IPR"
        elif "kegg-pathway" in low:
            kind = "KEGG-pathway"
        elif "kegg-ortholog" in low:
            kind = "KEGG-ortholog"
        elif "_vs_" in low:
            m = re.search(r"_vs_([a-z]+)", low)
            kind = "blastp:" + (m.group(1) if m else "?")
        elif "annotation_info" in low:
            kind = "annotation_info"
        else:
            kind = "other"
        hit = None
        for r0 in link_idx.get(nkey(f), []):
            hit = r0
            break
        if hit:
            r = {"function_file": f, "cottongen_genome_key": hit["genome"],
                 "cottongen_species": hit["species"], "type": kind,
                 "link": hit["link"], "note": ""}
        else:
            r = {"function_file": f, "cottongen_genome_key": "",
                 "cottongen_species": "", "type": kind, "link": "",
                 "note": "link_not_found"}
        frows.append(r)
    fcols = ["function_file", "cottongen_genome_key", "cottongen_species",
             "type", "link", "note"]
    out2 = os.path.join(OUT_DIR, "function_inventory.tsv")
    with open(out2, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fcols, delimiter="\t",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(frows)
    print(f"[inventory] {len(frows)} function files -> {out2}")


if __name__ == "__main__":
    main()
