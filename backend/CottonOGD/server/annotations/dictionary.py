"""统一注释字典查询服务（server 层，纯数据层无 HTTP 依赖）。

满足任务第七节要求：
- lookup_one / lookup_many 统一入口；
- SQLite 只读批量查询（底层走 server/annotation_index）；
- Redis 缓存 Key 含索引版本；
- Redis 不可用时回退 SQLite 直查；
- 缺失 accession 返回明确 missing 状态；
- Gene/OG 查询先从 MySQL 获取关联，再批量查询 SQLite；
- iTAK 直接查询 MySQL（Family 表），不经过 SQLite；
- 网站 API 不依赖原始注释数据库与大型 TSV。

#attachment:SKILL.md #attachment:ANNOTATION_INDEX_HANDOFF.md
"""
from __future__ import annotations

import json
import logging

from django.core.cache import cache
from django.db import connection

from CottonOGD.common.cache import make_key
from CottonOGD.common.errors import InvalidValueError, INDEX_NOT_READY, ServiceError
from CottonOGD.server import annotation_index as idx

logger = logging.getLogger(__name__)

DICT_SOURCES = ('uniprot', 'interproscan', 'eggnog', 'go', 'ko', 'pathway')

DOMAIN_NAMESPACES = (
    'PF', 'SM', 'CDD', 'PTHR', 'SSF', 'G3DSA', 'PIRSF', 'TIGR',
    'PR', 'MF', 'NF', 'ANTIFAM', 'interpro',
)


def _version() -> str:
    """当前索引版本；不可用抛 INDEX_NOT_READY。"""
    version = idx.current_version()
    if not version:
        raise ServiceError(
            '注释索引不可用：未构建或版本目录为空',
            code=INDEX_NOT_READY)
    return version


def _cache_get(key: str):
    try:
        return cache.get(key)
    except Exception:
        logger.warning('Redis 缓存不可用，回退 SQLite 直查', exc_info=True)
        return None


def _cache_set(key: str, value, ttl: int = 3600) -> None:
    try:
        cache.set(key, value, ttl)
        return None
    except Exception:
        logger.warning('Redis 缓存写入失败（不影响查询）', exc_info=True)
        return None


def lookup_one(source: str, accession: str) -> dict:
    """查询单个注释条目（带版本化 Redis 缓存，回退 SQLite）。

    Returns:
        {source, accession, found, entry|None, missing|None, version}
        missing: 'MISSING'（字典中无此 accession）或 'INDEX_NOT_READY'
    """
    source = _validate_source(source)
    accession = str(accession or '').strip()
    if not accession:
        raise InvalidValueError('accession is required')
    version = _version()
    source_path = idx.version_path(version, idx._dict_filename(source))
    if not source_path.exists():
        return {
            'source': source,
            'accession': accession,
            'found': False,
            'entry': None,
            'missing': 'INDEX_NOT_READY',
            'version': version,
            'cached': False,
        }
    key = make_key('annotations', 'dict', version, source, accession)
    cached = _cache_get(key)
    if cached is not None:
        cached = dict(cached)
        cached['cached'] = True
        return cached
    result = idx.lookup_one(source, accession, version)
    payload = {
        'source': source,
        'accession': accession,
        'found': bool(result.get('found')),
        'entry': result.get('entry'),
        'missing': result.get('missing') or (
            None if result.get('found') else 'MISSING'),
        'version': version,
    }
    _cache_set(key, payload)
    return payload


def lookup_many(source: str, accessions: list) -> dict:
    """批量查询注释条目（带版本化 Redis 缓存，回退 SQLite）。

    Returns:
        {source, version, results:[...], missing:[...], found:bool}
    """
    source = _validate_source(source)
    if isinstance(accessions, str):
        accessions = [a.strip() for a in accessions.split(',') if a.strip()]
    accessions = [str(a or '').strip() for a in (accessions or [])]
    accessions = [a for a in accessions if a]
    if not accessions:
        raise InvalidValueError('accessions is required')
    version = _version()

    results = []
    missing_cached = set()
    uncached = []
    for acc in accessions:
        key = make_key('annotations', 'dict', version, source, acc)
        cached = _cache_get(key)
        if cached is None:
            uncached.append(acc)
        elif cached.get('found'):
            results.append(cached['entry'])
        else:
            missing_cached.add(acc)

    if uncached:
        batch = idx.lookup_many(source, uncached, version)
        for entry in batch.get('entries') or []:
            acc = entry.get('accession')
            results.append(entry)
            _cache_set(
                make_key('annotations', 'dict', version, source, acc),
                {'found': True, 'entry': entry, 'missing': None})
        for acc in uncached:
            if acc not in {
                    e.get('accession') for e in (batch.get('entries') or [])}:
                missing_cached.add(acc)
                _cache_set(
                    make_key('annotations', 'dict', version, source, acc),
                    {'found': False, 'entry': None, 'missing': 'MISSING'})

    return {
        'source': source,
        'version': version,
        'results': results,
        'missing': sorted(missing_cached),
        'found': bool(results),
    }


