"""annotations 域 v1 接口：

- GO/KEGG 注释与富集（四端点同构）
- 注释字典查询：lookup_one / lookup_many（统一 SQLite 字典查询）
- iTAK 分类：直接 MySQL 查询（不经过 SQLite）
- eggNOG-mapper / InterProScan 功能注释：蛋白级查询、来源过滤、分页、整体状态
"""
from rest_framework.decorators import api_view

from CottonOGD.common.errors import InvalidValueError, ValidationError
from CottonOGD.common.response import ok, paginated, v1_api
from CottonOGD.server.annotations import dictionary, functional, go, kegg
from CottonOGD.server.annotations.gene.matches import get_gene_interproscan_matches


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


# =============================================================================
# eggNOG-mapper / InterProScan 功能注释接口（蛋白 ID 定位，符合任务六）
# =============================================================================
@api_view(['GET', 'POST'])
@v1_api
def eggnog_annotation(request):
    """单个蛋白（query/蛋白质 ID）的 eggNOG 注释（一蛋白一行，全部 21 列 + 拆分列表）。

    GET ``?protein_id=xxx``（或 ``?query=xxx``）
    POST ``{"protein_id": "xxx"}``
    返回 {code:0, data:{protein_id, found, query, annotations:[...], empty_fields}}
    无注释 found=False（数据缺失属正常状态，不报错）。
    """
    if request.method == 'POST':
        raw = request.data.get('protein_id')
        if raw in (None, ''):
            raw = request.data.get('query')
        if raw in (None, ''):
            raise ValidationError('protein_id is required')
        if isinstance(raw, list):
            protein_ids = [str(x).strip() for x in raw if str(x).strip()]
            if not protein_ids:
                raise ValidationError('protein_id list is empty')
            # 多蛋白：逐个查询并合并为结果列表（每个元素含 protein_id 字段）
            merged = [functional.get_eggnog_annotation(pid)
                      for pid in protein_ids]
            return ok(merged)
        protein_id = str(raw).strip()
    else:
        protein_id = _param(request, 'protein_id', 'query', default='')
        if not protein_id:
            raise ValidationError('protein_id or query is required')
        protein_id = str(protein_id)
    return ok(functional.get_eggnog_annotation(protein_id))


@api_view(['GET', 'POST'])
@v1_api
def interproscan_protein(request):
    """单个蛋白的 InterProScan 基础信息（蛋白级 MD5/长度/xref/版本等）。"""
    if request.method == 'POST':
        protein_id = request.data.get('protein_id')
        if protein_id in (None, ''):
            raise ValidationError('protein_id is required')
        protein_id = str(protein_id)
    else:
        protein_id = _param(request, 'protein_id', default='')
        if not protein_id:
            raise ValidationError('protein_id is required')
        protein_id = str(protein_id)
    return ok(functional.get_interproscan_protein(protein_id))


@api_view(['GET', 'POST'])
@v1_api
def interproscan_matches(request):
    """单个蛋白的 InterProScan 全部匹配记录（逐行保留原始证据，可按 Analysis 过滤 + 分页）。

    GET ``?protein_id=xxx&analysis=Pfam&limit=200&offset=0``
    POST ``{"protein_id":"xxx","analysis":"Pfam","limit":200,"offset":0}``
    返回分页结构：{protein_id, found, analysis, total, items, pagination}
    无匹配 found=False（normal 数据缺失状态）。
    """
    if request.method == 'POST':
        protein_id = request.data.get('protein_id')
        if protein_id in (None, ''):
            raise ValidationError('protein_id is required')
        protein_id = str(protein_id)
        analysis = request.data.get('analysis', '') or ''
        limit = request.data.get('limit', 200)
        offset = request.data.get('offset', 0)
    else:
        protein_id = _param(request, 'protein_id', default='')
        if not protein_id:
            raise ValidationError('protein_id is required')
        protein_id = str(protein_id)
        analysis = _param(request, 'analysis', default='')
        limit = _param(request, 'limit', default='200')
        offset = _param(request, 'offset', default='0')

    return ok(functional.get_interproscan_matches(
        protein_id, analysis=analysis, limit=limit, offset=offset))


@api_view(['GET', 'POST'])
@v1_api
def functional_status(request):
    """功能注释整体状态（eggNOG/InterProScan 文件路径配置 + 落库统计）。"""
    return ok(functional.functional_status())


@api_view(['GET', 'POST'])
@v1_api
def functional_analyses(request):
    """InterProScan 分析来源清单（17 种来源 + 展示分类），供前端筛选下拉。"""
    return ok(functional.list_analyses())


@api_view(['GET', 'POST'])
@v1_api
def gene_interproscan_matches(request):
    """单个基因（gene_id）的 InterProScan 全部匹配（基因级只读查询，不改分析流程）。

    映射链路与统一注释导入一致：gene_id -> db_id -> internal_id（SequenceIDs.txt）->
    protein accession（intrtproscan_mapped.tsv）-> inspr6.tsv 原始匹配行（流式读取）。
    保留真实 Start/Stop、Analysis 具体库名、签名/InterPro accession 与描述、GO/Pathway；
    不去重，保留同一蛋白全部匹配。

    GET ``?gene_id=xxx``
    POST ``{"gene_id": "xxx"}``
    返回 {gene_id, found, db_id, protein_accessions, matches, total_matches, source,
    missing_reason?}；无匹配 found=False（正常状态，不报错）。
    """
    if request.method == 'POST':
        gene_id = request.data.get('gene_id')
        if gene_id in (None, ''):
            raise ValidationError('gene_id is required')
        gene_id = str(gene_id)
    else:
        gene_id = _param(request, 'gene_id', default='')
        if not gene_id:
            raise ValidationError('gene_id is required')
        gene_id = str(gene_id)
    return ok(get_gene_interproscan_matches(gene_id))
