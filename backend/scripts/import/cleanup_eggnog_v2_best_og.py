#!/usr/bin/env python
"""EggNOG v2 存量清理脚本。

目标：从 gene_annotation_v2 中删除每个基因多条 eggNOG 行，保留唯一最佳 OG
并把 extra 收敛为 slim 形式。

依赖两个文件：
  - emapper annotations：data/annotation_db/eggnog/eggnog.emapper.annotations
  - SequenceIDs.txt：对应 /data/wbliu/data/Function2/SequenceIDs.txt（每行 internal_id: protein_id）
映射链：
  emapper query (internal_id) --internal-id--> SequenceIDs.txt protein_id --protein_to_geneid--> geneid --genemaster--> db_id

最佳 OG 规则：
  按 max_annot_lvl 的 taxid（如 "35493|Streptophyta" 的首段数字 35493）在
  eggNOG_OGs 中 @35493| 匹配的唯一 OG；无匹配则回退首个有效 OG。

用法：
    cd /data/web/CottonOGD/OGD/backend
    source venv/bin/activate
    DJANGO_SETTINGS_MODULE=mysite.settings PYTHONPATH=. python scripts/import/cleanup_eggnog_v2_best_og.py \
        --emapper data/annotation_db/eggnog/eggnog.emapper.annotations \
        --sequence-ids /data/wbliu/data/CottonOGD/Function2/SequenceIDs.txt \
        [--dry-run]
支持 --dry-run，不执行 DB 变更。

注意：先前端工程确认线上 eggnog 字典已按 OG 去重（65,312 条），目前仅清理 gene_annotation_v2
存量中可能存在的“同一个基因对应多条不同 OG 的行”。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict

# ── Django setup ──
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')
import django
django.setup()

from django.db import connection, transaction
from django.conf import settings

from CottonOGD.models import GeneMaster  # noqa: E402


# ── 映射：内部ID → 蛋白ID ──
def load_sequence_ids(path: str) -> dict:
    """读取 SequenceIDs.txt，返回 {internal_id: protein_id}。"""
    mapping = {}
    with open(path, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            if ': ' not in line:
                continue
            internal, protein = line.rstrip('\n').split(': ', 1)
            internal = internal.strip()
            protein = protein.strip()
            if not internal or not protein:
                continue
            mapping[internal] = protein
    return mapping


def protein_to_geneid(protein_id: str) -> str:
    """Ghir_A01G013020.1 -> Ghir_A01G013020（去最后一个 .版本后缀）。"""
    if '.' in protein_id:
        base, suffix = protein_id.rsplit('.', 1)
        if suffix.isdigit():
            return base
    return protein_id


# ── 最佳 OG 规则 ──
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


# ── 解析 emapper：计算每个 query 的最佳 OG ──
def parse_emapper_best(emapper_path: str, seq_id_map: dict) -> dict:
    """返回 {query: {best_og, seed_ortholog, eggNOG_OGs, protein_id_mapped, query}}。

    对每个 query：
      - 用 seq_id_map 把 internal_id 映射到 protein_id（如 176_42210 -> Ghir_A02G005680.1）
      - 再用 protein_to_geneid 得到 geneid
      - 再用 genemaster.id 得到 db_id
      - 从 eggNOG_OGs / max_annot_lvl 中挑最佳 OG
    """
    best = {}
    with open(emapper_path, encoding='utf-8', errors='replace') as fh:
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

            # 1) 映射 internal_id -> protein_id -> geneid -> db_id
            protein_id = seq_id_map.get(query)
            if protein_id is None:
                # 尝试蛋白 ID 直取（查库）——暂不做，走映射链
                continue
            geneid = protein_to_geneid(protein_id)

            # 2) 按 max_annot_lvl 选最佳 OG
            best_og = _pick_eggnog_og(ogs_raw, maxlvl) or _first_og(ogs_raw)
            if not best_og:
                continue

            best[query] = {
                'query': query,
                'best_og': best_og,
                'seed_ortholog': seed or None,
                'eggNOG_OGs': ogs_raw or None,
                'protein_id': protein_id,
                'geneid': geneid,
            }
    return best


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
    ap.add_argument('--sequence-ids', required=True,
                    help='Path to SequenceIDs.txt (e.g. /data/wbliu/data/Function2/SequenceIDs.txt)')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--batch-size', type=int, default=2000)
    args = ap.parse_args()

    print('[1/5] 读取 SequenceIDs.txt ...')
    seq_id_map = load_sequence_ids(args.sequence_ids)
    print(f'  internal_id 映射数: {len(seq_id_map)}')

    print('[2/5] 解析 emapper，计算每个 query 的最佳 OG ...')
    best = parse_emapper_best(args.emapper, seq_id_map)
    print(f'  queries with best OG: {len(best)}')

    # 3) group by db_id
    # build geneid -> db_id via GeneMaster
    print('[3/5] 构建 geneid -> db_id 映射 ...')
    with connection.cursor() as c:
        c.execute("SELECT geneid, id FROM genemaster")
        geneid_to_dbid = {row[0]: row[1] for row in c.fetchall()}
    print(f'  geneid_to_dbid: {len(geneid_to_dbid)} entries')

    db_best = {}
    resolved = 0
    for q, info in best.items():
        geneid = info.get('geneid')
        if geneid is None:
            continue
        dbid = geneid_to_dbid.get(geneid)
        if dbid is None:
            # fallback: try stripping version suffix from protein_id again or check alias
            # but skip if can't resolve
            continue
        resolved += 1
        if dbid not in db_best:
            db_best[dbid] = info
    print(f'  resolved to db_id: {resolved}/{len(best)}  distinct gene db_ids: {len(db_best)}')

    if not db_best:
        print('  没有可清理的记录（未能解析出 db_id），退出。')
        return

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
    for i in range(0, len(best_ogs), 2000):
        chunk = best_ogs[i:i + 2000]
        with transaction.atomic():
            for acc in chunk:
                ensure_source_and_entry('eggnog', acc, source_cache, entry_cache)
        if (i // 2000) % 10 == 0:
            print(f'  entries ensured: {min(i + 2000, len(best_ogs))}/{len(best_ogs)}')
    print(f'  entry cache size: {len(entry_cache)}')

    print('[4/5] 清理多余 OG 行，保留/写入最佳 OG ...')
    dbids = list(db_best.keys())
    total_deleted = 0
    total_inserted = 0
    total_updated = 0
    total_kept_as_update = 0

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
                'query': info['protein_id'],
                'seed_ortholog': info['seed_ortholog'],
                'eggNOG_OGs': info['eggNOG_OGs'],
            }.items() if v}
            extra_json = json.dumps(extra, ensure_ascii=False)
            best_entry_id = entry_cache[(eggnog_sid, best_og)]

            rows = by_gene.get(dbid, [])
            kept_one = False
            for rid, gid, acc, old_extra, eid in rows:
                if acc == best_og and not kept_one:
                    # keep this row, update extra to slim form, null evidence
                    to_update.append((rid, extra_json))
                    kept_one = True
                    total_kept_as_update += 1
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
    print(f'  deleted={total_deleted} updated={total_updated} inserted={total_inserted} kept_as_update={total_kept_as_update}')
    if args.dry_run:
        print('  (dry-run, no DB changes)')


if __name__ == '__main__':
    main()
