"""structure 域 v1 接口：蛋白结构相似性搜索与方法列表。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.structure import service


def _param(request, key, default=None):
    source = request.query_params if request.method == 'GET' else request.data
    value = source.get(key)
    return default if value in (None, '') else value


@api_view(['POST'])
@v1_api
def search(request):
    """POST /v1/structure/search/ — 按蛋白序列搜索相似 PDB 结构。

    body: sequence, method=rcsb_api|hmmer|mmseqs2|blast, top_n, evalue,
          identity_cutoff, use_cache
    """
    data = request.data
    use_cache = _param(request, 'use_cache', default=True)
    if isinstance(use_cache, str):
        use_cache = use_cache.strip().lower() not in ('0', 'false', 'no', '')
    return ok(service.search(
        _param(request, 'sequence'),
        _param(request, 'method', default='rcsb_api'),
        top_n=_param(request, 'top_n', default=10),
        evalue=_param(request, 'evalue', default=0.001),
        identity_cutoff=data.get('identity_cutoff', 0.0) or 0.0,
        use_cache=bool(use_cache),
    ))


@api_view(['GET'])
@v1_api
def methods(request):
    """GET /v1/structure/methods/ — 可选搜索方法。"""
    return ok(service.list_methods())