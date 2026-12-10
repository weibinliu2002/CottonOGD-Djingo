"""conversion 域 v1 接口：基因组对、坐标转换、基因 ID 转换（含三源证据）。"""
from rest_framework.decorators import api_view

from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.conversion import evidence, service


def _data(request):
    return request.data if request.method == 'POST' else request.query_params


def _genomes(data):
    source = (data.get('source_genome') or data.get('source') or '').strip()
    target = (data.get('target_genome') or data.get('target') or '').strip()
    return source, target


@api_view(['GET'])
@v1_api
def pairs(request):
    """GET /v1/conversion/pairs/ — 可用的单链转换对与工具。"""
    return ok(service.list_pairs())


@api_view(['GET', 'POST'])
@v1_api
def example(request):
    """GET|POST /v1/conversion/example/ — 源基因组真实示例基因与坐标。"""
    data = _data(request)
    source, target = _genomes(data)
    return ok(service.example_genes(
        source or data.get('genome') or data.get('genome_id'),
        target,
        min_match=data.get('min_match'),
        min_map_ratio=data.get('min_map_ratio'),
        limit=data.get('limit') or 2,
    ))


@api_view(['GET', 'POST'])
@v1_api
def coordinate(request):
    """GET|POST /v1/conversion/coordinate/ — 区间坐标转换（支持批量）。"""
    data = _data(request)
    source, target = _genomes(data)
    return ok(service.convert_coordinate(
        source, target,
        regions=data.get('regions'),
        single_region=data,
        tool=data.get('tool'),
        min_match=data.get('min_match'),
        min_map_ratio=data.get('min_map_ratio'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def gene_ids(request):
    """GET|POST /v1/conversion/gene-ids/ — 基因 ID 转换。"""
    data = _data(request)
    source, target = _genomes(data)
    return ok(service.convert_gene_ids(
        source, target,
        data.get('gene_ids') or data.get('gene_id'),
        tool=data.get('tool'),
        min_match=data.get('min_match'),
        min_map_ratio=data.get('min_map_ratio'),
        methods=data.get('methods') or data.get('method'),
    ))


@api_view(['GET', 'POST'])
@v1_api
def gene_ids_evidence(request):
    """GET|POST /v1/conversion/gene-ids/evidence/ — 三源证据合并 + 置信度。"""
    data = _data(request)
    source, target = _genomes(data)
    return ok(evidence.gene_id_evidence(
        source, target,
        data.get('gene_ids') or data.get('gene_id') or data.get('geneids'),
        methods=data.get('methods') or data.get('method'),
        tool=data.get('tool'),
        min_match=data.get('min_match'),
        min_map_ratio=data.get('min_map_ratio'),
    ))