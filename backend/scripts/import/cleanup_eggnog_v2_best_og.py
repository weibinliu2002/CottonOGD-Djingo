#!/usr/bin/env python
"""清理 gene_annotation_v2 中的 eggNOG 多 OG 行：每个基因只保留 max_annot_lvl 对应的唯一 OG。

背景：
- 旧导入把 eggNOG_OGs 里的所有 OG（各分类层级）都写成了 v2 行，导致一个基因多条注释。
- 新规则：max_annot_lvl 形如 "35493|Streptophyta"，只保留 eggNOG_OGs 中 @<taxid>| 匹配的那个 OG。
- extra 仅保留 query/seed_ortholog/eggNOG_OGs（文本，只存储）；evalue/score/hit_rank 置 NULL。

用法：
    cd /data/web/CottonOGD/OGD/backend
    source venv/bin/activate
    DJANGO_SETTINGS_MODULE=mysite.settings PYTHONPATH=. python scripts/import/cleanup_eggnog_v2_best_og.py \
        --emapper data/annotation_db/eggnog/eggnog.emapper.annotations [--dry-run]

注意：直接操作线上 MySQL，先 --dry-run 确认统计再执行。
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

from django.db import connection, transaction  # noqa: E402
from CottonOGD.models import GeneMaster  # noqa: E402


def _pick_eggnog_og(eggnog_ogs: str, max_annot_lvl: str) -> str | None:
    if not eggnog_ogs or not max_annot_lvl:
        return None
    taxid = str(max_annot_lvl).split('|')[0].strip()
    if not taxid:
        return None
    target = '@' + taxid + '|'
    for part in str(eggnog_ogs).split(','):
        part = part.strip()
        if target in part:
            og = part.split('@')[0].strip()
            if og and og != '-':
                return og
    target_end = '@' + taxid
    for part in str(eggnog_ogs).split(','):
        part = part.strip()
        if part.endswith(target_end):
            og = part.split('@')[0].strip()
            if og and og != '-':
                return og
    return None


def _first_og(eggnog_ogs: str) -> str | None:
    if not eggnog_ogs:
        return None
    for part in str(eggnog_ogs).split(','):
        og = part.strip().split('@')[0].strip()
        if og and og != '-':
            return og
    return None


def parse_emapper_best(path: str):
    """返回 {query: {best_og, seed_ortholog, eggnog_ogs, query}}。"""
    best = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if not line or line.startswith('#'):
                continue
            row = line.rstrip('\n').split('\t')
            if len(row) < 9:
                continue
            query = row[0].strip()
            if not query or query == 'query':
                continue
            seed = row[1].strip()
            ogs_raw = row[4].strip()
            maxlvl = row[5].strip()
            seed = '' if seed in ('', '-', 'nan', 'NaN') else seed
            ogs_raw = '' if ogs_raw in ('', '-', 'nan', 'NaN') else ogs_raw
            maxlvl = '' if maxlvl in ('', '-', 'nan', 'NaN') else maxlvl
            og = _pick_eggnog_og(ogs_raw, maxlvl) or _first_og(ogs_raw)
            if not og:
                continue
            best[query] = {
                'query': query,
                'best_og': og,
                'seed_ortholog': seed or None,
                'eggNOG_OGs': ogs_raw or None,
            }
    return best


def resolve_gene_ids(queries):
    """query -> (geneid, db_id)。"""
    mapping = {}
    # Build lookup by exact geneid and by stripping version suffix
    candidates = set()
    for q in queries:
        candidates.add(q)
        # strip version suffix like .1
        base = q.rsplit('.', 1)[0] if '.' in q else q
        candidates.add(base)
    # batch fetch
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


def ensure_source_and_entry(source_name: str, accession: str, source_cache: dict, entry_cache: dict):
    with connection.cursor() as c:
        if source_name not in source_cache:
            c.execute("SELECT id FROM annotation_source WHERE name=%s", [source_name])
            row = c.fetchone()
            if row:
                source_cache[source_name] = row[0]
            else:
                c.execute("INSERT INTO annotation_source(name) VALUES (%s)", [source_name])
                source_cache[source_name] = c.lastrowid
        sid = source_cache[source_name]
        key = (sid, accession)
        if key not in entry_cache:
            c.execute("SELECT id FROM annotation_entry WHERE source_id=%s AND accession=%s", [sid, accession])
            row = c.fetchone()
            if row:
                entry_cache[key] = row[0]
            else:
                c.execute(
                    "INSERT INTO annotation_entry(source_id, accession) VALUES (%s, %s)",
                    [sid, accession],
                )
                entry_cache[key] = c.lastrowid
        return sid, entry_cache[key]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--emapper', required=True)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--batch-size', type=int, default=2000)
    args = ap.parse_args()

    print('[1/5] 解析 emapper，计算每个 query 的最佳 OG ...')
    best = parse_emapper_best(args.emapper)
    print(f'  queries with best OG: {len(best)}')

    print('[2/5] 解析 query -> gene db_id ...')
    q2db = resolve_gene_ids(best.keys())
    print(f'  resolved genes: {len(q2db)} / {len(best)}')

    # group by db_id: a gene may have multiple query transcripts; pick first deterministically
    db_best = {}
    for q, info in best.items():
        dbid = q2db.get(q)
        if dbid is None:
            continue
        # keep first seen; transcripts of same gene should map to same best OG in practice
        if dbid not in db_best:
            db_best[dbid] = info
    print(f'  distinct gene db_ids: {len(db_best)}')

    source_cache, entry_cache = {}, {}
    # get eggnog source id
    with connection.cursor() as c:
        c.execute("SELECT id FROM annotation_source WHERE name='eggnog'")
        row = c.fetchone()
        if not row:
            print('No eggnog source found, nothing to do.')
            return
        eggnog_sid = row[0]
    source_cache['eggnog'] = eggnog_sid

    # Pre-resolve best OG entry IDs
    print('[3/5] 确保最佳 OG 的 annotation_entry 存在 ...')
    best_ogs = sorted({info['best_og'] for info in db_best.values()})
    for i in range(0, len(best_og)):
        pass
    # batch ensure
    CHUNK = 2000
    for i in range(0, len(best_ogs), CHUNK):
        chunk = best_ogs[i:i + CHUNK]
        with transaction.atomic():
            for acc in chunk:
                ensure_source_and_entry('eggnog', acc, source_cache, entry_cache)
        if (i // CHUNK) % 20 == 0:
            print(f'  entries ensured: {min(i + CHUNK, len(best_ogs))}/{len(best_ogs)}')
    print(f'  entry cache size: {len(entry_cache)}')

    print('[4/5] 清理多余 OG 行，保留/写入最佳 OG ...')
    dbids = list(db_best.keys())
    total_deleted = 0
    total_inserted = 0
    total_kept = 0
    total_updated = 0

    for i in range(0, len(dbids), args.batch_size):
        batch_ids = dbids[i:i + args.batch_size]
        # fetch existing eggnog rows for these genes
        placeholders = ','.join(['%s'] * len(batch_ids))
        with connection.cursor() as c:
            c.execute(
                f"""SELECT g.id, g.gene_id, e.accession, g.extra, g.annotation_entry_id
                    FROM gene_annotation_v2 g
                    JOIN annotation_entry e ON e.id = g.annotation_entry_id
                    WHERE g.source_id=%s AND g.gene_id IN ({placeholders})""",
                [eggnog_sid] + batch_ids,
            )
            existing = c.fetchall()

        # group existing by gene_id
        by_gene = defaultdict(list)
        for row in existing:
            by_gene[row[1]].append(row)  # (id, gene_id, accession, extra, entry_id)

        to_delete = []
        to_insert = []  # (gene_id, entry_id, extra_json)
        to_update = []  # (row_id, extra_json)

        for dbid in batch_ids:
            info = db_best[dbid]
            best_og = info['best_og']
            extra = {k: v for k, v in {
                'query': info['query'],
                'seed_ortholog': info['seed_ortholog'],
                'eggNOG_OGs': info['eggNOG_OGs'],
            }.items() if v}
            extra_json = json.dumps(extra, ensure_ascii=False)
            best_entry_id = entry_cache[(eggnog_sid, best_og)]

            rows = by_gene.get(dbid, [])
            kept_one = False
            for rid, gid, acc, old_extra, eid in rows:
                if acc == best_og and not kept_one:
                    # keep this row, but update extra to slim form and null evidence
                    to_update.append((rid, extra_json))
                    kept_one = True
                    total_kept += 1
                else:
                    to_delete.append(rid)
            if not kept_one:
                to_insert.append((dbid, best_entry_id, extra_json))

        if args.dry_run:
            total_deleted += len(to_delete)
            total_inserted += len(to_insert)
            total_updated += len(to_update)
        else:
            with transaction.atomic():
                with connection.cursor() as c:
                    if to_delete:
                        # delete in chunks to avoid huge IN
                        for j in range(0, len(to_delete), 5000):
                            chunk = to_delete[j:j + 5000]
                            ph = ','.join(['%s'] * len(chunk))
                            c.execute(f"DELETE FROM gene_annotation_v2 WHERE id IN ({ph})", chunk)
                        total_deleted += len(to_delete)
                    if to_update:
                        for rid, extra_json in to_update:
                            c.execute(
                                "UPDATE gene_annotation_v2 SET extra=%s, evalue=NULL, score=NULL, hit_rank=NULL WHERE id=%s",
                                [extra_json, rid],
                            )
                        total_updated += len(to_update)
                    if to_insert:
                        for gid, eid, extra_json in to_insert:
                            c.execute(
                                """INSERT INTO gene_annotation_v2
                                   (gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id)
                                   VALUES (%s, %s, NULL, NULL, NULL, %s, %s)""",
                                [gid, eid, extra_json, eggnog_sid],
                            )
                        total_inserted += len(to_insert)

        if (i // args.batch_size) % 20 == 0:
            print(f'  progress {min(i + args.batch_size, len(dbids))}/{len(dbids)} '
                  f'del={total_deleted} upd={total_updated} ins={total_inserted}')

    print('[5/5] 完成')
    print(f'  deleted={total_deleted} updated={total_updated} inserted={total_inserted} kept_as_update={total_kept}')
    if args.dry_run:
        print('  (dry-run, no DB changes)')


if __name__ == '__main__':
    main()
