"""LLM 工具：微共线性。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.synteny import service


@tool(domain='synteny', name='microsynteny_for_genes', max_result_chars=10000)
def microsynteny_for_genes(
    gene_ids: Annotated[str, '基因 ID，多个用逗号分隔'],
    source: Annotated[str, '源基因组（可选，留空自动推断）'] = '',
    target: Annotated[str, '目标基因组（可选，留空自动推断）'] = '',
) -> dict:
    """查询一组基因在已预计算基因组对中的微共线性区块。"""
    result = service.microsynteny(gene_ids, source=source, target=target)
    return {
        'source': result.get('source'), 'target': result.get('target'),
        'nodes': result.get('nodes', [])[:100],
        'links': result.get('links', [])[:200],
        'unresolved': result.get('unresolved', []),
    }