def _validate_source(source: str) -> str:
    source = str(source or '').strip().lower()
    if source not in DICT_SOURCES:
        raise InvalidValueError(
            f"source 必须为 {'/'.join(DICT_SOURCES)}（iTAK 走 v1/tf/ 接口）")
    return source


def gene_annotations(db_id: int, source: str) -> dict:
    """Gene 注释：MySQL 取该基因的 AnnotationEntry 关联，再批量查 SQLite 字典补描述。

    当前模式：始终使用统一查询所有来源（source 参数目前未生效，始终查所有来源）。
    原 source 指定的 MySQL 查询分支已注释，防止因切换回旧实现导致速度问题。

    - source 为空/None：统一查询所有来源，返回该基因在所有字典中能查到的注释（missing 也按来源区分）。
    - source 指定：保留兼容性，但当前分支已注释，实际始终为统一查询。
    """
    version = _version()
    with connection.cursor() as cursor:
        # if source:
        #     cursor.execute(
        #         '... WHERE ge.gene_id = %s AND s.name = %s',
        #         (db_id, source))
        # else:
        cursor.execute(
            'SELECT ge.gene_id, ge.annotation_entry_id, ge.evalue,\n'
            '                      ge.score, ge.hit_rank, ge.extra,\n'
            '                      ae.source_id, ae.accession, s.name AS source_name\n'
            '                 FROM gene_annotation_v2 ge\n'
            '                 JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id\n'
            '                 JOIN annotation_source s ON s.id = ae.source_id\n'
            '                WHERE ge.gene_id = %s',
            (db_id,),
        )
        rows = cursor.fetchall()

    by_source = {}
    for row in rows:
        source_name = row[8]
        by_source.setdefault(source_name, []).append(row)

    # InterProScan 各成员库 source（pfam/cdd/... 及 interproscan=IPR）共用同字典
    from CottonOGD.server.annotations.interproscan.config import SOURCE_LEVELS
    interpro_sources = ('interproscan', *SOURCE_LEVELS)
    annotations = []
    for source_name, source_rows in by_source.items():
        dict_source = ('interproscan' if source_name in interpro_sources
                       else source_name)
        if dict_source not in DICT_SOURCES:
            for row in source_rows:
                annotations.append({
                    'source': source_name,
                    'accession': row[7],
                    'gene_id': row[0],
                    'name': None,
                    'description': None,
                    'evalue': row[2],
                    'score': row[3],
                    'hit_rank': row[4],
                    'entry_id': row[1],
                })
            continue
        accessions = [row[7] for row in source_rows]
        dict_result = lookup_many(dict_source, accessions)
        entry_map = {
            e['accession']: e
            for e in (dict_result.get('results') or [])
        }
        for row in source_rows:
            entry = entry_map.get(row[7])
            annotations.append({
                'source': source_name,
                'accession': row[7],
                'name': entry.get('name') if entry else None,
                'description': entry.get('description') if entry else None,
                'evalue': row[2],
                'score': row[3],
                'hit_rank': row[4],
                'entry_id': row[1],
                'missing': entry is None,
            })

    return {
        'db_id': db_id,
        'version': version,
        'total': len(annotations),
        'annotations': annotations,
    }


