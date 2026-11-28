"""Meilisearch 检索服务（纯数据层，无 HTTP 依赖）。

收敛 views/Meilisearch.py：基因检索、统一索引代理、索引清单。
"""
from __future__ import annotations

import logging
import re

from CottonOGD.common.errors import (
    InvalidValueError,
    NotFoundError,
    PreconditionError,
    ServiceError,
    ValidationError,
    NOT_CONFIGURED,
)
from CottonOGD.common.meili import (
    allowed_indexes,
    get_client,
    index_meta,
    index_name_genemaster,
)
from CottonOGD.config.meilisearch_config import MeilisearchConfig

logger = logging.getLogger(__name__)

MAX_LIMIT = MeilisearchConfig.MAX_LIMIT
MAX_OFFSET = MeilisearchConfig.MAX_OFFSET
RETRIEVE_FIELDS = MeilisearchConfig.RETRIEVE_FIELDS
MAX_TOTAL_HITS = 1000       # offset + limit 上限，防深分页
MAX_QUERY_LENGTH = 500      # q 最大字符数

_VERSION_SUFFIX_RE = re.compile(r'\.t?\d+$')
_REGION_RE = re.compile(r'^\s*([^:\s]+)\s*:\s*([0-9,]+)\s*-\s*([0-9,]+)\s*$')


# =============================================================================
# 基因检索（/v1/search/genes/）
# =============================================================================
def normalize_gene_query(query: str) -> str:
    """去掉 ID 末尾的版本号（.1 / .t1 等）；genemaster 索引只存无版本号 ID。"""
    return _VERSION_SUFFIX_RE.sub('', (query or '').strip())


def _quote_filter_value(value) -> str:
    """转义过滤值中的特殊字符，防止 filter 注入。"""
    value = str(value).replace('\\', '\\\\').replace('"', '\\"')
    return f'"{value}"'


def format_hits(hits) -> list[dict]:
    """统一格式化搜索命中。"""
    return [{
        'id': hit.get('id', ''),
        'geneid': hit.get('geneid', ''),
        'alias': hit.get('alias', ''),
        'genome_id': hit.get('genome_id', ''),
        'highlighted': hit.get('_formatted', {}),
        'match_type': hit.get('match_type', 'gene'),
    } for hit in hits]


def transcript_fallback(query: str, genome_id: str | None = None,
                        limit: int = 10) -> list[dict]:
    """转录本 ID 兜底：经 TranscriptMaster 映射回所属基因。

    返回合成 hits（id 即该转录本所属基因的 GeneMaster 主键）。
    """
    from CottonOGD.models import TranscriptMaster

    candidates = {query, normalize_gene_query(query)} - {''}
    if not candidates:
        return []
    qs = TranscriptMaster.objects.filter(transcriptid__in=candidates)
    if genome_id:
        qs = qs.filter(genome__name=genome_id)
    rows = list(qs.values('transcriptid', 'id_id', 'genome__name')[:limit])
    return [{
        'id': row['id_id'],
        'geneid': normalize_gene_query(row['transcriptid']),
        'alias': row['transcriptid'],
        'genome_id': row['genome__name'],
        '_formatted': {},
        'match_type': 'transcript',
    } for row in rows]


def _search_index(client, query, search_params):
    result = client.index(index_name_genemaster()).search(query, search_params)
    total = result.get('estimatedTotalHits', result.get('nbHits', 0))
    return result.get('hits', []), total, result.get('processingTimeMs', 0)


def search_genes(query: str, *, limit: int = 20, offset: int = 0,
                 genome_id: str | None = None) -> dict:
    """基因检索。

    解析顺序：
      1. 原始 query 查 genemaster 索引；
      2. 0 命中且 query 带版本号 → 去版本号重试；
      3. 仍 0 命中 → TranscriptMaster 按转录本 ID 兜底。

    Raises:
        PreconditionError: query 与 genome_id 均为空。
        ServiceError(UPSTREAM): Meilisearch 调用失败。
    """
    query = (query or '').strip()
    genome_id = (genome_id or '').strip() or None
    if not query and not genome_id:
        raise PreconditionError('search query or genome_id is required')

    search_params = {
        'limit': limit,
        'offset': offset,
        'attributesToRetrieve': RETRIEVE_FIELDS,
        'attributesToHighlight': ['geneid', 'alias'],
    }
    if genome_id:
        search_params['filter'] = f'genome_id = {_quote_filter_value(genome_id)}'

    try:
        client = get_client()
        hits, total, processing_time = _search_index(client, query, search_params)

        if not hits and query:
            normalized = normalize_gene_query(query)
            if normalized != query:
                hits, total, processing_time = _search_index(
                    client, normalized, search_params)

        if not hits and query:
            t_hits = transcript_fallback(query, genome_id=genome_id,
                                         limit=min(limit, 10))
            if t_hits:
                return {'results': format_hits(t_hits), 'total': len(t_hits),
                        'processing_time': processing_time}
    except ServiceError:
        raise
    except Exception as exc:  # noqa: BLE001 上游异常统一转 502
        logger.error('Meilisearch search failed: %s', exc, exc_info=True)
        raise ServiceError(f'search service unavailable: {exc}') from exc

    return {'results': format_hits(hits), 'total': total,
            'processing_time': processing_time}


