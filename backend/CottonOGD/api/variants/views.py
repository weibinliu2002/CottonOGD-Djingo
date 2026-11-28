"""variants 域 v1 接口：SyRI 结构变异 + 群体位点。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.variants import service


def _param(request, *names, default=None):
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value not in (None, ''):
            return value
    return default


@api_view(['GET', 'POST'])
@v1_api
def syri_pairs(request):
    """GET|POST /v1/variants/syri/pairs/ — 成对比较批次。"""
    return ok(service.syri_pairs())


def _syri_params(request):
    return {
        'pair_id': _param(request, 'pair_id'),
        'ref_genome_id': _param(request, 'ref_genome_id'),
        'query_genome_id': _param(request, 'query_genome_id'),
        'chrom': _param(request, 'chrom'),
        'start': _param(request, 'start'),
        'end': _param(request, 'end'),
        'son_type': _param(request, 'son_type'),
        'limit': _param(request, 'limit'),
    }


@api_view(['GET', 'POST'])
@v1_api
def syri_structural(request):
    """GET|POST /v1/variants/syri/structural/ — SyRI 结构重排事件。"""
    return ok(service.syri_structural(**_syri_params(request)))


@api_view(['GET', 'POST'])
@v1_api
def syri_sequence(request):
    """GET|POST /v1/variants/syri/sequence/ — SyRI 序列级注释。"""
    return ok(service.syri_sequence(**_syri_params(request)))


@api_view(['GET', 'POST'])
@v1_api
def sets(request):
    """GET|POST /v1/variants/sets/ — 群体数据集列表。"""
    return ok(service.variant_sets())


@api_view(['GET', 'POST'])
@v1_api
def region(request):
    """GET|POST /v1/variants/region/ — 按区间/类型查询位点。"""
    return ok(service.variant_region(
        set_id=_param(request, 'set_id'),
        chrom=_param(request, 'chrom'),
        start=_param(request, 'start'),
        end=_param(request, 'end'),
        svtype=_param(request, 'svtype'),
        limit=_param(request, 'limit'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def detail(request):
    """GET|POST /v1/variants/detail/ — 单一位点详情。"""
    return ok(service.variant_detail(_param(request, 'id')))


@api_view(['GET', 'POST'])
@v1_api
def density(request):
    """GET|POST /v1/variants/density/ — 区间等宽 bin 位点密度。"""
    return ok(service.variant_density(
        set_id=_param(request, 'set_id'),
        chrom=_param(request, 'chrom'),
        start=_param(request, 'start'),
        end=_param(request, 'end'),
        bins=_param(request, 'bins'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def genotype(request):
    """GET|POST /v1/variants/genotype/ — tabix 取回逐样本基因型。"""
    return ok(service.variant_genotype(
        set_id=_param(request, 'set_id'),
        chrom=_param(request, 'chrom'),
        start=_param(request, 'start'),
        end=_param(request, 'end'),
        pos=_param(request, 'pos'),
        samples=_param(request, 'samples'),
        fmt=_param(request, 'format'),
    ))