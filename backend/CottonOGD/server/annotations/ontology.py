"""GO / KO / Pathway 本体元数据（SQLite 字典，替代原 MySQL 术语表）。

数据源：``data/annotation_db/index/<version>/{go,ko,pathway}.sqlite``
（由 ``scripts/build_ontology_dictionaries.py`` 从 data/go_ontology/
原始文件生成；schema 同 annotation_index 字典）。

原 MySQL 表 go_term / ko_term / metabolic_pathway / pathway_enzyme /
category 已删除，术语与通路描述一律经本模块读取。
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache

from CottonOGD.server import annotation_index as idx

logger = logging.getLogger(__name__)


def _load_dict(source: str) -> list[dict]:
    """整表读入指定本体字典（进程内一次），失败返回空列表。"""
    version = idx.current_version()
    if not version:
        logger.warning('本体字典不可用：注释索引版本缺失（%s）', source)
        return []
    path = idx.version_path(version, idx._dict_filename(source))
    if not path.exists():
        logger.warning('本体字典缺失: %s', path)
        return []
    rows = []
    try:
        conn = idx.open_readonly_sqlite(path)
        try:
            cur = conn.cursor()
            cur.execute(
                'SELECT accession, name, description, category, metadata '
                'FROM dictionary')
            for acc, name, desc, cat, meta in cur.fetchall():
                rows.append({
                    'accession': acc,
                    'name': name or '',
                    'description': desc or '',
                    'category': cat or '',
                    'metadata': json.loads(meta) if meta else {},
                })
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        logger.warning('读取本体字典失败: %s', path, exc_info=True)
        return rows
    return rows


@lru_cache(maxsize=1)
def go_meta() -> dict:
    """GO:xxxxx -> {name, definition, namespace, go_type, obsolete, is_a, part_of}。

    含 alt_id 别名（指向同一术语）。namespace 为完整名（biological_process
    等），go_type 为短码（BP/MF/CC）。
    """
    from CottonOGD.server.annotations.gmt import NAMESPACE_TO_SHORT

    result: dict[str, dict] = {}
    for e in _load_dict('go'):
        acc = e['accession']
        meta = e['metadata'] or {}
        entry = {
            'name': e['name'],
            'definition': e['description'],
            'namespace': meta.get('namespace', ''),
            'go_type': NAMESPACE_TO_SHORT.get(
                meta.get('namespace', ''), 'Unknown'),
            'obsolete': bool(meta.get('obsolete')),
        }
        for rel in ('is_a', 'part_of'):
            if meta.get(rel):
                entry[rel] = meta[rel]
        # alt_id 别名也注册（metadata.alt_of 指向正式 GO）
        result[acc] = entry
    return result


@lru_cache(maxsize=1)
def ko_meta() -> dict:
    """Kxxxxx -> {name, full_name, ec_number, is_enzyme, pathways}。

    name 对齐原 MySQL ko_term.name（描述去符号前缀，含 [EC:x]）；
    full_name 为完整描述（<KO>  <原始描述>）。
    """
    result: dict[str, dict] = {}
    for e in _load_dict('ko'):
        meta = e['metadata'] or {}
        ec = meta.get('ec_number', '')
        result[e['accession']] = {
            'name': e['name'],
            'full_name': e['description'],
            'ec_number': ec if isinstance(ec, str) else '; '.join(ec),
            'is_enzyme': bool(meta.get('is_enzyme')),
            'pathways': meta.get('pathways', []),
        }
    return result


@lru_cache(maxsize=1)
def pathway_meta() -> dict:
    """pathway_id（5 位码）-> {name, full_name, ko_id, category_id, category_name, kos}。"""
    result: dict[str, dict] = {}
    for e in _load_dict('pathway'):
        meta = e['metadata'] or {}
        pid = meta.get('pathway_id') or e['accession'].lstrip('ko')
        result[pid] = {
            'name': e['name'],
            'full_name': e['description'],
            'ko_id': e['accession'],
            'category_id': meta.get('category_id', ''),
            'category_name': meta.get('category_name', ''),
            'category_path': meta.get('category_path', []),
            'kos': meta.get('kos', []),
        }
    return result


@lru_cache(maxsize=1)
def ko_pathway_map() -> dict:
    """KO -> [通路元数据]，由 pathway.kos 反转（原 pathway_enzyme 表）。"""
    by_ko: dict[str, list] = {}
    for pid, info in pathway_meta().items():
        for ko in info['kos']:
            by_ko.setdefault(ko, []).append(
                {k: info[k] for k in
                 ('name', 'full_name', 'ko_id', 'category_id', 'category_name')})
    return by_ko


def clear_cache() -> None:
    """清空进程内缓存（字典重建后调用，主要供测试）。"""
    go_meta.cache_clear()
    ko_meta.cache_clear()
    pathway_meta.cache_clear()
    ko_pathway_map.cache_clear()
