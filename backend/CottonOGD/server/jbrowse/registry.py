"""JBrowse 多基因组注册表只读加载（无 HTTP 依赖）。

``registry.json`` 由 ``scripts/build_jbrowse_registry.py`` 生成；本模块按 mtime
做进程内缓存，避免每次请求都重新解析 1~2 MB JSON。
"""
from __future__ import annotations

import json
import os
import threading

from django.conf import settings

REGISTRY_PATH = os.path.join(str(settings.BASE_DIR), 'data', 'jbrowse',
                             'registry.json')

_lock = threading.Lock()
_cache = {'mtime': None, 'data': None}


class RegistryError(Exception):
    """注册表缺失或损坏。"""


def load_registry() -> dict:
    try:
        mtime = os.stat(REGISTRY_PATH).st_mtime
    except OSError as exc:
        raise RegistryError(
            f'registry not found: {REGISTRY_PATH}; '
            'run scripts/build_jbrowse_registry.py') from exc

    with _lock:
        if _cache['mtime'] == mtime and _cache['data'] is not None:
            return _cache['data']
        with open(REGISTRY_PATH, encoding='utf-8') as fh:
            data = json.load(fh)
        _cache['mtime'] = mtime
        _cache['data'] = data
        return data


def genome(genome_name: str) -> dict | None:
    return load_registry()['genomes'].get(genome_name)


def comparisons(source: str, target: str, kind: str = '') -> list[dict]:
    out = []
    for item in load_registry().get('comparisons', []):
        if item.get('source') != source or item.get('target') != target:
            continue
        if kind and item.get('type') != kind:
            continue
        out.append(item)
    return out


def bam_tracks(genome_name: str) -> list[dict]:
    return load_registry().get('bam', {}).get(genome_name, [])
