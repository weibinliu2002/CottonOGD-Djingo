"""InterProScan 三级流水线：分类 -> 去重 -> 关联 -> 存储。

存储策略（用户确认版）：
- annotation_source：每个 InterProScan 成员库一行（pfam/cdd/smart/...），
  级别由 source.level 标注（L1/L2/L3）；L1（IPR）统一用 'interproscan'；
- annotation_entry：只保留 accession + source_id；name/description/
  category/metadata/level 均不存（描述走 SQLite 字典）；
- gene_annotation_v2: gene_id + annotation_entry_id + source_id + extra；
  extra 仅存关联关系 {"ipr":"IPR..."}（L2/L3 有 IPR 时）；
  无坐标/score/evalue/GO/Pathway；
- 描述信息由 SQLite 字典（interproscan.sqlite）按 accession 提供。

幂等：同一 (gene_id, annotation_entry_id) 不重复插入；重跑由调用方
replace_gene_ids 先清理目标基因旧行。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Iterable

from django.db import connection

from .config import (
    LEVEL_L1, LEVEL_L2, LEVEL_L3, SOURCE_NAME,
    classify_analysis, analysis_source, SOURCE_LEVELS,
)
from .parser import parse_tsv_file

logger = logging.getLogger(__name__)

_INSERT_ENTRY_SQL = (
    'INSERT INTO annotation_entry (source_id, accession) VALUES (%s,%s)'
)
_SELECT_ENTRY_SQL = (
    'SELECT id FROM annotation_entry WHERE source_id=%s AND accession=%s'
)
_INSERT_V2_SQL = (
    'INSERT INTO gene_annotation_v2 '
    '(gene_id, annotation_entry_id, evalue, score, hit_rank, extra, source_id) '
    'VALUES (%s,%s,%s,%s,%s,%s,%s)'
)
_SELECT_SOURCE_SQL = 'SELECT id FROM annotation_source WHERE name=%s'
_INSERT_SOURCE_SQL = (
    'INSERT INTO annotation_source (name, description, level) VALUES (%s,%s,%s)'
)
_UPDATE_SOURCE_LEVEL_SQL = (
    'UPDATE annotation_source SET level=%s WHERE id=%s AND '
    '(level IS NULL OR level <> %s)'
)

# source_name -> (source_id, level) 进程内缓存
_SOURCE_ID_CACHE: dict[str, tuple[int, str | None]] = {}


def _ensure_source_id(source_name: str, level: str | None = None) -> int:
    """确保 annotation_source 行存在并（对 InterProScan 系）标注 level。

    带进程内缓存：批量迁移时同一 source 会被反复查询。
    """
    cached = _SOURCE_ID_CACHE.get(source_name)
    if cached is not None:
        sid, cached_level = cached
        if level and cached_level != level:
            with connection.cursor() as cur:
                cur.execute(_UPDATE_SOURCE_LEVEL_SQL, [level, sid, level])
            _SOURCE_ID_CACHE[source_name] = (sid, level)
        return sid
    with connection.cursor() as cur:
        cur.execute(_SELECT_SOURCE_SQL, [source_name])
        row = cur.fetchone()
        if row:
            sid = int(row[0])
            if level:
                cur.execute(_UPDATE_SOURCE_LEVEL_SQL, [level, sid, level])
            _SOURCE_ID_CACHE[source_name] = (sid, level)
            return sid
        cur.execute(_INSERT_SOURCE_SQL, [
            source_name,
            f'InterProScan {source_name} ({level or "-"})',
            level,
        ])
        sid = int(cur.lastrowid)
    _SOURCE_ID_CACHE[source_name] = (sid, level)
    return sid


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
                    'desc': sig_desc,
                    'ipr': ipr if ipr and ipr.upper().startswith('IPR') else None,
                }
            else:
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
                    'desc': sig_desc,
                    'ipr': ipr if ipr and ipr.upper().startswith('IPR') else None,
                }
            else:
                cur = l3[k3]
                if not cur['desc'] and sig_desc:
                    cur['desc'] = sig_desc
                if not cur['ipr'] and ipr and ipr.upper().startswith('IPR'):
                    cur['ipr'] = ipr

    return {'l1': l1, 'l2': l2, 'l3': l3}


def _ensure_entries(source_id: int, accessions: list[str]) -> dict[str, int]:
    """确保 annotation_entry 存在。只存 accession + source_id。

    返回 {accession: entry_id}。批量查询 + 批量插入（避免每个 accession 一次往返）。
    """
    result: dict[str, int] = {}
    if not accessions:
        return result
    uniq = sorted(set(accessions))
    CHUNK = 500
    with connection.cursor() as cur:
        for i in range(0, len(uniq), CHUNK):
            chunk = uniq[i:i + CHUNK]
            ph = ','.join(['%s'] * len(chunk))
            cur.execute(
                f'SELECT accession, id FROM annotation_entry '
                f'WHERE source_id=%s AND accession IN ({ph})',
                [source_id, *chunk])
            found = {acc: int(eid) for acc, eid in cur.fetchall()}
            missing = [acc for acc in chunk if acc not in found]
            if missing:
                # 唯一键 (source_id, accession)：MySQL 用 INSERT IGNORE 并发安全；
                # 其余后端先 SELECT 去重过，直接 INSERT 即可（无唯一约束时也不会冲突）
                if connection.vendor == 'mysql':
                    insert_sql = (
                        'INSERT IGNORE INTO annotation_entry (source_id, accession) '
                        'VALUES (%s,%s)')
                elif connection.vendor == 'sqlite':
                    insert_sql = (
                        'INSERT INTO annotation_entry (source_id, accession) '
                        'VALUES (%s,%s)')
                else:
                    insert_sql = (
                        'INSERT INTO annotation_entry (source_id, accession) '
                        'VALUES (%s,%s) ON CONFLICT (source_id, accession) DO NOTHING')
                cur.executemany(
                    insert_sql,
                    [(source_id, acc) for acc in missing])
                cur.execute(
                    f'SELECT accession, id FROM annotation_entry '
                    f'WHERE source_id=%s AND accession IN ({ph})',
                    [source_id, *chunk])
                found = {acc: int(eid) for acc, eid in cur.fetchall()}
            result.update(found)
    return result


def _existing_pairs(source_ids: list[int], gene_ids: list[int]) -> set[tuple[int, int]]:
    if not gene_ids or not source_ids:
        return set()
    pairs: set[tuple[int, int]] = set()
    CHUNK = 5000
    with connection.cursor() as cur:
        for i in range(0, len(gene_ids), CHUNK):
            chunk = gene_ids[i:i + CHUNK]
            ph_g = ','.join(['%s'] * len(chunk))
            ph_s = ','.join(['%s'] * len(source_ids))
            cur.execute(
                f'SELECT gene_id, annotation_entry_id FROM gene_annotation_v2 '
                f'WHERE source_id IN ({ph_s}) AND gene_id IN ({ph_g})',
                [*source_ids, *chunk],
            )
            pairs.update((int(g), int(e)) for g, e in cur.fetchall())
    return pairs


def _insert_v2(source_id: int, rows: list[tuple[int, int, str | None]],
               existing: set[tuple[int, int]]) -> int:
    """rows: (gene_id, entry_id, ipr_or_none)。existing 会被就地更新。"""
    if not rows:
        return 0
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


def _delete_gene_rows(gene_ids: set[int], source_ids: list[int]) -> int:
    if not gene_ids or not source_ids:
        return 0
    ids = list(gene_ids)
    deleted = 0
    CHUNK = 5000
    with connection.cursor() as cur:
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i:i + CHUNK]
            ph = ','.join(['%s'] * len(chunk))
            ph_src = ','.join(['%s'] * len(source_ids))
            cur.execute(
                f'DELETE FROM gene_annotation_v2 WHERE source_id IN ({ph_src}) '
                f'AND gene_id IN ({ph})',
                [*source_ids, *chunk],
            )
            deleted += cur.rowcount
    return deleted


def store_tiers(tiers: dict, gene_id_map: dict[str, int] | None = None,
                *, replace_gene_ids: set[int] | None = None) -> dict:
    """将 build_tiers 结果写入现有 v2 表（按 analysis 落对应 source）。

    gene_id_map: protein/gene key -> genemaster.id。若 None，则 key 必须已是 int gene_id。
    replace_gene_ids: 若提供，先删除这些 gene 的旧 InterProScan v2 行（幂等重建）。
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

    # 收集本批会写入的 source，用于 replace / 幂等检查
    analyses = set()
    for rec in tiers['l2'].values():
        analyses.add(rec['analysis'])
    for rec in tiers['l3'].values():
        analyses.add(rec['analysis'])
    source_ids: dict[str, int] = {}
    # L1 总是写到 interproscan
    source_ids[SOURCE_NAME] = _ensure_source_id(SOURCE_NAME, LEVEL_L1)
    for a in analyses:
        src_name, lvl = analysis_source(a)
        source_ids[src_name] = _ensure_source_id(src_name, lvl)

    if replace_gene_ids:
        _delete_gene_rows(replace_gene_ids, list(source_ids.values()))

    # 预先收集本批所有 gene，做一次幂等检查
    all_gene_ids: list[int] = []
    for bucket in (tiers['l1'], tiers['l2'], tiers['l3']):
        for rec in bucket.values():
            g = gid(rec['gene'])
            if g is not None:
                all_gene_ids.append(g)
    existing = _existing_pairs(list(source_ids.values()), list(set(all_gene_ids)))

    # L1：accession 即 IPR，source=interproscan
    l1_accs, l1_rows = [], []
    for rec in tiers['l1'].values():
        g = gid(rec['gene'])
        if g is None:
            stats['skipped_unmapped'] += 1
            continue
        l1_accs.append(rec['ipr'])
        l1_rows.append((g, rec['ipr'], None))
    e1 = _ensure_entries(source_ids[SOURCE_NAME], l1_accs)
    stats['l1_entries'] = len(e1)
    stats['l1_rows'] = _insert_v2(source_ids[SOURCE_NAME], [
        (g, e1[acc], ipr) for g, acc, ipr in l1_rows if acc in e1], existing)

    # L2 / L3：按 analysis 落到对应 source
    for level, key in ((LEVEL_L2, 'l2'), (LEVEL_L3, 'l3')):
        by_src: dict[str, list] = {}
        for rec in tiers[key].values():
            g = gid(rec['gene'])
            if g is None:
                stats['skipped_unmapped'] += 1
                continue
            src_name, _lvl = analysis_source(rec['analysis'])
            by_src.setdefault(src_name, []).append((g, rec['sig'], rec.get('ipr')))
        n_entries = 0
        n_rows = 0
        for src_name, rows in by_src.items():
            sid = source_ids[src_name]
            entries = _ensure_entries(sid, [acc for _g, acc, _ipr in rows])
            n_entries += len(entries)
            n_rows += _insert_v2(sid, [
                (g, entries[acc], ipr) for g, acc, ipr in rows if acc in entries
            ], existing)
        stats[f'{key}_entries'] = n_entries
        stats[f'{key}_rows'] = n_rows

    return stats


def process_records(records: Iterable[dict],
                    gene_id_map: dict[str, int] | None = None,
                    *, replace_gene_ids: set[int] | None = None) -> dict:
    """解析后的记录 -> 三级构建 -> 入库一步完成。"""
    tiers = build_tiers(records)
    return store_tiers(tiers, gene_id_map=gene_id_map,
                       replace_gene_ids=replace_gene_ids)


def process_tsv(path: str | Path,
                gene_id_map: dict[str, int] | None = None,
                *, replace_gene_ids: set[int] | None = None) -> dict:
    """TSV 文件 -> 解析 -> 入库。"""
    return process_records(parse_tsv_file(str(path)),
                           gene_id_map=gene_id_map,
                           replace_gene_ids=replace_gene_ids)
