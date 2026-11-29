"""genes 域 v1 接口：统一 ID 检索。

所有按 ID 取基因的入口（原 detail / summary / id-map）统一收敛到
``POST /v1/genes/lookup/``，通过 ``mode`` 选择返回粒度。
"""
from rest_framework.decorators import api_view

from CottonOGD.common.errors import InvalidValueError, ValidationError
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.genes import service


@api_view(['POST'])
@v1_api
def lookup(request):
    """POST /v1/genes/lookup/ — 统一 ID 检索入口。

    body:
      - ids: 单个 ID / 分隔字符串 / 列表（db_id、geneid、带版本号、alias、
        转录本 ID 均可）
      - genome_id: 可选，用于消歧（支持逗号分隔多个）
      - mode: ids | summary（默认）| detail

    返回解析结果（含逐条 matches、search_map、未命中列表）；mode=summary
    附带 geneid_result/gene_info_result/gene_go_result/gene_kegg_result；
    mode=detail 附带 detail（要求恰好解析出一个基因）。
    """
    data = request.data
    raw_ids = data.get('ids')
    if raw_ids in (None, '', []):
        raw_ids = (data.get('id') or data.get('gene_id')
                   or data.get('db_id'))
    if raw_ids in (None, '', []):
        raise ValidationError('ids is required')

    mode = str(data.get('mode') or 'summary').strip().lower()
    if mode not in ('ids', 'summary', 'detail'):
        raise InvalidValueError("mode 必须为 'ids' / 'summary' / 'detail'")

    genome_id = (data.get('genome_id')
                 or request.query_params.get('genome_id') or '')
    return ok(service.gene_lookup(raw_ids, genome_id, mode=mode))