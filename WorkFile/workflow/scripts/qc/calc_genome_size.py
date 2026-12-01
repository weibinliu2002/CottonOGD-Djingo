#!/usr/bin/env python3
"""从 assembly_stats.json 读取基因组大小。

真实数据只经过 calc_assembly_stats 一次 FASTA 扫描，assembly-stats 的
``total_length`` 即基因组总长度、``number`` 即序列条数。本脚本直接复用这
两个字段，不再二次扫描 genome FASTA。
"""
import argparse
import json
import os
import sys


def main():
    ap = argparse.ArgumentParser(description="从 assembly_stats.json 提取基因组大小")
    ap.add_argument("--stats", required=True, help="calc_assembly_stats 产出的 JSON")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.stats, "r", encoding="utf-8") as fh:
        stats = json.load(fh)
    # assembly-stats 必然包含这些键；缺失说明上游产物不完整，直接报错而不是猜测。
    try:
        total = int(stats["total_length"])
        count = int(stats["number"])
    except (KeyError, TypeError, ValueError) as exc:
        print(
            f"[ERROR] {args.stats} 缺少 total_length/number: {exc}",
            file=sys.stderr,
        )
        return 2

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"genome_size": total, "sequence_count": count}, fh, indent=2)
    print(f"[OK] genome_size={total} sequence_count={count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
