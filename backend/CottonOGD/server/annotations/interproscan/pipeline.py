"""InterProScan 三级流水线：分类 -> 去重 -> 关联 -> 存储。

存储策略（遵循“不用新建表，source 里标注，表只存关系，描述等在字典”）：
- annotation_source.name: interpro_l1 / interpro_l2 / interpro_l3
- annotation_entry: (source, accession, category) 唯一；accession=IPR或Signature ID；
  category=Analysis（L2/L3）或 'interpro'（L1）；name/description 留空（走 SQLite 字典）
- gene_annotation_v2: gene_id + annotation_entry_id + source_id + extra
  extra 仅存关联关系 {"ipr":"IPR..."}（L2/L3 有 IPR 时）；无坐标/score/evalue/GO/Pathway
- 描述信息由 SQLite 字典（interproscan.sqlite）按 accession 提供

幂等：同一 (gene_id, annotation_entry_id) 不重复插入；重跑先按 source 清理目标基因旧行
由调用方控制（全量导入）或依赖唯一键跳过。
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from django.db import connection

from .config import (
    LEVEL_L1, LEVEL_L2, LEVEL_L3, LEVEL_SOURCES,
    classify_analysis,
)
from .parser import parse_tsv_file, iter_tsv

logger = logging.getLogger(__name__)

_INSERT_ENTRY_SQL = (
    'INSERT INTO annotation_entry (source_id, accession, name, description, category, metadata) '
    'VALUES (%s,%s,%s,%s,%s,%s)'
)
_SELECT_ENTRY_SQL = (
    'SELECT id FROM annotation_entry WHERE source_id=%s AND accession=%s AND category=%s'
)
_INSERT_V2_SQL = (
    'INSERT INTO gene_annotation_v2 '
    '(gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id) '
    'VALUES (%s,%s,%s,%s,%s,%s,%s)'
)


def _ensure_source_id(source_name: str) -> int:
    with connection.cursor() as cur:
        cur.execute('SELECT id FROM annotation_source WHERE name=%s', [source_name])
        row = cur.fetchone()
        if row:
            return int(row[0])
        cur.execute('INSERT INTO annotation_source (name) VALUES (%s)', [source_name])
        return int(cur.lastrowid)


def _norm_acc(acc: str | None) -> str | None:
    if not acc:
        return None
    a = str(acc).strip()
    if not a or a == '-':
        return None
    return a


def _norm_desc(desc: str | None) -> str:
    if not desc:
        return ''
    d = str(desc).strip()
    return '' if d == '-' else d


def _desc_key(desc: str | None) -> str:
    # 用于 L3 去重 key 的归一化描述（不改变存储原值）
    return ' '.join(_norm_desc(desc).split()).lower()


def build_tiers(records: Iterable[dict]) -> dict:
    """将标准化记录构建为三级去重结构。

    输入记录字段：protein_accession, analysis, signature_accession,
    signature_description, interpro_accession, interpro_description。
    protein_accession 在此阶段作为 gene_key（调用方可先映射为 gene_id）。

    返回:
      {
        'l1': {(gene_key, ipr): {'ipr': ipr, 'desc': desc}},
        'l2': {(gene_key, analysis, sig): {'analysis','sig','desc','ipr'}},
        'l3': {(gene_key, analysis, sig, desc_key): {'analysis','sig','desc','ipr'}},
      }
    """
    l1: dict[tuple, dict] = {}
    l2: dict[tuple, dict] = {}
    l3: dict[tuple, dict] = {}

    for rec in records:
        gene = rec.get('protein_accession') or rec.get('gene_key')
        analysis = _norm_acc(rec.get('analysis'))
        sig = _norm_acc(rec.get('signature_accession'))
        sig_desc = _norm_desc(rec.get('signature_description'))
        ipr = _norm_acc(rec.get('interpro_accession'))
        ipr_desc = _norm_desc(rec.get('interpro_description'))
        if not gene or not analysis or not sig:
            continue

        level, _subtype = classify_analysis(analysis)

        # L1：有效 IPR
        if ipr and ipr.upper().startswith('IPR'):
            k1 = (gene, ipr)
            if k1 not in l1:
                l1[k1] = {'gene': gene, 'ipr': ipr, 'desc': ipr_desc}
            elif not l1[k1]['desc'] and ipr_desc:
                l1[k1]['desc'] = ipr_desc

        # L2/L3 证据：无 IPR 也保留
        if level == LEVEL_L2:
            k2 = (gene, analysis, sig)
            if k2 not in l2:
                l2[k2] = {
                    'gene': gene, 'analysis': analysis, 'sig': sig,
                    'desc': sig_desc, 'ipr': ipr if ipr and ipr.upper().startswith('IPR') else None,
                }
            else:
                # 同一签名多区间只保留一条；补全缺失描述/IPR
                cur = l2[k2]
                if not cur['desc'] and sig_desc:
                    cur['desc'] = sig_desc
                if not cur['ipr'] and ipr and ipr.upper().startswith('IPR'):
                    cur['ipr'] = ipr
        else:
            dk = _desc_key(sig_desc)
            k3 = (gene, analysis, sig, dk)
            if k3 not in l3:
                l3[k3] = {
                    'gene': gene, 'analysis': analysis, 'sig': sig,
                    'desc': sig_desc, 'ipr': ipr if ipr and ipr.upper().startswith('IPR') else None,
                }
            else:
                cur = l3[k3]
                if not cur['desc'] and sig_desc:
                    cur['desc'] = sig_desc
                if not cur['ipr'] and ipr and ipr.upper().startswith('IPR'):
                    cur['ipr'] = ipr

    return {'l1': l1, 'l2': l2, 'l3': l3}


def _ensure_entries(source_id: int, items: list[tuple[str, str, str | None, str | None]]) -> dict[tuple[str, str], int]:
    """确保 annotation_entry 存在。items: [(accession, category, name, description), ...]
    返回 {(accession, category): entry_id}。
    """
    result: dict[tuple[str, str], int] = {}
    if not items:
        return result
    # 去重
    uniq = {}
    for acc, cat, name, desc in items:
        uniq[(acc, cat)] = (acc, cat, name, desc)
    keys = list(uniq.keys())
    CHUNK = 2000
    with connection.cursor() as cur:
        for i in range(0, len(keys), CHUNK):
            chunk = keys[i:i + CHUNK]
            # 批量查询已有
            ph = ','.join(['(%s,%s,%s)'] * len(chunk))
            params = []
            for acc, cat in chunk:
                params.extend([source_id, acc, cat])
            # MySQL 不支持 VALUES row constructor in older forms consistently; use OR chain fallback
        # 简单逐批 select+insert（entry 表很小，通常 <10万）
        for acc, cat in keys:
            cur.execute(_SELECT_ENTRY_SQL, [source_id, acc, cat])
            row = cur.fetchone()
            if row:
                result[(acc, cat)] = int(row[0])
                continue
            _, _, name, desc = uniq[(acc, cat)]
            cur.execute(_INSERT_ENTRY_SQL, [source_id, acc, name, desc, cat, None])
            result[(acc, cat)] = int(cur.lastrowid)
    return result


def _existing_pairs(source_id: int, gene_ids: list[int]) -> set[tuple[int, int]]:
    if not gene_ids:
        return set()
    pairs: set[tuple[int, int]] = set()
    CHUNK = 5000
    with connection.cursor() as cur:
        for i in range(0, len(gene_ids), CHUNK):
            chunk = gene_ids[i:i + CHUNK]
            ph = ','.join(['%s'] * len(chunk))
            cur.execute(
                f'SELECT gene_id, annotation_entry_id FROM gene_annotation_v2 '
                f'WHERE source_id=%s AND gene_id IN ({ph})',
                [source_id, *chunk],
            )
            pairs.update((int(g), int(e)) for g, e in cur.fetchall())
    return pairs


def _insert_v2(source_id: int, rows: list[tuple[int, int, str | None]]) -> int:
    """rows: (gene_id, entry_id, ipr_or_none)"""
    if not rows:
        return 0
    gene_ids = list({r[0] for r in rows})
    existing = _existing_pairs(source_id, gene_ids)
    to_insert = []
    for gene_id, entry_id, ipr in rows:
        if (gene_id, entry_id) in existing:
            continue
        existing.add((gene_id, entry_id))
        extra = json.dumps({'ipr': ipr}, ensure_ascii=False) if ipr else None
        to_insert.append((gene_id, entry_id, None, None, None, extra, source_id))
    if not to_insert:
        return 0
    CHUNK = 5000
    with connection.cursor() as cur:
        for i in range(0, len(to_insert), CHUNK):
            cur.executemany(_INSERT_V2_SQL, to_insert[i:i + CHUNK])
    return len(to_insert)


def store_tiers(tiers: dict, gene_id_map: dict[str, int] | None = None,
                *, replace_gene_ids: set[int] | None = None) -> dict:
    """将 build_tiers 结果写入现有 v2 表（source 分级标注）。

    gene_id_map: protein/gene key -> genemaster.id。若 None，则 key 必须已是 int gene_id。
    replace_gene_ids: 若提供，先删除这些 gene 在 L1/L2/L3 source 下的旧 v2 行（幂等重建）。
    """
    stats = {'l1_entries': 0, 'l2_entries': 0, 'l3_entries': 0,
             'l1_rows': 0, 'l2_rows': 0, 'l3_rows': 0,
             'skipped_unmapped': 0}

    def gid(key):
        if gene_id_map is None:
            return int(key) if str(key).isdigit() else None
        v = gene_id_map.get(key)
        if v is not None:
            return int(v)
        if str(key).isdigit():
            return int(key)
        return None

    src_l1 = _ensure_source_id(LEVEL_L1)
    src_l2 = _ensure_source_id(LEVEL_L2)
    src_l3 = _ensure_source_id(LEVEL_L3)

    if replace_gene_ids:
        _delete_gene_rows(replace_gene_ids, [src_l1, src_l2, src_l3])

    # L1
    l1_items = []  # (acc, cat, name, desc)
    l1_rows = []   # (gene_id, acc, cat, ipr)
    for rec in tiers['l1'].values():
        g = gid(rec['gene'])
        if g is None:
            stats['skipped_unmapped'] += 1
            continue
        ipr = rec['ipr']
        cat = 'interpro'
        l1_items.append((ipr, cat, None, rec.get('desc') or None))
        l1_rows.append((g, ipr, cat, None))
    e1 = _ensure_entries(src_l1, l1_items)
    stats['l1_entries'] = len(e1)
    stats['l1_rows'] = _insert_v2(src_l1, [(g, e1[(acc, cat)], ipr)
                                           for g, acc, cat, ipr in l1_rows if (acc, cat) in e1])

    # L2
    l2_items = []
    l2_rows = []
    for rec in tiers['l2'].values():
        g = gid(rec['gene'])
        if g is None:
            stats['skipped_unmapped'] += 1
            continue
        acc, cat = rec['sig'], rec['analysis']
        l2_items.append((acc, cat, None, rec.get('desc') or None))
        l2_rows.append((g, acc, cat, rec.get('ipr')))
    e2 = _ensure_entries(src_l2, l2_items)
    stats['l2_entries'] = len(e2)
    stats['l2_rows'] = _insert_v2(src_l2, [(g, e2[(acc, cat)], ipr)
                                           for g, acc, cat, ipr in l2_rows if (acc, cat) in e2])

    # L3
    l3_items = []
    l3_rows = []
    for rec in tiers['l3'].values():
        g = gid(rec['gene'])
        if g is None:
            stats['skipped_unmapped'] += 1
            continue
        acc, cat = rec['sig'], rec['analysis']
        l3_items.append((acc, cat, None, rec.get('desc') or None))
        l3_rows.append((g, acc, cat, rec.get('ipr')))
    e3 = _ensure_entries(src_l3, l3_items)
    stats['l3_entries'] = len(e3)
    stats['l3_rows'] = _insert_v2(src_l3, [(g, e3[(acc, cat)], ipr)
                                           for g, acc, cat, ipr in l3_rows if (acc, cat) in e3])

    return stats


def _delete_gene_rows(gene_ids: set[int], source_ids: list[int]) -> int:
    if not gene_ids or not source_ids:
        return 0
    gids = list(gene_ids)
    sids = list(source_ids)
    total = 0
    with connection.cursor() as cur:
        for i in range(0, len(gids), 5000):
            chunk = gids[i:i + 5000]
            gph = ','.join(['%s'] * len(chunk))
            sph = ','.join(['%s'] * len(sids))
            cur.execute(
                f'DELETE FROM gene_annotation_v2 WHERE source_id IN ({sph}) AND gene_id IN ({gph})',
                [*sids, *chunk],
            )
            total += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return total


def process_records(records: Iterable[dict], gene_id_map: dict[str, int] | None = None,
                    *, replace_gene_ids: set[int] | None = None) -> dict:
    tiers = build_tiers(records)
    stats = store_tiers(tiers, gene_id_map=gene_id_map, replace_gene_ids=replace_gene_ids)
    stats['input_records'] = sum(1 for _ in [])  # consumed; caller can pass len
    return stats


def process_tsv(path: str | Path, gene_id_map: dict[str, int] | None = None,
                *, replace_gene_ids: set[int] | None = None) -> dict:
    records = parse_tsv_file(path)
    tiers = build_tiers(records)
    stats = store_tiers(tiers, gene_id_map=gene_id_map, replace_gene_ids=replace_gene_ids)
    stats['input_records'] = len(records)
    stats['l1_unique'] = len(tiers['l1'])
    stats['l2_unique'] = len(tiers['l2'])
    stats['l3_unique'] = len(tiers['l3'])
    return stats
