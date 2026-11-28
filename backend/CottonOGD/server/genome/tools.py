"""LLM 工具：按坐标检索基因。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.genome import service


@tool(domain='genome', name='search_by_location', max_result_chars=8000)
def search_by_location(
    genome: Annotated[str, '基因组名'],
    region: Annotated[str, "区间，格式 'chr:start-end'，如 A01:1000-200000"],
) -> dict:
    """在指定基因组的坐标区间内检索重叠基因。"""
    result = service.search_by_location(genome, region)
    return {
        'genome': result['genome'], 'region': result['region'],
        'count': result['count'],
        'genes': result['genes'][:100],
    }
