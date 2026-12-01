#!/usr/bin/env python
"""从 gene_assembly 回填 genemaster / transcriptmaster 的坐标列。

背景
----
`genemaster`（约 1700 万行）与 `transcriptmaster`（约 1800 万行）原先没有坐标，
区间检索只能先扫 GFF。这里把 `gene_assembly` 中 type='gene'/'mRNA' 的
seqid/start/end/strand 一次性回填到两张主表，之后即可直接按
`genome + chromosome + start/end` 查询。

用法（在 backend 目录下）
------------------------
    ./venv/bin/python scripts/import/backfill_gene_coords.py --table both

幂等：只更新 `chromosome IS NULL` 的行，可中断后重跑；按主键分批提交，
避免单个大事务。执行顺序必须是：

    1. migrate 0067_add_master_coordinates          （加列/索引）
    2. 本脚本                                         （回填坐标）
    3. scripts/import/repair_transcript_coords.py    （补漏：mRNA 缺失/ID 提取）
    4. migrate 0070_delete_gene_info                 （删 gene_assembly）

注意：mRNA 的 ID 必须取 attributes 中**第一个** `ID=`，否则带
`original_ID=` 等键的物种（如 G.turneri）会整体匹配失败。本脚本的
TRANSCRIPT_SQL 已修正，补漏见 repair_transcript_coords.py。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

# 允许直接 `python scripts/import/backfill_gene_coords.py`
BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')

import django  # noqa: E402

django.setup()

from django.db import connection  # noqa: E402

# 单批 UPDATE 在主库压力大时可能超过 60s（settings 的 read_timeout），
# 断连会让脚本半途退出；此处关闭底层 pymysql 的读超时。
connection.ensure_connection()
connection.connection._read_timeout = None

GENE_SQL = """
UPDATE genemaster g
JOIN gene_assembly ga
  ON ga.id_id = g.id AND ga.type = 'gene'
SET g.chromosome = ga.seqid,
    g.start = ga.start,
    g.end = ga.end,
    g.strand = ga.strand
WHERE g.id > %s AND g.id <= %s
  AND g.chromosome IS NULL
"""

# mRNA 行 attributes 形如 `ID=<transcriptid>;Parent=<geneid>;`
#
# 注意：必须取**第一个** ID= 而不是最后一个——部分物种的 attributes 里
# 还有 `original_ID=` / `orig_transcript_id=` 等键，用 SUBSTRING_INDEX(...,-1)
# 会截到错误的值（G.turneri 的转录本全部因此没回填上）。
TRANSCRIPT_SQL = """
UPDATE transcriptmaster t
JOIN gene_assembly ga
  ON ga.id_id = t.id_id
 AND ga.type = 'mRNA'
 AND ga.attributes LIKE 'ID=%%'
 AND t.transcriptid = SUBSTRING_INDEX(
       SUBSTRING(ga.attributes, LOCATE('ID=', ga.attributes) + 3), ';', 1)
SET t.chromosome = ga.seqid,
    t.start = ga.start,
    t.end = ga.end,
    t.strand = ga.strand
WHERE t.id > %s AND t.id <= %s
  AND t.chromosome IS NULL
"""


def _max_id(table: str) -> int:
    with connection.cursor() as cur:
        cur.execute(f'SELECT COALESCE(MAX(id), 0) FROM {table}')
        return int(cur.fetchone()[0])


def backfill(table: str, sql: str, *, batch_size: int, start_id: int,
             stop_id: int | None, sleep: float) -> None:
    last = max(start_id - 1, 0)
    max_id = stop_id if stop_id is not None else _max_id(table)
    if max_id <= last:
        print(f'[{table}] 无待处理区间 (max_id={max_id})')
        return

    total = 0
    chunks = 0
    started = time.time()
    print(f'[{table}] 开始回填 id ({last}, {max_id}] '
          f'batch={batch_size}', flush=True)
    while last < max_id:
        upper = min(last + batch_size, max_id)
        with connection.cursor() as cur:
            cur.execute(sql, [last, upper])
            affected = cur.rowcount
        total += max(affected, 0)
        last = upper
        chunks += 1
        elapsed = time.time() - started
        rate = last / elapsed if elapsed else 0
        print(f'[{table}] id<={last} 本批 {affected} 累计 {total} '
              f'{rate:,.0f} id/s {elapsed:.0f}s', flush=True)
        if sleep:
            time.sleep(sleep)

    print(f'[{table}] 完成：{chunks} 批，更新 {total} 行，'
          f'耗时 {time.time() - started:.0f}s', flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description='从 gene_assembly 回填 genemaster/transcriptmaster 坐标')
    parser.add_argument('--table', choices=('gene', 'transcript', 'both'),
                        default='both')
    parser.add_argument('--batch-size', type=int, default=50000,
                        help='每批主键区间大小（默认 50000）')
    parser.add_argument('--start-id', type=int, default=1,
                        help='从该主键开始（中断续跑用）')
    parser.add_argument('--stop-id', type=int, default=None,
                        help='处理到该主键为止（默认取 MAX(id)）')
    parser.add_argument('--sleep', type=float, default=0,
                        help='每批后休眠秒数，减轻主库压力')
    args = parser.parse_args()

    targets = {
        'gene': ('genemaster', GENE_SQL),
        'transcript': ('transcriptmaster', TRANSCRIPT_SQL),
    }
    names = list(targets) if args.table == 'both' else [args.table]

    for name in names:
        table, sql = targets[name]
        backfill(table, sql, batch_size=args.batch_size,
                 start_id=args.start_id, stop_id=args.stop_id,
                 sleep=args.sleep)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
