"""LLM 工具：GO / KEGG 注释与富集（只返回结构化数据，不绘图）。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.ai.utils import clip_items
from CottonOGD.server.annotations import go as go_service
from CottonOGD.server.annotations import kegg as kegg_service


@tool(domain='annotations', name='go_annotation', max_result_chars=8000)
def go_annotation(
    gene_id: Annotated[str, '基因 ID，多个用逗号分隔'],
    genome_id: Annotated[str, '基因组名（可选，用于消歧）'] = '',
) -> dict:
    """查询基因的 GO 注释条目与 BP/MF/CC 分类计数。"""
    result = go_service.annotation(str(gene_id or ''), genome_id)
    results = result.get('results', [])
    return {
        'gene_list': result.get('gene_list'),
        'total': len(results),
        'results': clip_items(results, 30),
        'chart_data': result.get('chart_data'),
    }


@tool(domain='annotations', name='go_enrichment', max_result_chars=8000)
def go_enrichment(
    gene_id: Annotated[str, '基因 ID，多个用逗号分隔'],
    genome_id: Annotated[str, '背景基因组名（可选）'] = '',
    p_value_threshold: Annotated[float, '显著性阈值，默认 0.05'] = 0.05,
) -> dict:
    """对一组基因做 GO 富集分析（gseapy）。"""
    result = go_service.enrichment(str(gene_id or ''), genome_id,
                                   p_value_threshold)
    return {
        'input_gene_count': result.get('input_gene_count'),
        'results': clip_items(result.get('results', []), 30),
        'chart_data': result.get('chart_data'),
    }


@tool(domain='annotations', name='kegg_annotation', max_result_chars=8000)
def kegg_annotation(
    gene_id: Annotated[str, '基因 ID，多个用逗号分隔'],
    genome_id: Annotated[str, '基因组名（可选，用于消歧）'] = '',
) -> dict:
    """查询基因的 KEGG KO 与通路注释。"""
    result = kegg_service.annotation(str(gene_id or ''), genome_id)
    results = result.get('results', [])
    return {
        'gene_list': result.get('gene_list'),
        'total': len(results),
        'results': clip_items(results, 20),
        'chart_data': result.get('chart_data'),
    }


@tool(domain='annotations', name='kegg_enrichment', max_result_chars=8000)
def kegg_enrichment(
    gene_id: Annotated[str, '基因 ID，多个用逗号分隔'],
    genome_id: Annotated[str, '背景基因组名（可选）'] = '',
    p_value_threshold: Annotated[float, '显著性阈值，默认 0.05'] = 0.05,
) -> dict:
    """对一组基因做 KEGG 通路富集分析。"""
    result = kegg_service.enrichment(str(gene_id or ''), genome_id,
                                     p_value_threshold)
    return {
        'input_gene_count': result.get('input_gene_count'),
        'results': clip_items(result.get('results', []), 20),
        'chart_data': result.get('chart_data'),
    }
