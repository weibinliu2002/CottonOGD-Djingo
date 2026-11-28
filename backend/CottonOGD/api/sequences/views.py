"""sequences 域 v1 接口：基因序列、区域序列。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.sequences import service


def _param(request, key, default=None):
    source = request.query_params if request.method == 'GET' else request.data
    value = source.get(key)
    return default if value in (None, '') else value


@api_view(['POST'])
@v1_api
def genes(request):
    """POST /v1/sequences/genes/ — 按 db_id 或 (gene_id, genome_id) 取序列。"""
    return ok(service.gene_sequences(
        db_id=_param(request, 'db_id'),
        gene_id=_param(request, 'gene_id', ''),
        genome_id=_param(request, 'genome_id', ''),
    ))


@api_view(['POST'])
@v1_api
def region(request):
    """POST /v1/sequences/region/ — 按基因组坐标提取序列。"""
    sequence = service.region_sequence(
        genome_id=_param(request, 'genome_id', ''),
        seqid=_param(request, 'seqid', ''),
        start=_param(request, 'start'),
        end=_param(request, 'end'),
        strand=_param(request, 'strand', '+'),
    )
    return ok({'sequence': sequence})