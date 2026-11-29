"""根据基因 ID 查询注释（v2 关联表：gene_annotation_v2 + annotation_entry）。

旧的 ``gene_annotation`` / ``annotation_detail`` 表已由迁移 0062-0064 拆分并
删除，关联关系改存 ``gene_annotation_v2``，条目存 ``annotation_entry``。
本模块用原生 SQL 读取 v2 表，并尽量通过注释描述索引（SQLite 字典）补齐
description 等展示字段；索引未构建时只返回 accession 等基础字段。
"""
from __future__ import annotations

import logging

from django.db import connection

logger = logging.getLogger(__name__)

_MAX_IDS = 5000

_ANNOTATION_COLUMNS = (
    'id', 'annotation_id', 'description', 'protein_name', 'gene_name',
    'species', 'ox', 'pe', 'sv', 'full_header', 'accession', 'pfam_type',
    'clan', 'model_length', 'gathering_threshold', 'cog_category',
    'cog_class', 'eggnog_og', 'other_info',
)


def _as_id_list(id_id) -> list[int]:
    """统一成去重后的整数 db_id 列表；非法值忽略。"""
    if id_id in (None, '', []):
        return []
    values = id_id if isinstance(id_id, (list, tuple, set)) else [id_id]
    ids: list[int] = []
    for value in values:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    return list(dict.fromkeys(ids))[:_MAX_IDS]


def _lookup_descriptions(rows: list[dict]) -> None:
    """用注释描述索引补齐 description / name（索引不可用时静默跳过）。"""
    try:
        from CottonOGD.server.annotations import dictionary
    except Exception:  # noqa: BLE001 索引模块缺失不应影响主流程
        return
    by_source: dict[str, list[str]] = {}
    for row in rows:
        source = row['source']['name']
        if source in getattr(dictionary, 'DICT_SOURCES', ()):
            by_source.setdefault(source, []).append(
                row['annotation']['annotation_id'])
    if not by_source:
        return
    for source, accessions in by_source.items():
        try:
            result = dictionary.lookup_many(source, accessions)
        except Exception:  # noqa: BLE001 索引未构建等情况
            continue
        entry_map = {item.get('accession'): item
                     for item in result.get('results', []) if item}
        for row in rows:
            if row['source']['name'] != source:
                continue
            entry = entry_map.get(row['annotation']['annotation_id'])
            if not entry:
                continue
            if entry.get('description'):
                row['annotation']['description'] = entry['description']
            if entry.get('name') and not row['annotation'].get('protein_name'):
                row['annotation']['protein_name'] = entry['name']


def get_annotation(id_id):
    """根据基因 db_id 查询注释信息（gene_annotation_v2）。

    Returns:
        [{id_id, genome_id, source: {id, name, description},
          annotation: {id, annotation_id, description, ...}}]
    """
    ids = _as_id_list(id_id)
    if not ids:
        return []

    placeholders = ','.join(['%s'] * len(ids))
    sql = f"""
        SELECT ge.gene_id, ge.evalue, ge.score, ge.hit_rank, ge.extra,
               ae.id AS entry_id, ae.accession, ae.name AS entry_name,
               ae.description AS entry_description, ae.category,
               ae.metadata,
               src.id AS source_id, src.name AS source_name,
               src.description AS source_description,
               gm.genome_id AS genome_name
          FROM gene_annotation_v2 ge
          JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id
          JOIN annotation_source src ON src.id = ae.source_id
          LEFT JOIN genemaster gm ON gm.id = ge.gene_id
         WHERE ge.gene_id IN ({placeholders})
         ORDER BY ge.gene_id, src.name, ae.accession
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, ids)
        rows = cursor.fetchall()

    result: list[dict] = []
    for (gene_id, evalue, score, hit_rank, extra, entry_id, accession,
         entry_name, entry_description, category, metadata,
         source_id, source_name, source_description, genome_name) in rows:
        annotation = {key: None for key in _ANNOTATION_COLUMNS}
        annotation.update({
            'id': entry_id,
            'annotation_id': accession,
            'description': entry_description,
            'accession': accession,
        })
        if isinstance(metadata, dict):
            for key, value in metadata.items():
                if key not in annotation or annotation.get(key) in (None, ''):
                    annotation[key] = value
        if entry_name and not annotation.get('protein_name'):
            annotation['protein_name'] = entry_name
        annotation['other_info'] = {
            'evalue': evalue,
            'score': score,
            'hit_rank': hit_rank,
            'category': category,
            'extra': extra,
        }
        result.append({
            'id_id': gene_id,
            'genome_id': genome_name,
            'source': {
                'id': source_id,
                'name': source_name,
                'description': source_description,
            },
            'annotation': annotation,
        })

    _lookup_descriptions(result)
    return result


def get_annotation_source():
    """获取所有注释来源。"""
    with connection.cursor() as cursor:
        cursor.execute('SELECT id, name, description FROM annotation_source '
                       'ORDER BY id')
        rows = cursor.fetchall()
    return [{'id': row[0], 'name': row[1], 'description': row[2]}
            for row in rows]


def get_genes_by_annotation_id(annotation_id: str, genome_ids: list = None):
    """根据注释 accession 查关联基因 db_id 列表（可按基因组 name 过滤）。"""
    if not annotation_id:
        return []
    sql = """
        SELECT ge.gene_id
          FROM gene_annotation_v2 ge
          JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id
         WHERE ae.accession = %s
    """
    params: list = [annotation_id]
    if genome_ids:
        names = [str(g) for g in genome_ids if g]
        if names:
            placeholders = ','.join(['%s'] * len(names))
            sql += (' AND ge.gene_id IN (SELECT id FROM genemaster '
                    f'WHERE genome_id IN ({placeholders}))')
            params.extend(names)
    sql += ' ORDER BY ge.gene_id'
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return [row[0] for row in cursor.fetchall()]
