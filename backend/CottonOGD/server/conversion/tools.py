"""LLM 工具：基因 ID 跨基因组转换。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.conversion import service


@tool(domain='conversion', name='convert_gene_ids', max_result_chars=10000)
def convert_gene_ids(
    source_genome: Annotated[str, '源基因组名'],
    target_genome: Annotated[str, '目标基因组名'],
    gene_ids: Annotated[str, '基因 ID，多个用逗号分隔（最多 50 个）'],
) -> dict:
    """把基因 ID 从源基因组转换到目标基因组的同源位置基因。"""
    result = service.convert_gene_ids(source_genome, target_genome,
                                      str(gene_ids or ''))
    return {
        'source_genome': source_genome, 'target_genome': target_genome,
        'count': result.get('count', 0),
        'mapped': result.get('mapped', 0),
        'results': result.get('results', [])[:50],
    }
