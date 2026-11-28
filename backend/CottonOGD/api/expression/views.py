"""expression 域 v1 接口：组织/基因组元数据、热图、EFP。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.expression import efp, service


def _param(request, key, default=None):
    source = request.query_params if request.method == 'GET' else request.data
    value = source.get(key)
    return default if value in (None, '') else value


@api_view(['GET'])
@v1_api
def tissues(request):
    """GET /v1/expression/tissues/?genome_id=... — 组织类型列表。"""
    return ok({'tissues': service.list_tissues(_param(request, 'genome_id',
                                                      ''))})


@api_view(['GET'])
@v1_api
def genomes(request):
    """GET /v1/expression/genomes/ — 有表达数据的基因组列表。"""
    return ok({'genomes': service.list_genomes_with_tissue()})


@api_view(['POST'])
@v1_api
def heatmap(request):
    """POST /v1/expression/heatmap/ — 表达热图（数据 + 图片）。

    body: db_id（可逗号分隔/列表）| (gene_id, genome_id)；可选 tissue。
    """
    return ok(service.expression_heatmap(
        db_id=_param(request, 'db_id'),
        gene_id=_param(request, 'gene_id', ''),
        genome_id=_param(request, 'genome_id', ''),
        tissue=_param(request, 'tissue'),
    ))


@api_view(['POST'])
@v1_api
def heatmap_regenerate(request):
    """POST /v1/expression/heatmap/regenerate/ — 按前端配置重绘热图。"""
    return ok(service.regenerate_heatmap(
        genes=request.data.get('genes') or [],
        tissues=request.data.get('tissues') or [],
        config=request.data.get('config') or {},
    ))


@api_view(['POST'])
@v1_api
def efp_image(request):
    """POST /v1/expression/efp/ — EFP 电子荧光伪彩图。"""
    return ok(efp.render_efp(
        gene_id=_param(request, 'gene_id', ''),
        genome_id=_param(request, 'genome_id', ''),
        low_color=_param(request, 'low_color', efp.DEFAULT_COLORS[0]),
        mid_color=_param(request, 'mid_color', efp.DEFAULT_COLORS[1]),
        high_color=_param(request, 'high_color', efp.DEFAULT_COLORS[2]),
    ))