"""gwas 域 v1 接口：性状 / 材料 / 表型 / 标记 / 关联。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.gwas import service


def _param(request, *names, default=None):
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value not in (None, ''):
            return value
    return default


@api_view(['GET', 'POST'])
@v1_api
def traits(request):
    """GET|POST /v1/gwas/traits/ — GWAS 性状列表。"""
    return ok(service.traits())


@api_view(['GET', 'POST'])
@v1_api
def accessions(request):
    """GET|POST /v1/gwas/accessions/ — 材料列表（可选 species 过滤）。"""
    return ok(service.accessions(_param(request, 'species')))


@api_view(['GET', 'POST'])
@v1_api
def phenotype(request):
    """GET|POST /v1/gwas/phenotype/ — 表型 BLUP 值。"""
    return ok(service.phenotype(
        trait_code=_param(request, 'trait_code'),
        accession=_param(request, 'accession'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def markers(request):
    """GET|POST /v1/gwas/markers/ — GWAS 标记位点。"""
    return ok(service.markers(
        set_id=_param(request, 'set_id'),
        chrom=_param(request, 'chrom'),
        start=_param(request, 'start'),
        end=_param(request, 'end'),
        limit=_param(request, 'limit'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def associations(request):
    """GET|POST /v1/gwas/associations/ — 关联结果（按 pvalue 排序）。"""
    return ok(service.associations(
        trait_code=_param(request, 'trait_code'),
        chrom=_param(request, 'chrom'),
        start=_param(request, 'start'),
        end=_param(request, 'end'),
        threshold=_param(request, 'threshold'),
        top_n=_param(request, 'top_n'),
    ))