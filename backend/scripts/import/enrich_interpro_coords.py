#!/usr/bin/env python
"""回填历史 InterProScan(domain) 行的坐标与证据字段。

背景
----
早期统一导入把 InterProScan 命中写入 gene_annotation_v2 的 source=``domain``，
但 extra 只保留了 {database, ipr_id, ipr_desc, query_internal}，没有坐标
(Start/Stop) 与打分 (evalue/score)。新的导入脚本 (unified_annotation_import.py /
functional.import_functional_annotation) 已经会写入这些字段，但存量 1840 万行需要
本脚本按 (query_internal, signature_accession) 从全局 inspr6.tsv 回填。

存储约定（与导入脚本一致）
--------------------------
- 证据列：gene_annotation_v2.evalue  <- tsv 第 9 列 (score/evalue)
- 描述/坐标：gene_annotation_v2.extra(JSON) 内追加 start/stop/evalue/score/status/
  date/ipr_id/ipr_desc/go_annotations/pathway_annotations

用法
----
    python scripts/import/enrich_interpro_coords.py --species TM-1 [--dry-run]
    python scripts/import/enrich_interpro_coords.py --species TM-1 --limit 100

按物种分批执行（每次只把该物种的目标行载入内存，避免一次性占用过多内存）。
幂等：重复运行结果一致。
"""
import argparse
import json
import os
import sys

import django

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

DEFAULT_TSV = os.path.join(BACKEND_ROOT, 'data', 'annotation_db', 'intrtproscan', 'inspr6.tsv')

# inspr6.tsv 列序（InterProScan 标准 15 列）
COL_ACCESSION = 4
COL_START = 6
COL_STOP = 7
COL_SCORE = 8
COL_STATUS = 9
COL_DATE = 10
COL_IPR = 11
COL_IPR_DESC = 12
COL_GO = 13
COL_PATHWAY = 14


def _clean(row, i):
    v = row[i].strip() if len(row) > i else ''
    return '' if v == '-' else v


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_targets(species, limit=None):
    """读取该物种 domain/interproscan 目标行，返回 {internal_id: [(row_id, accession)]}。"""
    from django.db import connection

    sql = (
        "SELECT ge.id, ge.extra, ae.accession "
        "FROM gene_annotation_v2 ge "
        "JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id "
        "JOIN annotation_source s ON s.id = ge.source_id "
        "JOIN genemaster g ON g.id = ge.gene_id "
        "JOIN species sp ON sp.id = g.genome_id "
        "WHERE s.name IN ('domain','interproscan') AND sp.name = %s"
    )
    params = [species]
    if limit:
        sql += " LIMIT %s"
        params.append(int(limit))

    internal_to_rows = {}
    with connection.cursor() as cur:
        cur.execute(sql, params)
        for row_id, extra, accession in cur.fetchall():
            if isinstance(extra, str):
                try:
                    extra = json.loads(extra)
                except ValueError:
                    continue
            internal = (extra or {}).get('query_internal')
            if not internal or not accession:
                continue
            internal_to_rows.setdefault(internal, []).append((row_id, accession))
    return internal_to_rows


def scan_positions(tsv_path, wanted_internals):
    """流式扫描 tsv，只保留 wanted_internals 的命中。

    返回 {(internal, accession): dict(start, stop, evalue, score, status, date,
    ipr_id, ipr_desc, go_annotations, pathway_annotations)}；同 key 取首条。
    """
    positions = {}
    total = 0
    with open(tsv_path, encoding='utf-8', errors='replace') as f:
        for line in f:
            total += 1
            if total % 2_000_000 == 0:
                print(f'  已扫描 {total:,} 行, 命中 key {len(positions):,}', flush=True)
            row = line.rstrip('\n').split('\t')
            if len(row) < 6:
                continue
            internal = row[0]
            if internal not in wanted_internals:
                continue
            accession = _clean(row, COL_ACCESSION)
            if not accession:
                continue
            key = (internal, accession)
            if key in positions:
                continue
            positions[key] = {
                'start': _clean(row, COL_START),
                'stop': _clean(row, COL_STOP),
                'evalue': _clean(row, COL_SCORE),
                'score': _clean(row, COL_SCORE),
                'status': _clean(row, COL_STATUS),
                'date': _clean(row, COL_DATE),
                'ipr_id': _clean(row, COL_IPR),
                'ipr_desc': _clean(row, COL_IPR_DESC),
                'go_annotations': _clean(row, COL_GO),
                'pathway_annotations': _clean(row, COL_PATHWAY),
            }
    print(f'  扫描完成: {total:,} 行, 命中 key {len(positions):,}', flush=True)
    return positions


