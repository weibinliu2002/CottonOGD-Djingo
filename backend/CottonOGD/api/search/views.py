"""search 域 v1 接口：基因检索、索引清单、统一索引代理。"""
from rest_framework.decorators import api_view

from CottonOGD.common.errors import (
    InvalidValueError,
    PAYLOAD_TOO_LARGE,
    ServiceError,
    ValidationError,
)
from CottonOGD.common.response import clamp_pagination, ok, paginated, v1_api
from CottonOGD.server.search import service

MAX_BODY_BYTES = 64 * 1024  # 请求体上限 64KB


def _source(request):
    return request.query_params if request.method == 'GET' else request.data


def _region_arg(source):
    """提取区间参数：region=chr:start-end，或 chrom/chr/chromosome + start + end。"""
    region = source.get('region')
    if region not in (None, ''):
        return {'region': region}
    chrom = (source.get('chrom') or source.get('chr')
             or source.get('chromosome'))
    if chrom not in (None, '') or source.get('start') is not None:
        return {'chrom': chrom, 'start': source.get('start'),
                'end': source.get('end')}
    return None


@api_view(['GET', 'POST'])
@v1_api
def genes(request):
    """GET|POST /v1/search/genes/ — 基因检索（关键词或基因组区间）。

    关键词模式：q（与 genome_id 至少一个）、limit（≤100）、offset、genome_id。
    区间模式：region=chr:start-end，或 chrom/chr/chromosome + start + end；
              可配合 genome_id 限定物种，返回 match_type='region' 的命中。
    """
    source = _source(request)
    limit, offset = clamp_pagination(source.get('limit', 20),
                                     source.get('offset', 0),
                                     max_limit=service.MAX_LIMIT)
    offset = min(offset, service.MAX_OFFSET)
    genome_id = str(source.get('genome_id') or '').strip() or None

    region = _region_arg(source)
    if region is not None:
        result = service.search_genes_by_region(
            genome_id=genome_id, limit=limit, offset=offset, **region)
        return paginated(result['results'], total=result['total'],
                         limit=limit, offset=offset,
                         extra={'query': None,
                                'genome_id': genome_id,
                                'region': result['region'],
                                'match_type': 'region',
                                'processing_time': result['processing_time']})

    q = str(source.get('q') or '').strip()
    if not q and not genome_id:
        raise ValidationError('q, genome_id or region is required')

    result = service.search_genes(q, limit=limit, offset=offset,
                                  genome_id=genome_id)
    return paginated(result['results'], total=result['total'], limit=limit,
                     offset=offset,
                     extra={'query': q,
                            'genome_id': genome_id,
                            'processing_time': result['processing_time']})


@api_view(['GET'])
@v1_api
def indexes(request):
    """GET /v1/search/indexes/ — 已登记索引清单与可用性。"""
    return ok({'indexes': service.list_indexes()})


@api_view(['POST'])
@v1_api
def index_search(request, index: str):
    """POST /v1/search/indexes/<index>/search/ — 统一检索代理（原始响应透传）。"""
    if len(request.body or b'') > MAX_BODY_BYTES:
        raise ServiceError(
            f'request body is too large (max {MAX_BODY_BYTES} bytes)',
            code=PAYLOAD_TOO_LARGE)
    data = request.data
    if not isinstance(data, dict):
        raise InvalidValueError('request body must be a JSON object')

    payload = service.parse_proxy_payload(data, index=index)
    return ok(service.execute_proxy_search(payload))