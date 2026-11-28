"""ppi 域 v1 接口：STRING 互作网络。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.ppi import service


@api_view(['POST'])
@v1_api
def string(request):
    """POST /v1/ppi/string/ — 基因列表 -> STRING 互作网络（Cytoscape elements）。"""
    data = request.data
    return ok(service.string_network(
        gene_ids=data.get('gene_ids'),
        genome_id=data.get('genome_id'),
        score_threshold=data.get('score_threshold', 400),
    ))