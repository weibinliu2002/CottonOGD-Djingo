#!/usr/bin/env python3
"""Collect per-genome annotation results into a single results/annotation/ tree.

The workflow keeps each genome's annotation output under
``results/genome/<species>/annotation/<source>/``. This script mirrors them
into ``results/annotation/<source>/<species>/`` as **symlinks** (no copies),
so the three annotation families can be browsed as one flat collection:

    results/annotation/eggnog/<species>/...
    results/annotation/uniprot/<species>/...
    results/annotation/interproscan/<species>/...

Only the sources that actually produced files for a genome are linked, and
stale links (target file gone) are removed so the tree never points at
missing data.
"""
import argparse
import os
import sys

# 三类注释来源（与 annotation.smk 中的目录名一致）
SOURCES = ("eggnog", "uniprot", "interproscan")


def _link_dir(src_dir, dst_dir):
    """把 src_dir 下的文件软链到 dst_dir，返回链接数。"""
    count = 0
    if not os.path.isdir(src_dir):
        return 0
    os.makedirs(dst_dir, exist_ok=True)
    for name in sorted(os.listdir(src_dir)):
        src = os.path.join(src_dir, name)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(dst_dir, name)
        rel = os.path.relpath(src, dst_dir)
        if os.path.islink(dst):
            if os.readlink(dst) == rel:
                count += 1
                continue
            os.remove(dst)
        elif os.path.exists(dst):
            # 目标已是真实文件：不覆盖，跳过。
            continue
        os.symlink(rel, dst)
        count += 1
    return count


def _prune_empty(dst_dir):
    """删除空目录（没有链接的基因组目录）。"""
    if not os.path.isdir(dst_dir):
        return
    for name in os.listdir(dst_dir):
        path = os.path.join(dst_dir, name)
        if os.path.isdir(path) and not os.listdir(path):
            os.rmdir(path)


def main():
    ap = argparse.ArgumentParser(
        description="把逐基因组注释结果软链到 results/annotation/ 下")
    ap.add_argument("--results-dir", required=True,
                    help="results/genome/（每个子目录是一个基因组）")
    ap.add_argument("--out-dir", required=True, help="results/annotation/")
    args = ap.parse_args()

    if not os.path.isdir(args.results_dir):
        print(f"[ERROR] results dir not found: {args.results_dir}", file=sys.stderr)
        return 2

    totals = {}
    for species in sorted(os.listdir(args.results_dir)):
        species_dir = os.path.join(args.results_dir, species)
        if not os.path.isdir(species_dir):
            continue
        for source in SOURCES:
            src_dir = os.path.join(species_dir, "annotation", source)
            if not os.path.isdir(src_dir):
                continue
            dst_dir = os.path.join(args.out_dir, source, species)
            n = _link_dir(src_dir, dst_dir)
            if n:
                totals[source] = totals.get(source, 0) + n

    for source in SOURCES:
        _prune_empty(os.path.join(args.out_dir, source))

    print(f"[OK] annotation links: {totals}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
