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


def _param(request, *names, default=''):
    """从 GET query 或 POST body 依次取第一个非空参数。"""
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value in (None, ''):
            continue
        # DRF JSON parser 会把列表原样解析；标量化会导致 split_ids 失效
        if isinstance(value, (list, tuple)):
            return ','.join(str(v).strip() for v in value if str(v).strip())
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
    """GO 富集（本地 GMT + gseapy）。

    参数：``gene_id``（必填）、``genome``（必填）、``p_value_threshold``、
    ``category``/``go_type``（BP/MF/CC，可逗号组合，默认三类一起）、
    ``background``（自定义背景基因）、``method``（ora/gsea）、
    ``rank_scores``（GSEA 排序分值，``gene:score,...`` 或 JSON dict）。
    """
    gene_id, genome_id = _gene_inputs(request)
    return ok(go.enrichment(
        gene_id, genome_id,
        _param(request, 'p_value_threshold', default=None),
        namespaces=_param(request, 'category', 'go_type', 'namespace',
                          default=None),
        background=_param(request, 'background', default=None),
        method=_param(request, 'method', default='ora'),
        rank_scores=_param(request, 'rank_scores', 'scores', default=None),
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
    """KEGG 通路富集（本地 GMT + gseapy）。

    参数：``gene_id``（必填）、``genome``（必填）、``p_value_threshold``、
    ``background``（自定义背景基因）、``method``（ora/gsea）、
    ``rank_scores``（GSEA 排序分值）。通路基因集 = 基因->通路直接关系 ∪
    基因->KO->通路派生关系。
    """
    gene_id, genome_id = _gene_inputs(request)
    return ok(kegg.enrichment(
        gene_id, genome_id,
        _param(request, 'p_value_threshold', default=None),
        background=_param(request, 'background', default=None),
        method=_param(request, 'method', default='ora'),
        rank_scores=_param(request, 'rank_scores', 'scores', default=None),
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
# =============================================================================
# eggNOG-mapper / InterProScan 功能注释接口
# （关系/证据来自 gene_annotation_v2，描述来自 SQLite 字典；支持基因/蛋白 ID）
# =============================================================================
def _key_input(request, *names):
    """取第一个非空定位键（gene_id/protein_id/query/db_id）。"""
    source = request.query_params if request.method == 'GET' else request.data
    for name in names:
        value = source.get(name)
        if value not in (None, ''):
            return value
    return ''


@api_view(['GET', 'POST'])
@v1_api
def eggnog_annotation(request):
    """基因/蛋白的 eggNOG 注释（id 与证据来自 v2，OG 描述来自 eggnog 字典）。

    GET ``?protein_id=xxx`` / ``?gene_id=xxx`` / ``?db_id=123``（query 亦兼容）
    POST ``{"protein_id": "xxx"}`` 或 ``{"protein_id": ["a","b"]}``（批量）
    返回 {code:0, data:{protein_id, gene_id, db_id, found, annotations:[...]}}
    无注释 found=False（数据缺失属正常状态，不报错）。
    """
    raw = _key_input(request, 'protein_id', 'query', 'gene_id', 'db_id')
    if raw in (None, ''):
        raise ValidationError('protein_id or gene_id is required')
    if isinstance(raw, list):
        keys = [str(x).strip() for x in raw if str(x).strip()]
        if not keys:
            raise ValidationError('protein_id list is empty')
        return ok([functional.get_eggnog_annotation(k) for k in keys])
    return ok(functional.get_eggnog_annotation(str(raw).strip()))


@api_view(['GET', 'POST'])
@v1_api
def interproscan_protein(request):
    """基因/蛋白的 InterProScan 存在性（三级存储不保留 MD5/序列长度/坐标）。"""
    key = _key_input(request, 'protein_id', 'gene_id', 'db_id')
    if key in (None, ''):
        raise ValidationError('protein_id or gene_id is required')
    return ok(functional.get_interproscan_protein(str(key).strip()))


@api_view(['GET', 'POST'])
@v1_api
def interproscan_matches(request):
    """基因/蛋白的 InterProScan 匹配（三级体系，扁平化分页）。

    GET ``?protein_id=xxx&analysis=Pfam&level=L2&limit=200&offset=0``
    POST ``{"protein_id":"xxx","analysis":"Pfam","level":"L2"}``
    - ``level``：L1（IPR 基因级）/ L2（域/家族/位点）/ L3（结构分类/辅助预测）/ 默认 ALL
    - 响应不含坐标/Score/E-value/GO/Pathway
    """
    key = _key_input(request, 'protein_id', 'gene_id', 'db_id')
    if key in (None, ''):
        raise ValidationError('protein_id or gene_id is required')
    source = request.query_params if request.method == 'GET' else request.data
    analysis = source.get('analysis', '') or ''
    level = source.get('level', '') or ''
    limit = source.get('limit', 200)
    offset = source.get('offset', 0)
    return ok(functional.get_interproscan_matches(
        str(key).strip(), analysis=analysis, level=level,
        limit=limit, offset=offset))


@api_view(['GET', 'POST'])
@v1_api
def interproscan_annotation(request):
    """基因/蛋白的 InterProScan 三级注释（结构化）。

    GET ``?protein_id=xxx``（gene_id/db_id 亦可）
    返回 {found, level1:[{gene_id, ipr_accession, interpro_description}],
          level2/level3:[{gene_id, analysis, signature_accession, signature_description, ipr_accession?}],
          ipr_evidence:{ipr: {level2:[{analysis, signature_accession}], level3:[...]}}}
    """
    key = _key_input(request, 'protein_id', 'gene_id', 'db_id')
    if key in (None, ''):
        raise ValidationError('protein_id or gene_id is required')
    return ok(functional.get_interproscan_annotation(str(key).strip()))


@api_view(['GET', 'POST'])
@v1_api
def functional_status(request):
    """功能注释整体状态（v2 关联统计 + 字典可用性 + 路径配置）。"""
    return ok(functional.functional_status())


@api_view(['GET', 'POST'])
@v1_api
def functional_analyses(request):
    """InterProScan 分析来源清单（18 种来源 + L1/L2/L3 级别），供前端筛选下拉。"""
    return ok(functional.list_analyses())


@api_view(['GET', 'POST'])
@v1_api
def gene_interproscan_matches(request, gene_id=None):
    """单个基因的 InterProScan 全部匹配（v2 + 字典，供基因详情页坐标回填）。

    GET ``?gene_id=xxx`` 或路径 ``/gene/<gene_id>/``  POST ``{"gene_id": "xxx"}``
    返回 {gene_id, found, db_id, protein_accessions, matches, total_matches, source}；
    无匹配 found=False（正常状态，不报错）。
    """
    key = gene_id or _key_input(request, 'gene_id', 'protein_id', 'db_id')
    if key in (None, ''):
        raise ValidationError('gene_id is required')
    return ok(functional.get_gene_interproscan_matches(str(key).strip()))
