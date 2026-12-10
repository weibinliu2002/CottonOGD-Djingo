"""meta 域 v1 接口：物种 / 家族元数据。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.meta import service


def _param(request, *names):
    """从 query string（GET）或 body（POST）取第一个存在的参数。"""
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value not in (None, ''):
            return value
    return ''


@api_view(['GET'])
@v1_api
def species(request):
    """GET /v1/meta/species/ — 全部物种信息。"""
    return ok({'species_info': service.list_species()})


@api_view(['GET'])
@v1_api
def database_stats(request):
    """GET /v1/meta/database-stats/ — 首页数据库统计（基因组/基因/家族数）。"""
    return ok(service.database_stats())


@api_view(['GET', 'POST'])
@v1_api
def families(request):
    """GET|POST /v1/meta/families/ — 家族信息与按 TF_name 计数。

    参数：selectedGenome（兼容 selected_genome）、Class（兼容 tf_class）。
    两个过滤条件同时给出才生效。
    """
    result = service.family_info(
        selected_genome=_param(request, 'selectedGenome', 'selected_genome',
                               'genome'),
        tf_class=_param(request, 'Class', 'class', 'tf_class'),
    )
    return ok(result)


@api_view(['GET'])
@v1_api
def orthofinder_statistics(request):
    """GET /v1/meta/orthofinder/statistics/ — OrthoFinder 统计汇总。

    参数：sections（逗号分隔，默认 overall,per_species,duplications）、
    kind（orthologs 分区类型，默认 totals）。
    """
    params = request.query_params
    return ok(service.orthofinder_statistics(
        sections=params.get('sections'),
        kind=params.get('kind', 'totals'),
    ))