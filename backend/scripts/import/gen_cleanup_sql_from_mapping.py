#!/usr/bin/env python
"""
把 query_best_og.json 映射转成可直接用 mysql 执行的清理 SQL（分批、可干跑）。

用法：
    python gen_cleanup_sql_from_mapping.py \
        --mapping /tmp/query_best_og.json \
        --output /tmp/cleanup_eggnog_v2.sql \
        [--batch-size 2000] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import django
django.setup()

from django.db import connection  # noqa: E402
from CottonOGD.models import GeneMaster  # noqa: E402


def resolve_gene_ids(queries):
    mapping = {}
    candidates = set()
    for q in queries:
        candidates.add(q)
        base = q.rsplit('.', 1)[0] if '.' in q else q
        candidates.add(base)
    cand_list = list(candidates)
    gene_rows = {}
    CHUNK = 5000
    for i in range(0, len(cand_list), CHUNK):
        chunk = cand_list[i:i + CHUNK]
        for gid, dbid in GeneMaster.objects.filter(geneid__in=chunk).values_list('geneid', 'id'):
            gene_rows[gid] = dbid
    for q in queries:
        dbid = gene_rows.get(q)
        if dbid is None:
            base = q.rsplit('.', 1)[0] if '.' in q else q
            dbid = gene_rows.get(base)
        if dbid is not None:
            mapping[q] = dbid
    return mapping


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mapping', required=True, help='query_best_og.json')
    ap.add_argument('--output', required=True, help='输出 SQL 文件')
    ap.add_argument('--batch-size', type=int, default=2000)
    ap.add_argument('--dry-run', action='store_true', help='输出 SELECT 统计而非执行语句')
    args = ap.parse_args()

    with open(args.mapping, 'r', encoding='utf-8') as fh:
        best = json.load(fh)
    print(f'Loaded {len(best)} queries')

    q2db = resolve_gene_ids(best.keys())
    print(f'Resolved {len(q2db)} gene db_ids')

    db_best = {}
    for q, info in best.items():
        dbid = q2db.get(q)
        if dbid is None:
            continue
        if dbid not in db_best:
            db_best[dbid] = info
    print(f'Distinct gene db_ids: {len(db_best)}')

    # get eggnog source id
    with connection.cursor() as c:
        c.execute("SELECT id FROM annotation_source WHERE name='eggnog'")
        row = c.fetchone()
        if not row:
            print('No eggnog source')
            return
        eggnog_sid = row[0]

    # Ensure entry ids for all best OGs
    best_ogs = sorted({info['best_og'] for info in db_best.values()})
    entry_ids = {}
    CHUNK = 2000
    for i in range(0, len(best_ogs), CHUNK):
        chunk = best_ogs[i:i + CHUNK]
        with connection.cursor() as c:
            for acc in chunk:
                c.execute("SELECT id FROM annotation_entry WHERE source_id=%s AND accession=%s", [eggnog_sid, acc])
                r = c.fetchone()
                if r:
                    entry_ids[acc] = r[0]
                else:
                    c.execute("INSERT INTO annotation_entry(source_id, accession) VALUES (%s, %s)", [eggnog_sid, acc])
                    entry_ids[acc] = c.lastrowid
    print(f'Ensured {len(entry_ids)} entry ids')

    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)
    with open(args.output, 'w', encoding='utf-8') as fh:
        fh.write('USE cottonogd-ortho;\n\n')
        fh.write(f'SET @egg_source_id = {eggnog_sid};\n\n')

        # Dry-run: stats
        if args.dry_run:
            fh.write('-- DRY RUN: statistics only\n')
            fh.write('SELECT \n')
            fh.write('  SUM(cnt) AS total_eggnog_rows,\n')
            fh.write('  COUNT(*) AS distinct_genes\n')
            fh.write('FROM (\n')
            fh.write('  SELECT g.gene_id, COUNT(*) AS cnt\n')
            fh.write('  FROM gene_annotation_v2 g JOIN annotation_entry e ON g.annotation_entry_id = e.id\n')
            fh.write('  WHERE g.source_id = @egg_source_id\n')
            fh.write('  GROUP BY g.gene_id\n')
            fh.write(') t;\n\n')
            # per-gene stats: how many rows to delete/keep
            fh.write('-- Per-gene breakdown (first 20):\n')
            fh.write('SELECT g.gene_id, e.accession\n')
            fh.write('FROM gene_annotation_v2 g JOIN annotation_entry e ON g.annotation_entry_id = e.id\n')
            fh.write('WHERE g.source_id = @egg_source_id\n')
            fh.write('ORDER BY g.gene_id LIMIT 20;\n')
            print(f'Dry-run stats SQL written to {args.output}')
            return

        # Real cleanup SQL
        dbids = list(db_best.keys())
        fh.write('START TRANSACTION;\n\n')

        for i in range(0, len(dbids), args.batch_size):
            batch = dbids[i:i + args.batch_size]
            placeholders = ','.join(str(x) for x in batch)

            # Collect statements for this batch
            deletes = []
            updates = []
            inserts = []

            for dbid in batch:
                info = db_best[dbid]
                best_og = info['best_og']
                best_entry = entry_ids[best_og]
                extra = {k: v for k, v in {
                    'query': info['query'],
                    'seed_ortholog': info['seed_ortholog'],
                    'eggNOG_OGs': info['eggNOG_OGs'],
                }.items() if v}
                import json
                extra_json = json.dumps(extra, ensure_ascii=False).replace("'", "''")

                # Existing rows for this gene (we'll decide in SQL via CASE)
                # But we need to know existing accessions to determine delete vs update
                # We'll emit SQL that does: DELETE where accession != best_og; UPDATE where = best_og; INSERT if missing
                deletes.append(f"(gene_id = {dbid} AND accession != '{best_og}')")
                updates.append(f"(gene_id = {dbid} AND accession = '{best_og}')")
                # For insert: we can't easily check missing in pure SQL without left join;
                # emit an INSERT IGNORE for the best og (will skip if already exists)
                inserts.append(
                    f"({dbid}, {best_entry}, NULL, NULL, NULL, '{extra_json}', {eggnog_sid})"
                )

            if deletes:
                fh.write(f'DELETE FROM gene_annotation_v2\n')
                fh.write(f'WHERE source_id = @egg_source_id AND (\n')
                fh.write('  OR '.join(deletes) + '\n')
                fh.write(');\n\n')
            if updates:
                fh.write(f'UPDATE gene_annotation_v2\n')
                fh.write(f'SET extra = CASE\n')
                # Build CASE for extra per gene
                for dbid in batch:
                    info = db_best[dbid]
                    best_og = info['best_og']
                    extra = {k: v for k, v in {
                        'query': info['query'],
                        'seed_ortholog': info['seed_ortholog'],
                        'eggNOG_OGs': info['eggNOG_OGs'],
                    }.items() if v}
                    extra_json = json.dumps(extra, ensure_ascii=False).replace("'", "''")
                    fh.write(f"  WHEN gene_id = {dbid} AND accession = '{best_og}' THEN '{extra_json}'\n")
                fh.write('END,\n')
                fh.write('    evalue = NULL,\n')
                fh.write('    score = NULL,\n')
                fh.write('    hit_rank = NULL\n')
                fh.write(f'WHERE source_id = @egg_source_id AND (\n')
                fh.write('  OR '.join(updates) + '\n')
                fh.write(');\n\n')
            if inserts:
                fh.write(f'INSERT IGNORE INTO gene_annotation_v2\n')
                fh.write(f'(gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id)\n')
                fh.write('VALUES\n')
                fh.write(',\n'.join(inserts) + ';\n\n')

        fh.write('COMMIT;\n')

    print(f'Cleanup SQL written to {args.output}')


if __name__ == '__main__':
    main()
