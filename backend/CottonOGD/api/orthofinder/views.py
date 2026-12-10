"""orthofinder 域 v1 接口：OG / 直系同源 / HOG / 物种树 / 统计 / 文件。"""
from django.http import HttpResponse
from rest_framework.decorators import api_view

from CottonOGD.common.files import stream_file
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.orthofinder import service


def _data(request):
    return request.data if request.method == 'POST' else request.query_params


def _truthy(value, *, default=True):
    if value in (None, ''):
        return default
    return str(value).strip().lower() not in ('0', 'false', 'no')


def _list(data, name):
    """物种名列表：兼容重复 query 参数与 JSON 数组。"""
    getlist = getattr(data, 'getlist', None)
    if callable(getlist):
        values = getlist(name)
        if values:
            return values
    return data.get(name)


@api_view(['GET'])
@v1_api
def meta(request):
    """GET /v1/orthofinder/meta/ — 已导入索引的物种列表。"""
    return ok(service.species_list())


@api_view(['POST'])
@v1_api
def genes_orthogroups(request):
    """POST /v1/orthofinder/genes/orthogroups/ — 基因 -> 所属 OG 及跨物种成员。"""
    return ok(service.gene_orthogroups(_data(request).get('geneid')))


@api_view(['POST'])
@v1_api
def genes_orthologs(request):
    """POST /v1/orthofinder/genes/orthologs/ — 基因 -> 真实直系同源。"""
    data = _data(request)
    return ok(service.gene_orthologs(
        data.get('geneid'),
        species=data.get('species', ''),
        partner_species=data.get('partner_species', ''),
        og_code=data.get('og_code', ''),
    ))


@api_view(['POST'])
@v1_api
def genes_hogs(request):
    """POST /v1/orthofinder/genes/hogs/ — 基因 -> 最深 HOG。"""
    data = _data(request)
    return ok(service.gene_hog(data.get('geneid'), species=data.get('species', '')))


@api_view(['POST'])
@v1_api
def orthogroups_search(request):
    """POST /v1/orthofinder/orthogroups/search/ — 按物种/元数据筛选 OG。"""
    data = _data(request)
    return ok(service.orthogroups_by_species(
        species=_list(data, 'species'),
        mode=data.get('mode', 'all'),
        og_code=data.get('og_code', ''),
        og_code_like=data.get('og_code_like', ''),
        min_genes=data.get('min_genes'),
        max_genes=data.get('max_genes'),
        min_species=data.get('min_species'),
        max_species=data.get('max_species'),
        min_selected_species=data.get('min_selected_species'),
        max_selected_species=data.get('max_selected_species'),
        sort=data.get('sort'),
        limit=data.get('limit', 50),
        offset=data.get('offset', 0),
    ))


@api_view(['POST'])
@v1_api
def orthogroups_detail(request):
    """POST /v1/orthofinder/orthogroups/detail/ — OG 跨物种成员。"""
    data = _data(request)
    return ok(service.orthogroup_detail(
        data.get('og_code'),
        species=_list(data, 'species'),
        include_genes=_truthy(data.get('include_genes')),
    ))


@api_view(['POST'])
@v1_api
def orthogroups_members(request):
    """POST /v1/orthofinder/orthogroups/members/ — OG 成员平铺分页。"""
    data = _data(request)
    return ok(service.og_members(
        data.get('og_code'),
        species=_list(data, 'species'),
        limit=data.get('limit', 50),
        offset=data.get('offset', 0),
    ))


@api_view(['POST'])
@v1_api
def hogs_detail(request):
    """POST /v1/orthofinder/hogs/detail/ — HOG 成员基因。"""
    return ok(service.hog_detail(_data(request).get('hog_id')))


@api_view(['POST'])
@v1_api
def genome_pairs(request):
    """POST /v1/orthofinder/genome-pairs/ — 两个基因组的共享 OG 成员。"""
    data = _data(request)
    return ok(service.genome_pair(
        data.get('genome_a'), data.get('genome_b'),
        limit=data.get('limit', 50),
        offset=data.get('offset', 0),
        og_code=data.get('og_code', ''),
    ))


@api_view(['GET'])
@v1_api
def species_tree(request):
    """GET /v1/orthofinder/species/tree/ — 物种树（fmt=newick 返回纯文本）。"""
    fmt = (request.query_params.get('fmt') or 'json').lower()
    if fmt == 'newick':
        return HttpResponse(service.species_tree_newick(),
                            content_type='text/plain; charset=utf-8')
    return ok(service.species_tree(
        include_nodes=_truthy(request.query_params.get('include_nodes'))))


@api_view(['GET'])
@v1_api
def statistics(request):
    """GET /v1/orthofinder/statistics/ — Comparative_Genomics_Statistics。"""
    params = request.query_params
    return ok(service.statistics(
        stype=params.get('type', 'overall'),
        kind=params.get('kind', 'totals'),
        species_a=params.get('species_a'),
        species_b=params.get('species_b'),
        scope=params.get('scope', 'orthogroup'),
        og_code=params.get('og_code'),
    ))


@api_view(['GET'])
@v1_api
def og_sequences(request, og_code):
    """GET /v1/orthofinder/og/<og>/sequences/ — OG 序列 FASTA。"""
    info = service.og_file(og_code, 'sequences')
    return stream_file(info['path'], content_type='text/plain; charset=utf-8',
                       filename=info['filename'],
                       range_header=request.headers.get('Range'))


@api_view(['GET'])
@v1_api
def og_msa(request, og_code):
    """GET /v1/orthofinder/og/<og>/msa/ — OG 多序列比对 FASTA。"""
    info = service.og_file(og_code, 'msa')
    return stream_file(info['path'], content_type='text/plain; charset=utf-8',
                       filename=info['filename'],
                       range_header=request.headers.get('Range'))


@api_view(['GET'])
@v1_api
def og_tree(request, og_code):
    """GET /v1/orthofinder/og/<og>/tree/ — 解析基因树（newick）。"""
    info = service.gene_tree(og_code)
    if info.get('path'):
        return stream_file(info['path'],
                           content_type='text/plain; charset=utf-8',
                           filename=info['filename'],
                           range_header=request.headers.get('Range'))
    return HttpResponse(info['text'], content_type='text/plain; charset=utf-8')


@api_view(['GET'])
@v1_api
def og_tandem(request, og_code):
    """GET /v1/orthofinder/og/<og>/tandem/ — 串联重复 / 基因复制事件。"""
    params = request.query_params
    return ok(service.tandem(
        og_code,
        limit=params.get('limit', 2000),
        offset=params.get('offset', 0),
        include_events=_truthy(params.get('include_events')),
    ))