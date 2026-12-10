#!/usr/bin/env python3
"""第二步：核对每个基因组目录里“原始 GFF”与“原始基因组 FASTA”是否同一套组装。

判定方法
--------
1. 从 genome_inventory.tsv 取每个目录的原始 genome / gff 文件；
2. 读 FASTA 全部序列名；读 GFF 第 1 列去重序列名；
3. 比较：
   * gff 序列名有多少能在 fasta 中找到（覆盖率）
   * gff 坐标是否超出 fasta 序列长度
4. 结果分三档：ok / name_mismatch / bad / no_file

输出 genome_gff_consistency.tsv
"""
import csv
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
GENOME_ROOT = os.path.join(ROOT, "backend", "data", "genome")
INV = os.path.join(ROOT, "WorkFile", "data", "audit", "genome_inventory.tsv")
OUT = os.path.join(ROOT, "WorkFile", "data", "audit",
                   "genome_gff_consistency.tsv")


def first_file(field):
    return field.split(";")[0] if field.strip() else ""


def pick_gff(field):
    """从多个 GFF 里挑 gene model（与 build_source_link_plan 规则一致）。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from build_source_link_plan import choose_gff
    return choose_gff({"gff": field})


def read_fasta_names(path):
    names = []
    opener = open
    if path.endswith(".gz"):
        import gzip
        opener = gzip.open
    with opener(path, "rt", errors="replace") as fh:
        for line in fh:
            if line.startswith(">"):
                names.append(line[1:].split()[0].strip())
    return names


def read_gff_stats(path):
    """返回 (seqid 集合, {seqid: max_end})。"""
    seqids, maxend = set(), {}
    opener = open
    if path.endswith(".gz"):
        import gzip
        opener = gzip.open
    with opener(path, "rt", errors="replace") as fh:
        for line in fh:
            if not line or line[0] == "#":
                continue
            c = line.split("\t", 5)
            if len(c) < 5:
                continue
            sid = c[0]
            seqids.add(sid)
            try:
                end = int(c[4])
            except ValueError:
                continue
            if end > maxend.get(sid, 0):
                maxend[sid] = end
    return seqids, maxend


def fasta_headers(path):
    """读取 FASTA 头部描述（gid -> 整行），仅用于别名解析。"""
    headers = {}
    opener = open
    if path.endswith(".gz"):
        import gzip
        opener = gzip.open
    with opener(path, "rt", errors="replace") as fh:
        for line in fh:
            if line.startswith(">"):
                desc = line[1:].rstrip("\n")
                gid = desc.split()[0].strip()
                headers[gid] = desc
    return headers


def fasta_lengths(path):
    """优先用同名 .fai；没有才扫 FASTA。返回 {name: len}。"""
    fai = path + ".fai"
    if os.path.exists(fai):
        lens = {}
        with open(fai) as fh:
            for line in fh:
                c = line.rstrip("\n").split("\t")
                if len(c) >= 2:
                    try:
                        lens[c[0]] = int(c[1])
                    except ValueError:
                        pass
        if lens:
            return lens
    lens = {}
    cur, n = None, 0
    opener = open
    if path.endswith(".gz"):
        import gzip
        opener = gzip.open
    with opener(path, "rt", errors="replace") as fh:
        for line in fh:
            if line.startswith(">"):
                if cur is not None:
                    lens[cur] = n
                cur = line[1:].split()[0].strip()
                n = 0
            else:
                n += len(line.strip())
        if cur is not None:
            lens[cur] = n
    return lens


def check_one(r):
    """处理单个基因组，返回结果 dict。"""
    name = r["genome_dir"]
    gpath = os.path.join(GENOME_ROOT, name)
    gfa = first_file(r["genome"])
    gff = pick_gff(r["gff"])
    genome_path = os.path.join(gpath, gfa) if gfa else ""
    if not gfa and r.get("genome_via_symlink"):
        # 目录里没有实体基因组，但统一命名的软链接指向了真实文件
        sl = r["genome_via_symlink"].replace("[Genome] ", "")
        _, _, target = sl.partition(" -> ")
        if target and os.path.exists(target):
            gfa = os.path.basename(target)
            genome_path = target
    rec = {"genome_dir": name, "genome_file": gfa, "gff_file": gff}
    if not gfa or not gff:
        rec["status"] = "no_file"
        rec["detail"] = f"genome={gfa or '-'} gff={gff or '-'}"
        return rec
    try:
        flens = fasta_lengths(genome_path)
        gseq, gmax = read_gff_stats(os.path.join(gpath, gff))
    except Exception as e:  # noqa
        rec["status"] = "error"
        rec["detail"] = str(e)[:200]
        return rec
    fnames = set(flens)
    # 用工作流同一个解析器处理 At_01 / A01 / CM... 别名
    try:
        sys.path.insert(0, os.path.join(ROOT, "WorkFile", "workflow", "scripts"))
        from seqid_alias import SeqidResolver
        resolver = SeqidResolver(fnames)
        resolved = {sid: resolver.resolve(sid) for sid in gseq}
        cov = sum(1 for v in resolved.values() if v) / len(gseq) if gseq else 0.0
        # 别名解析需要 FASTA 头部描述（如 "CM045499.1 ... chromosome A01"）
        if cov < 0.5:
            headers = fasta_headers(genome_path)
            resolver = SeqidResolver(fnames, headers)
            resolved = {sid: resolver.resolve(sid) for sid in gseq}
    except Exception:
        resolved = {sid: (sid if sid in fnames else None) for sid in gseq}
    common = {sid for sid, tgt in resolved.items() if tgt}
    cov = len(common) / len(gseq) if gseq else 0.0
    fasta_only = set(fnames) - {t for t in resolved.values() if t}
    # 坐标越界（按解析后的 fasta seqid 比较长度）
    over = 0
    for sid, mx in gmax.items():
        tgt = resolved.get(sid)
        if tgt and tgt in flens and mx > flens[tgt] * 1.001:
            over += 1
    rec["n_fasta_seq"] = len(fnames)
    rec["n_gff_seq"] = len(gseq)
    rec["n_common_seq"] = len(common)
    rec["gff_coverage"] = f"{cov:.3f}"
    rec["n_coord_overflow"] = over
    if cov >= 0.999 and over == 0:
        rec["status"] = "ok"
        rec["detail"] = ""
    elif not fasta_only and over == 0:
        # 基因组每条序列都能被 GFF 覆盖，只是 GFF 多了未挂载 scaffold
        rec["status"] = "partial"
        missing = sorted(sid for sid, t in resolved.items() if not t)
        rec["detail"] = (f"gff_only={len(missing)} unplaced scaffold(s): "
                         f"{missing[:5]}")
    elif cov >= 0.5:
        rec["status"] = "partial"
        missing = sorted(sid for sid, t in resolved.items() if not t)[:5]
        rec["detail"] = f"missing_in_fasta={missing}"
    else:
        rec["status"] = "bad"
        rec["detail"] = (
            f"gff_only={sorted(sid for sid, t in resolved.items() if not t)[:5]} "
            f"fasta_only={sorted(fasta_only)[:5]}")
    return rec


def main():
    from concurrent.futures import ProcessPoolExecutor
    rows = list(csv.DictReader(open(INV), delimiter="\t"))
    with ProcessPoolExecutor(max_workers=8) as ex:
        out = list(ex.map(check_one, rows, chunksize=2))
    cols = ["genome_dir", "genome_file", "gff_file", "n_fasta_seq",
            "n_gff_seq", "n_common_seq", "gff_coverage", "n_coord_overflow",
            "status", "detail"]
    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    from collections import Counter
    print("[consistency]", Counter(r["status"] for r in out))
    print("[consistency] ->", OUT)


if __name__ == "__main__":
    main()