def orthogroup_annotations(og_id: str, source: str) -> dict:
    """OG 注释：MySQL 取 OG 成员基因 -> 聚合成员注释 -> 批量查 SQLite。

    只做轻量聚合（来源 x 计数 + 描述），避免展开大 OG 全部成员。
    """
    from CottonOGD.models import OrthofinderOgGene

    version = _version()
    og_id = str(og_id or '').strip()
    if not og_id:
        return {'og_id': og_id, 'version': version,
                'total': 0, 'annotations': []}
    gene_ids = list(
        OrthofinderOgGene.objects.filter(og_code=og_id)
        .values_list('geneid', flat=True)[:5000])
    if not gene_ids:
        return {'og_id': og_id, 'version': version,
                'total': 0, 'annotations': []}

    with connection.cursor() as cursor:
        if source:
            cursor.execute(
                'SELECT ae.source_id, s.name AS source_name, ae.accession,\n'
                '                          COUNT(*) AS gene_count\n'
                '                     FROM gene_annotation_v2 ge\n'
                '                     JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id\n'
                '                     JOIN annotation_source s ON s.id = ae.source_id\n'
                '                    WHERE ge.gene_id IN %s AND s.name = %s\n'
                '                    GROUP BY ae.source_id, ae.accession',
                [tuple(gene_ids), source],
            )
        else:
            cursor.execute(
                'SELECT ae.source_id, s.name AS source_name, ae.accession,\n'
                '                          COUNT(*) AS gene_count\n'
                '                     FROM gene_annotation_v2 ge\n'
                '                     JOIN annotation_entry ae ON ae.id = ge.annotation_entry_id\n'
                '                     JOIN annotation_source s ON s.id = ae.source_id\n'
                '                    WHERE ge.gene_id IN %s\n'
                '                    GROUP BY ae.source_id, ae.accession',
                [tuple(gene_ids)],
            )
        rows = cursor.fetchall()

    by_source = {}
    for source_id, source_name, accession, gene_count in rows:
        by_source.setdefault(source_name, []).append(
            (accession, gene_count))

    annotations = []
    for source_name, source_rows in by_source.items():
        dict_source = ('interproscan' if source_name in (
            'interproscan', *SOURCE_LEVELS) else source_name)
        if dict_source not in DICT_SOURCES:
            for accession, gene_count in source_rows:
                annotations.append({
                    'source': source_name,
                    'accession': accession,
                    'gene_count': gene_count,
                    'name': None,
                    'description': None,
                })
            continue
        accessions = [r[0] for r in source_rows]
        dict_result = lookup_many(dict_source, accessions)
        entry_map = {
            e['accession']: e
            for e in (dict_result.get('results') or [])
        }
        for accession, gene_count in source_rows:
            entry = entry_map.get(accession)
            annotations.append({
                'source': source_name,
                'accession': accession,
                'gene_count': gene_count,
                'name': entry.get('name') if entry else None,
                'description': entry.get('description') if entry else None,
                'missing': entry is None,
            })

    annotations.sort(key=lambda a: -a.get('gene_count', 0))
    return {
        'og_id': og_id,
        'version': version,
        'total': len(annotations),
        'annotations': annotations,
    }


def itak_classification(db_id: int = 0, gene_id: str = '', genome: str = '',
                        family: str = '', category: str = '',
                        limit: int = 50) -> dict:
    """iTAK 分类查询（Family 表：TF/TR/PK 家族分类关系）。

    支持按 db_id / gene_id / genome / family / category 过滤。
    """
    from CottonOGD.models import Family
    from CottonOGD.server.genes.id_resolver import resolve_input_ids

    limit = max(1, min(int(limit or 50), 500))
    qs = Family.objects.all()
    if db_id:
        qs = qs.filter(id=db_id)
    elif gene_id:
        db_ids = resolve_input_ids(gene_id, genome)
        if not db_ids:
            return {'total': 0, 'results': [],
                    'hint': f'未解析到基因 {gene_id!r}'}
        qs = qs.filter(id__in=db_ids)
    if genome:
        qs = qs.filter(genome__name=genome)
    if family:
        qs = qs.filter(class_name=family)
    if category:
        qs = qs.filter(TF_class=category.upper())
    rows = list(qs.values(
        'id_id', 'geneid', 'genome__name', 'TF_class',
        'class_name', 'TF_name',
    )[:limit])
    return {
        'total': len(rows),
        'results': rows,
        'hint': '' if rows else '无匹配 iTAK 分类记录',
    }
