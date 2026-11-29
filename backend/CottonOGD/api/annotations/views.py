"""annotations 域 v1 接口：

- GO/KEGG 注释与富集（四端点同构）
- 注释字典查询：lookup_one / lookup_many（统一 SQLite 字典查询）
- iTAK 分类：直接 MySQL 查询（不经过 SQLite）
"""
from rest_framework.decorators import api_view

from CottonOGD.common.errors import InvalidValueError, ValidationError
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.annotations import dictionary, go, kegg


def _param(request, *names, default=''):
    """从 GET query 或 POST body 依次取第一个非空参数。"""
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value not in (None, ''):
            return value
    return default


def _gene_inputs(request):
    return (
        _param(request, 'gene_id', 'gene_ids'),
        _param(request, 'genome_id', 'genome'),
    )


@api_view(['GET', 'POST'])
@v1_api
def go_annotation(request):
    """GO 注释：单个/多个基因。"""
    gene_id, genome_id = _gene_inputs(request)
    return ok(go.annotation(gene_id, genome_id))


@api_view(['GET', 'POST'])
@v1_api
def go_enrichment(request):
    """GO 富集。"""
    gene_id, genome_id = _gene_inputs(request)
    return ok(go.enrichment(
        gene_id, genome_id,
        _param(request, 'p_value_threshold', default=None),
    ))


@api_view(['GET', 'POST'])
@v1_api
def kegg_annotation(request):
    """KEGG 注释：单个/多个基因。"""
    gene_id, genome_id = _gene_inputs(request)
    return ok(kegg.annotation(gene_id, genome_id))


@api_view(['GET', 'POST'])
@v1_api
def kegg_enrichment(request):
    """KEGG 富集。"""
    gene_id, genome_id = _gene_inputs(request)
    return ok(kegg.enrichment(
        gene_id, genome_id,
        _param(request, 'p_value_threshold', default=None),
    ))


@api_view(['GET', 'POST'])
@v1_api
def dictionary_lookup_one(request):
    """按 source + accession 查询单条注释字典。"""
    source = _param(request, 'source', default='')
    accession = _param(request, 'accession', default='')
    return ok(dictionary.lookup_one(source, accession))


@api_view(['GET', 'POST'])
@v1_api
def dictionary_lookup_many(request):
    """按 source + 多个 accession 批量查询注释字典。"""
    source = _param(request, 'source', default='')
    if request.method == 'POST':
        accessions = request.data.get('accessions')
        if accessions in (None, '') and 'accessions' not in request.data:
            raise ValidationError('accessions is required (POST)')
    else:
        accessions = _param(request, 'accessions', default='')
    return ok(dictionary.lookup_many(source, accessions))


@api_view(['GET', 'POST'])
@v1_api
def gene_annotation_api(request):
    """按 db_id 或 gene_id 查询基因的全部注释。

    GET  ``?db_id=123`` 或 ``gene_id=xxx``（逗号分隔）
    POST ``{"db_id": 123, "source": "..."}``
    返回 ``{annotations: [...]}``
    """
    if request.method == 'POST':
        db_id = request.data.get('db_id') or request.data.get('gene_id')
        source = request.data.get('source', '')
        db_ids = db_id if isinstance(db_id, list) else [db_id]
        if (db_id is None and 'db_id' not in request.data
                and 'gene_id' not in request.data):
            raise ValidationError('db_id or gene_id is required')
    else:
        db_id = _param(request, 'db_id', 'gene_id', 'db_ids', default='')
        source = _param(request, 'source', default='')
        if not db_id:
            raise ValidationError('db_id or gene_id is required')
        db_ids = _split(db_id)

    annotations = []
    for item in db_ids:
        try:
            annotations.append(dictionary.gene_annotations(int(item), source))
        except ValueError as exc:
            raise InvalidValueError(str(exc))
    return ok({'annotations': annotations})


@api_view(['GET', 'POST'])
@v1_api
def orthogroup_annotation_api(request):
    """按 orthogroup id 查询注释。"""
    if request.method == 'POST':
        og_id = request.data.get('og_id')
        source = request.data.get('source', '')
        if og_id is None or not str(og_id).strip():
            raise ValidationError('og_id is required')
    else:
        og_id = _param(request, 'og_id', default='')
        source = _param(request, 'source', default='')
        if not og_id:
            raise ValidationError('og_id is required')
    return ok(dictionary.orthogroup_annotations(str(og_id).strip(), source))


@api_view(['GET', 'POST'])
@v1_api
def itak_classification_api(request):
    """iTAK 转录因子分类（直接 MySQL 查询）。"""
    if request.method == 'POST':
        gene_id = request.data.get('gene_id') or request.data.get('db_id')
        genome = request.data.get('genome')
        family = request.data.get('family', '')
        category = request.data.get('category', '')
        limit = request.data.get('limit', 50)
        return ok(dictionary.itak_classification(
            db_id=gene_id if isinstance(gene_id, int) else 0,
            gene_id=str(gene_id or ''),
            genome=str(genome or ''),
            family=str(family or ''),
            category=str(category or ''),
            limit=limit,
        ))
    gene_id = _param(request, 'gene_id', 'db_id', default='')
    genome = _param(request, 'genome', default='')
    family = _param(request, 'family', default='')
    category = _param(request, 'category', default='')
    limit = _param(request, 'limit', default='50')
    return ok(dictionary.itak_classification(
        db_id=_int_or_zero(gene_id),
        gene_id=str(gene_id or ''),
        genome=str(genome or ''),
        family=str(family or ''),
        category=str(category or ''),
        limit=limit,
    ))


def _split(value):
    from CottonOGD.common.ids import split_ids
    return split_ids(value)


def _int_or_zero(value):
    try:
        return int(str(value or ''))
    except (TypeError, ValueError):
        return 0
