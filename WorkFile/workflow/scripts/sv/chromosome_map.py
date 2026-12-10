#!/usr/bin/env python3
"""按序列名/描述识别基因组里的染色体，并给出统一的重命名。

背景
----
SyRI 要求两个基因组的染色体**数目相等**且 ID 一一对应，否则直接报
"Unequal number of chromosomes in the genomes. Exiting"。而本项目 259 个物种的
染色体命名五花八门：

* ``A01``/``D01``、``Ghir_A01``、``ZY236_A01``、``TW029_A01``、``P01_A01``
* ``At_chr1``/``Dt_chr4``、``At_01_GB713``/``Dt_11_GB713``、``At_01_Bar32``
* ``Chr01``（二倍体 arboreum）、``chr1``（trilobum）、``CA_chr1_BGI-A2_v1.0``
* ``B_01``（anomalum）、``F07``（longicalyx）、``E08``（stocksii）、``KI_01``（kirkii）
* ``CM045499.1`` + 描述里的 "chromosome A01"（INSDC accession）

而 contig/scaffold 的命名同样多：``CTG_27``、``ptg000087l``、``Contig0387``、
``Scaffold996``、``Sca_A07_1``、``Super-Scaffold_148203_D04``、``Unplaced.Kc_05``、
``gnl|...``。

旧做法是用一个黑名单正则（``sca|tig|chloroplast|...``）过滤 header，
``CTG_``/``ptg``/``Super-Scaffold``/INSDC accession 根本匹配不上，导致两边
染色体数目不等，SyRI 直接退出。

本模块改成**白名单**：先按名字和描述认出"这是第几号染色体"，认不出的一律
当作非染色体丢掉；再按倍性统一重命名成标准名：

* 四倍体 → ``A01``..``A13`` + ``D01``..``D13``
* 二倍体 → ``Chr01``..``Chr13``

这样同一倍性的两个基因组拿到的标准名集合必然相同，SyRI 的前置条件就满足了。

对外接口
--------
``chromosome_map(entries, ploidy)`` 返回 ``{标准名: 原始序列名}``；
``entries`` 是 ``(seqid, description, length)`` 的序列。认不全时返回空 dict，
调用方应据此跳过该 pair（而不是让 SyRI 报错）。

命令行用法（供 ``run_sv.sh`` 调用）::

    awk 扫一遍 FASTA 得到 seqid/描述/长度 的 TSV，管道给本脚本：

        chromosome_map.py --ploidy allotetraploid < entries.tsv

输出 TSV 到 stdout：``标准名<TAB>原始序列名<TAB>长度``；认不全时退出码 3。
（FASTA 的扫描在 shell 里用 awk 做，本脚本只负责认染色体。）
"""
import argparse
import os
import re
import sys
import tempfile

# --- 明确不是染色体的名字 ---
_EXCLUDE_RE = re.compile(
    r"(?i)"
    r"scaffold|sca_|scaf|supersca"
    r"|contig|ctg[_-]|ctg$|^tig[_-]|tig[0-9]"
    r"|^ptg[0-9]|_ptg[0-9]"
    r"|chloroplast|mitochond|plastid|plasm"
    r"|gnl\|"
    r"|unplaced|unlocalized"
    r"|err|errorpos"
)

# --- A/D 组染色体 ---
# ``A01`` ``Ghir_A01`` ``ZY236_A01``（整段就是一个 A/D token）
_RX_AD_TOKEN = re.compile(r"^([AD])[_-]?(\d{1,2})$")
# ``At_chr1`` ``Dt_chr4``（At/Dt + chr 号，整段）
_RX_ATDT_CHR = re.compile(r"^([Aa][Tt]|[Dd][Tt])[_-]?[Cc]hr[_-]?(\d{1,2})$")
# ``At_01_GB713`` ``Dt_11_GB713``（At/Dt + 数字，整段）
_RX_ATDT_NUM = re.compile(r"^([Aa][Tt]|[Dd][Tt])[_-]?(\d{1,2})$")
# ``At`` 单独一段 + 下一段是数字或 chr 号：``At_01_GB713`` / ``At_chr4``
_RX_GROUP_SEG = re.compile(r"^(?P<g>[Aa][Tt]|[Dd][Tt])$")
# 版本号段（``v1.0``）——用来识别 ``BGI-A2_v1.0`` 里的 A2 不是染色体
_RX_VERSION_SEG = re.compile(r"^[vV]\d+(?:\.\d+)*$")