def search_genes_multi(gene_ids: list[str], *, genome_id: str | None = None,
                       limit: int = 100) -> list[dict]:
    """逐个 ID 检索并合并（供 ID 解析使用，保留重复来源由调用方去重）。"""
    merged = []
    for gid in gene_ids:
        merged.extend(search_genes(gid, limit=limit, offset=0,
                                   genome_id=genome_id)['results'])
    return merged


# =============================================================================
# 区间检索（/v1/search/genes/ 的 region 模式）
# =============================================================================
def parse_region(region=None, chrom=None, start=None, end=None):
    """解析 ``chr:start-end`` 或 ``chrom/start/end``，统一为 1-based inclusive。

    Raises:
        ValidationError: 缺少 chrom / start / end。
        InvalidValueError: 坐标非法。
    """
    if region not in (None, ''):
        if not isinstance(region, str):
            raise ValidationError('region must be a string like chr:start-end')
        match = _REGION_RE.match(region)
        if not match:
            raise InvalidValueError('region must look like chr:start-end')
        chrom, start, end = match.groups()

    chrom = str(chrom or '').strip()
    if not chrom:
        raise ValidationError('chrom is required for region search')
    if start in (None, '') or end in (None, ''):
        raise ValidationError('start and end are required for region search')
    try:
        start = int(str(start).replace(',', ''))
        end = int(str(end).replace(',', ''))
    except (TypeError, ValueError):
        raise InvalidValueError('start and end must be integers')
    if start < 1 or end < start:
        raise InvalidValueError('region is invalid: need 1 <= start <= end')
    return chrom, start, end


def search_genes_by_region(*, region=None, chrom=None, start=None, end=None,
                           genome_id=None, limit: int = 20,
                           offset: int = 0) -> dict:
    """按基因组区间检索基因（gene_info 重叠查询，与 ID 检索共用响应结构）。

    返回的每条命中带 ``match_type='region'`` 及 chr/start/end/strand，
    便于前端直接定位；``genome_id`` 为空时跨全部基因组检索。
    """
    from CottonOGD.models import GeneMaster, gene_info

    chrom, start, end = parse_region(region, chrom, start, end)
    genome_id = (genome_id or '').strip() or None

    qs = gene_info.objects.filter(
        type='gene', seqid=chrom, start__lte=end, end__gte=start)
    if genome_id:
        qs = qs.filter(genome__name=genome_id)
    total = qs.count()
    rows = list(qs.order_by('genome__name', 'start', 'id').values(
        'id_id', 'seqid', 'start', 'end', 'strand', 'genome__name'
    )[offset:offset + limit])

    meta = {}
    if rows:
        meta = {row['id']: row for row in GeneMaster.objects.filter(
            id__in={r['id_id'] for r in rows}
        ).values('id', 'geneid', 'alias')}

    results = []
    for row in rows:
        gene = meta.get(row['id_id']) or {}
        results.append({
            'id': gene.get('id', row['id_id']),
            'geneid': gene.get('geneid', ''),
            'alias': gene.get('alias', ''),
            'genome_id': row['genome__name'],
            'highlighted': {},
            'match_type': 'region',
            'chr': row['seqid'],
            'start': row['start'],
            'end': row['end'],
            'strand': row['strand'],
        })

    return {
        'results': results,
        'total': total,
        'processing_time': 0,
        'region': {'chr': chrom, 'start': start, 'end': end},
    }