def apply_updates(internal_to_rows, positions, batch_size=1000, dry_run=False):
    """把坐标/证据回填到 gene_annotation_v2。extra 使用 JSON_SET 局部更新。"""
    from django.db import connection

    json_set = (
        "JSON_SET(COALESCE(extra, JSON_OBJECT()), "
        "'$.start', %s, '$.stop', %s, '$.evalue', %s, '$.score', %s, "
        "'$.status', %s, '$.date', %s, '$.ipr_id', %s, '$.ipr_desc', %s, "
        "'$.go_annotations', %s, '$.pathway_annotations', %s)"
    )
    sql = f"UPDATE gene_annotation_v2 SET evalue=%s, extra={json_set} WHERE id=%s"

    pending = []
    updated = 0
    missing = 0

    def flush():
        nonlocal updated
        if dry_run or not pending:
            pending.clear()
            return
        with connection.cursor() as cur:
            cur.executemany(sql, pending)
        connection.commit()
        updated += len(pending)
        pending.clear()

    for internal, rows in internal_to_rows.items():
        for row_id, accession in rows:
            pos = positions.get((internal, accession))
            if not pos:
                missing += 1
                continue
            pending.append((
                _to_float(pos['evalue']),
                pos['start'], pos['stop'], pos['evalue'], pos['score'],
                pos['status'], pos['date'], pos['ipr_id'], pos['ipr_desc'],
                pos['go_annotations'], pos['pathway_annotations'],
                row_id,
            ))
            if len(pending) >= batch_size:
                flush()
    flush()
    return updated, missing


def main():
    parser = argparse.ArgumentParser(description='回填历史 InterProScan 行的坐标与证据')
    parser.add_argument('--species', required=True, help='物种名（species.name）')
    parser.add_argument('--tsv', default=DEFAULT_TSV, help='全局 inspr6.tsv 路径')
    parser.add_argument('--limit', type=int, default=None, help='最多处理的目标行数（调试）')
    parser.add_argument('--dry-run', action='store_true', help='只统计不写库')
    args = parser.parse_args()

    if not os.path.exists(args.tsv):
        parser.error(f'tsv 不存在: {args.tsv}')

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')
    django.setup()

    print(f'[1/3] 载入目标行 species={args.species} ...', flush=True)
    internal_to_rows = load_targets(args.species, limit=args.limit)
    target_rows = sum(len(v) for v in internal_to_rows.values())
    print(f'  目标基因内部ID {len(internal_to_rows):,}, 目标行 {target_rows:,}', flush=True)
    if not internal_to_rows:
        print('  无目标行，退出。')
        return

    print(f'[2/3] 扫描 tsv {args.tsv} ...', flush=True)
    positions = scan_positions(args.tsv, set(internal_to_rows.keys()))

    print('[3/3] 回填 gene_annotation_v2 ...', flush=True)
    updated, missing = apply_updates(internal_to_rows, positions, dry_run=args.dry_run)
    tag = '（dry-run 未写库）' if args.dry_run else ''
    print(f'  完成: 更新 {updated:,} 行, 未匹配 {missing:,} 行 {tag}')


if __name__ == '__main__':
    main()