# --- 无组别的染色体号 ---
# ``Chr01`` ``chr1``
_RX_CHR_TOKEN = re.compile(r"^[Cc]hr(?:om)?[_-]?(\d{1,2})$")
# ``F07`` ``E08``（单字母 + 数字，整段）
_RX_LETTER_NUM = re.compile(r"^[A-Za-z](\d{1,2})$")
# ``CA_chr11_BGI-A2_v1.0`` 里的 ``chr11``
_RX_CHR_SEG = re.compile(r"^[Cc]hr(?:om)?[_-]?(\d{1,2})$")
# 纯数字段 ``01``
_RX_NUM_SEG = re.compile(r"^0?(\d{1,2})$")
# INSDC accession（``CM025180.1`` ``NC_068565.1`` ``JABFAA010000709.1``）：
# 字母 + 长数字（+ 版本号）。seqid 里不含任何染色体信息，末段的版本号
# ``.1`` 会被数字段正则误当成"唯一的数字段"→ 全基因组都认成 1 号染色体。
# accession 形状的名字一律不参与名字识别，只靠描述认。
_RX_ACCESSION = re.compile(r"^[A-Za-z]{1,2}_?\d{6,}(?:\.\d+)?$")

# 描述里的 INSDC 染色体标注
_DESC_AD_RE = re.compile(r"(?i)\bchromosome\s+([AD])\s*0?(\d{1,2})\b")
_DESC_N_RE = re.compile(r"(?i)\bchromosome\s+0?(\d{1,2})\b")

# 每组染色体数（四倍体 A01-A13/D01-D13；二倍体 Chr01-Chr13）
_CHR_PER_GROUP = 13


def _is_excluded(seqid):
    return bool(_EXCLUDE_RE.search(seqid))


def _segments(seqid):
    """按 ``_.-`` 切成小段（``Ghir_A01`` → ``['Ghir','A01']``）。"""
    return [s for s in re.split(r"[_\-.]+", seqid) if s]


def _group_from_name(seqid):
    """从名字认出 (组, 号)，组为 ``'A'``/``'D'``；认不出返回 None。

    ``At``/``Dt`` 前缀表示 A/D 亚基因组。整段匹配优先，能避免把
    ``BGI-A2_v1.0``（版本号里的 A2）误当成染色体。
    """
    if _RX_ACCESSION.match(seqid):
        return None
    segs = _segments(seqid)

    for i, seg in enumerate(segs):
        # 后面紧跟版本号段 → 这是版本标记里的字母，不是染色体
        nxt_is_version = (
            i + 1 < len(segs) and _RX_VERSION_SEG.match(segs[i + 1])
        )
        m = _RX_ATDT_CHR.match(seg)
        if m:
            return ("A" if m.group(1).lower() == "at" else "D"), int(m.group(2))
        m = _RX_AD_TOKEN.match(seg)
        if m and not nxt_is_version:
            return m.group(1), int(m.group(2))
        m = _RX_ATDT_NUM.match(seg)
        if m:
            return ("A" if m.group(1).lower() == "at" else "D"), int(m.group(2))

    # ``At_01_GB713`` / ``At_chr4``：At 单独成段
    for i, seg in enumerate(segs):
        m = _RX_GROUP_SEG.match(seg)
        if not m or i + 1 >= len(segs):
            continue
        nxt = segs[i + 1]
        m2 = _RX_CHR_TOKEN.match(nxt) or _RX_NUM_SEG.match(nxt)
        if m2:
            return ("A" if m.group("g").lower() == "at" else "D"), int(m2.group(1))
    return None


