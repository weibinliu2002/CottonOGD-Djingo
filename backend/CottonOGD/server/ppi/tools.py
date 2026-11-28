"""LLM 工具：STRING PPI 网络。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.ppi import service


@tool(domain='ppi', name='ppi_string', max_result_chars=10000)
def ppi_string(
    gene_ids: Annotated[str, '基因 ID，多个用逗号分隔'],
    genome_id: Annotated[str, '基因组名'],
    score_threshold: Annotated[int, 'STRING 置信度阈值，默认 400'] = 400,
) -> dict:
    """查询一组基因的 STRING 蛋白互作网络。"""
    result = service.string_network(
        gene_ids=gene_ids, genome_id=genome_id,
        score_threshold=score_threshold)
    return {
        'nodes': result.get('nodes', [])[:100],
        'edges': result.get('edges', [])[:200],
        'count': result.get('count'),
    }
