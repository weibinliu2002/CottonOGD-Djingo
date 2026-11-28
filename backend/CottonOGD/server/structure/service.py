"""蛋白结构相似性搜索服务（RCSB / HMMER / MMseqs2 / BLAST）。

收敛 views/protein3D.py：搜索器改为惰性工厂（避免导入期实例化外部工具），
结果统一返回 dict，缓存 key 走 common.cache 规范。
"""
from __future__ import annotations

import hashlib
import logging

from django.conf import settings
from django.core.cache import cache

from CottonOGD.common.cache import make_key
from CottonOGD.common.errors import (
    ConfigurationError,
    InvalidValueError,
    ServiceError,
    UpstreamError,
    ValidationError,
)
from CottonOGD.server.base3D import SearchMethod

logger = logging.getLogger(__name__)

CACHE_TTL = 604800
MIN_SEQUENCE_LENGTH = 5
MAX_TOP_N = 100

METHODS = [
    {'id': 'rcsb_api', 'name': 'RCSB 云端搜索',
     'description': '推荐，无需本地库，秒出结果', 'is_local': False},
    {'id': 'hmmer', 'name': 'HMMER 本地',
     'description': '远缘同源检测更强，需本地库', 'is_local': True},
    {'id': 'mmseqs2', 'name': 'MMseqs2 本地',
     'description': '速度最快，适合大批量，需本地库', 'is_local': True},
    {'id': 'blast', 'name': 'BLAST 本地',
     'description': '经典方法，需本地库', 'is_local': True},
]

_LOCAL_SEARCHERS: dict[str, object] = {}
_rcsb_searcher = None
_rcsb_failed = False


def _db_root(*parts) -> str:
    return str(settings.BASE_DIR.joinpath('data', 'EBI-PDB', *parts))


def get_searcher(method: str):
    """惰性构造搜索器；返回 None 表示 RCSB 初始化失败。"""
    global _rcsb_searcher, _rcsb_failed

    if method == SearchMethod.HMMER.value:
        if method not in _LOCAL_SEARCHERS:
            from CottonOGD.server.hmmer_search import HMMERSearcher
            _LOCAL_SEARCHERS[method] = HMMERSearcher(
                _db_root('pdb_seqres.fasta'))
        return _LOCAL_SEARCHERS[method]

    if method == SearchMethod.MMSEQS2.value:
        if method not in _LOCAL_SEARCHERS:
            from CottonOGD.server.mmseqs_search import MMseqs2Searcher
            _LOCAL_SEARCHERS[method] = MMseqs2Searcher(_db_root('mmseq2'))
        return _LOCAL_SEARCHERS[method]

    if method == SearchMethod.BLAST.value:
        if method not in _LOCAL_SEARCHERS:
            from CottonOGD.server.blast_search import BLASTSearcher
            _LOCAL_SEARCHERS[method] = BLASTSearcher(_db_root('blast'))
        return _LOCAL_SEARCHERS[method]

    if method == SearchMethod.RCSB_API.value:
        if _rcsb_searcher is None and not _rcsb_failed:
            try:
                from CottonOGD.server.rcsb_search import RCSBSearcher
                _rcsb_searcher = RCSBSearcher()
            except Exception as exc:  # noqa: BLE001
                logger.warning('RCSB searcher init failed: %s', exc)
                _rcsb_failed = True
        return _rcsb_searcher

    return None


def clean_sequence(raw) -> str:
    """去 FASTA 头/空白并转大写。"""
    text = raw or ''
    if not isinstance(text, str):
        raise ValidationError('sequence must be a string')
    seq = ''.join(line.strip() for line in text.strip().splitlines()
                  if not line.startswith('>')).upper()
    if not seq:
        raise ValidationError('sequence is required')
    if len(seq) < MIN_SEQUENCE_LENGTH:
        raise InvalidValueError(
            f'sequence too short (min {MIN_SEQUENCE_LENGTH} residues)')
    return seq


def list_methods() -> dict:
    """GET /v1/structure/methods/ 的响应数据。"""
    return {'methods': [dict(item) for item in METHODS]}


def _positive_int(value, name: str, *, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise InvalidValueError(f'{name} must be an integer') from None
    if number < 1 or number > maximum:
        raise InvalidValueError(f'{name} must be between 1 and {maximum}')
    return number


def _float_value(value, name: str, *, minimum: float,
                 maximum: float | None = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InvalidValueError(f'{name} must be a number') from None
    if number < minimum or (maximum is not None and number > maximum):
        bound = f'{minimum}..{maximum}' if maximum is not None else f'>= {minimum}'
        raise InvalidValueError(f'{name} must be {bound}')
    return number


def search(sequence, method: str = 'rcsb_api', *, top_n=10, evalue=0.001,
           identity_cutoff=0.0, use_cache: bool = True) -> dict:
    """POST /v1/structure/search/ 的服务实现。"""
    method = method or SearchMethod.RCSB_API.value
    if method not in {m.value for m in SearchMethod}:
        raise InvalidValueError(f'unsupported method: {method!r}')
    seq = clean_sequence(sequence)
    top_n = _positive_int(top_n, 'top_n', maximum=MAX_TOP_N)
    evalue_value = _float_value(evalue, 'evalue', minimum=0)
    identity = _float_value(identity_cutoff, 'identity_cutoff',
                            minimum=0, maximum=1)

    cache_key = make_key(
        'structure', 'search',
        hashlib.md5(seq.encode()).hexdigest(), method, top_n,
        evalue_value, identity)
    if use_cache:
        cached = cache.get(cache_key)
        if cached:
            return {**cached, 'from_cache': True}

    searcher = get_searcher(method)
    if searcher is None:
        if method == SearchMethod.RCSB_API.value:
            raise ConfigurationError(
                'RCSB service unavailable; use a local method '
                '(hmmer, mmseqs2, blast) instead')
        raise ConfigurationError(f'searcher unavailable for method {method}')

    try:
        if method == SearchMethod.RCSB_API.value:
            result = searcher.search(seq=seq, top_n=top_n,
                                     evalue_cutoff=evalue_value,
                                     identity_cutoff=identity)
        else:
            result = searcher.search(seq=seq, top_n=top_n,
                                     evalue=evalue_value)
        data = result.to_dict()
    except ServiceError:
        raise
    except RuntimeError as exc:
        raise UpstreamError(f'structure search failed: {exc}') from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception('structure search failed (method=%s)', method)
        raise UpstreamError(f'structure search failed: {exc}') from exc

    if use_cache:
        cache.set(cache_key, data, timeout=CACHE_TTL)
    return data