def _chr_number_from_name(seqid):
    """从名字认出无组别的染色体号（``Chr01``/``chr1``/``F07``/``B_01``）。"""
    if _RX_ACCESSION.match(seqid):
        return None
    segs = _segments(seqid)

    m = _RX_CHR_TOKEN.match(seqid)
    if m:
        return int(m.group(1))
    m = _RX_LETTER_NUM.match(seqid)
    if m:
        return int(m.group(1))

    for seg in segs:
        m = _RX_CHR_SEG.match(seg)
        if m:
            return int(m.group(1))

    # ``B_01`` / ``KI_01`` / ``Kc_01``：取唯一的数字段
    nums = [int(m.group(1)) for s in segs
            for m in [_RX_NUM_SEG.match(s)] if m]
    if len(nums) == 1:
        return nums[0]
    return None


def _from_description(desc):
    """INSDC accession 的染色体信息只在描述里。"""
    if not desc:
        return None
    m = _DESC_AD_RE.search(desc)
    if m:
        return m.group(1).upper(), int(m.group(2))
    m = _DESC_N_RE.search(desc)
    if m:
        return None, int(m.group(1))     # 无组别编号
    return None


def chromosome_map(entries, ploidy):
    """返回 ``{标准名: 原始序列名}``；认不全时返回空 dict。

    ``entries``：``(seqid, description, length)`` 序列。
    ``ploidy``：``'allotetraploid'`` / ``'diploid'``；其余按二倍体处理。
    """
    tetraploid = ploidy == "allotetraploid"
    max_no = _CHR_PER_GROUP

    cands = {}      # 标准名 -> (原始名, 长度)
    for seqid, desc, length in entries:
        if _is_excluded(seqid):
            continue
        if tetraploid:
            g = _group_from_name(seqid)
            if not g:
                d = _from_description(desc)
                g = d if (d and d[0]) else None
            if not g:
                continue
            group, number = g
            if not (1 <= number <= max_no):
                continue
            std = "%s%02d" % (group, number)
        else:
            n = None
            d = _from_description(desc)
            if d and d[0] is None:
                n = d[1]
            if n is None:
                n = _chr_number_from_name(seqid)
            if n is None or not (1 <= n <= max_no):
                continue
            std = "Chr%02d" % n

        prev = cands.get(std)
        if prev is None:
            cands[std] = (seqid, length)
        elif length and prev[1] and length > prev[1]:
            # 同一标准名撞车：保留更长的那条（染色体总比 scaffold 长）
            cands[std] = (seqid, length)

    expect = 2 * max_no if tetraploid else max_no
    if len(cands) != expect:
        return {}
    return {std: v[0] for std, v in cands.items()}


def main(argv=None):
    """从 stdin（或 --entries 文件）读 ``seqid<TAB>描述<TAB>长度``，
    输出 ``标准名<TAB>原始序列名<TAB>长度``。"""
    ap = argparse.ArgumentParser(description="identify chromosomes of a genome")
    ap.add_argument("--ploidy", required=True,
                    help="allotetraploid / diploid")
    ap.add_argument("--entries", help="entries TSV，默认读 stdin")
    args = ap.parse_args(argv)

    fh = open(args.entries) if args.entries else sys.stdin
    entries = []
    try:
        for line in fh:
            if not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            seqid = f[0]
            desc = f[1] if len(f) > 1 else ""
            try:
                length = int(f[2]) if len(f) > 2 and f[2] else 0
            except ValueError:
                length = 0
            entries.append((seqid, desc, length))
    finally:
        if args.entries:
            fh.close()

    mapping = chromosome_map(entries, args.ploidy)
    if not mapping:
        print(f"[ERROR] 染色体认不全（ploidy={args.ploidy}，"
              f"共 {len(entries)} 条序列）", file=sys.stderr)
        return 3

    lengths = {seqid: length for seqid, _, length in entries}
    for std in sorted(mapping):
        orig = mapping[std]
        print(f"{std}\t{orig}\t{lengths.get(orig, 0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
