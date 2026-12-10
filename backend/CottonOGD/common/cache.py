"""Redis 缓存键规范与通用缓存助手。

统一各域缓存 key 前缀，避免冲突；提供 get_or_set 薄封装。
"""
from __future__ import annotations

import hashlib
import json

from django.core.cache import cache

# key 前缀注册表（域 -> 前缀）
PREFIX = {
    'session': 'auth_token:',        # 会话 token -> uuid
    'session_temp': 'uuid_session:', # 会话临时文件槽
    'search': 'cache:search:',
    'genes': 'cache:genes:',
    'annotations': 'cache:annotations:',
    'expression': 'cache:expression:',
    'orthofinder': 'cache:orthofinder:',
    'conversion': 'cache:conversion:',
    'synteny': 'cache:synteny:',
    'structure': 'cache:structure:',
}


def make_key(domain: str, *parts) -> str:
    """构造规范缓存 key：cache:<domain>:<part1>:<part2>:..."""
    return PREFIX.get(domain, f'cache:{domain}:') + ':'.join(str(p) for p in parts)


def hash_key(domain: str, payload) -> str:
    """对任意 payload（dict/list/str）构造哈希 key，用于长参数缓存。"""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           default=str)
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:24]
    return make_key(domain, digest)


def get_or_set(key: str, producer, *, ttl: int = 3600):
    """缓存 get_or_set；producer 返回 None 时不缓存。"""
    value = cache.get(key)
    if value is not None:
        return value
    value = producer()
    if value is not None:
        cache.set(key, value, ttl)
    return value