# =============================================================================
# 统一索引代理（/v1/search/indexes/<index>/search/）
# =============================================================================
def parse_proxy_payload(data: dict, *, index: str | None = None) -> dict:
    """校验统一代理请求体（index 可由路径参数覆盖）。

    Raises:
        InvalidValueError: 任一字段非法。
    """
    payload: dict = {}

    default_index = index_name_genemaster()
    index = str(index or data.get('index') or default_index).strip()
    if index not in allowed_indexes():
        raise InvalidValueError(f'index not allowed: {index}')
    payload['index'] = index

    q = data.get('q')
    if q is None:
        q = ''
    if not isinstance(q, str):
        raise InvalidValueError('q must be a string')
    if len(q) > MAX_QUERY_LENGTH:
        raise InvalidValueError(
            f'q is too long (max {MAX_QUERY_LENGTH} characters)')
    payload['q'] = q

    try:
        offset = int(data.get('offset', 0))
        limit = int(data.get('limit', 20))
    except (TypeError, ValueError):
        raise InvalidValueError('offset and limit must be integers') from None
    if offset < 0 or limit < 1:
        raise InvalidValueError('offset must be >= 0 and limit must be >= 1')
    if offset + limit > MAX_TOTAL_HITS:
        raise InvalidValueError(
            f'offset + limit must not exceed {MAX_TOTAL_HITS}')
    payload['offset'] = offset
    payload['limit'] = limit

    flt = data.get('filter')
    if flt is not None:
        if not isinstance(flt, str):
            raise InvalidValueError('filter must be a string')
        if flt.strip():
            payload['filter'] = flt

    for key in ('facets', 'attributesToRetrieve', 'attributesToHighlight'):
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, (list, tuple)) or not all(
                isinstance(item, str) for item in value):
            raise InvalidValueError(f'{key} must be an array of strings')
        payload[key] = list(value)

    return payload


def execute_proxy_search(payload: dict) -> dict:
    """按已校验 payload 调用 Meilisearch，返回其原始响应。

    Raises:
        NotFoundError: 索引已登记但尚未建立。
        ServiceError(50301): Meilisearch 不可达。
    """
    search_params = {'offset': payload['offset'], 'limit': payload['limit']}
    for key in ('filter', 'facets', 'attributesToRetrieve',
                'attributesToHighlight'):
        if key in payload:
            search_params[key] = payload[key]

    try:
        # 代理需覆盖全部索引，search-only key 被限制到单个索引，故用 master key；
        # 密钥仅存在于服务器端，绝不返回前端。
        client = get_client(use_master=True)
        result = client.index(payload['index']).search(payload['q'],
                                                       search_params)
    except Exception as exc:  # noqa: BLE001
        if 'index_not_found' in str(exc):
            raise NotFoundError(f"index not found: {payload['index']}") from exc
        logger.error('Meilisearch proxy search failed index=%s: %s',
                     payload['index'], exc, exc_info=True)
        raise ServiceError(f'search service unavailable: {exc}',
                           code=NOT_CONFIGURED) from exc

    if not isinstance(result, dict) and hasattr(result, 'model_dump'):
        result = result.model_dump()
    return result


# =============================================================================
# 索引清单（/v1/search/indexes/）
# =============================================================================
def _list_index_uids(client) -> set[str]:
    """列出 Meilisearch 现有索引 uid（兼容 dict / pydantic）。"""
    res = client.get_indexes()
    if hasattr(res, 'results'):
        items = list(res.results or [])
    elif isinstance(res, dict):
        items = res.get('results', [])
    else:
        items = []
    uids = []
    for item in items:
        if isinstance(item, dict):
            uids.append(item.get('uid') or item.get('name'))
        else:
            uids.append(getattr(item, 'uid', None))
    return {u for u in uids if u}


def _doc_count(client, uid):
    stats = client.index(uid).get_stats()
    if isinstance(stats, dict):
        return stats.get('numberOfDocuments',
                         stats.get('number_of_documents'))
    return getattr(stats, 'number_of_documents', None)


def list_indexes() -> list[dict]:
    """后端登记且前端可用的索引列表。

    Raises:
        ServiceError(50301): Meilisearch 不可达。
    """
    try:
        client = get_client(use_master=True)
        existing = _list_index_uids(client)
    except Exception as exc:  # noqa: BLE001 统一转 503
        logger.error('获取 Meilisearch 索引列表失败: %s', exc, exc_info=True)
        raise ServiceError(f'search service unavailable: {exc}',
                           code=NOT_CONFIGURED) from exc

    indexes = []
    for uid, meta in index_meta().items():
        available = uid in existing
        documents = None
        if available:
            try:
                documents = _doc_count(client, uid)
            except Exception as exc:  # noqa: BLE001 计数失败不影响列表
                logger.warning('获取索引 %s 文档数失败: %s', uid, exc)
        indexes.append({
            'uid': uid,
            'label': meta['label'],
            'description': meta['description'],
            'available': available,
            'documents': documents,
            'searchableAttributes': meta['searchable_attributes'],
            'filterableAttributes': meta['filterable_attributes'],
            'defaultAttributesToRetrieve': meta['default_attributes_to_retrieve'],
            'defaultAttributesToHighlight': meta['default_attributes_to_highlight'],
        })
    return indexes