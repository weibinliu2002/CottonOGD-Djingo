"""synteny 域 v1 接口：genome / micro / block / pairs。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.synteny import service


def _param(request, *names, default=''):
    """从 GET query 或 POST body 依次取第一个非空参数。"""
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value not in (None, ''):
            return value
    return default


def _truthy(value):
    return str(value).strip().lower() in ('1', 'true', 'yes')


def _pair(request):
    return (
        _param(request, 'source', 'reference_genome'),
        _param(request, 'target', 'query_genome'),
    )


@api_view(['GET', 'POST'])
@v1_api
def genome(request):
    source, target = _pair(request)
    return ok(service.genome_synteny(
        source, target,
        chromosome=_param(request, 'chromosome'),
        include_blocks=_truthy(_param(request, 'include_blocks', default='')),
    ))


@api_view(['GET', 'POST'])
@v1_api
def micro(request):
    source, target = _pair(request)
    return ok(service.microsynteny(
        _param(request, 'gene_ids'),
        source=source, target=target,
        block_hint=_param(request, 'block_hint'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def block(request):
    source, target = _pair(request)
    return ok(service.synteny_block(
        _param(request, 'source_genes'),
        _param(request, 'target_genes'),
        source=source, target=target,
    ))


@api_view(['GET'])
@v1_api
def pairs(request):
    return ok(service.list_available_pairs())
