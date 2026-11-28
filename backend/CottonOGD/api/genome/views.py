"""genome 域 v1 接口：区域检索与基因组分布。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.genome import service


def _param(request, *names, default=None):
    for name in names:
        value = request.data.get(name)
        if value not in (None, ''):
            return value
    return default


@api_view(['POST'])
@v1_api
def location(request):
    """POST /v1/genome/location/ — 按 chr:start-end 检索区域内的基因。

    body: genome, region（兼容 chromosome/seqid + start/end）
    """
    region = _param(request, 'region')
    if not region:
        seqid = _param(request, 'seqid', 'chromosome', 'chr')
        start, end = _param(request, 'start'), _param(request, 'end')
        if seqid and start is not None and end is not None:
            region = f'{seqid}:{start}-{end}'
    return ok(service.search_by_location(_param(request, 'genome', default=''),
                                         region))


@api_view(['POST'])
@v1_api
def distribution(request):
    """POST /v1/genome/distribution/ — 基因在染色体上的分布。

    body: genome（必需）, gene_ids（可空 = 全基因组）
    """
    return ok(service.gene_distribution(
        _param(request, 'genome', default=''),
        _param(request, 'gene_ids'),
    ))