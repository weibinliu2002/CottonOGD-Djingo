"""LLM 工具：变异区间查询。"""
from __future__ import annotations

from typing import Annotated

from CottonOGD.common.tooling import tool
from CottonOGD.server.variants import service


@tool(domain='variants', name='variant_region', max_result_chars=10000)
def variant_region(
    set_id: Annotated[int, '变异集 ID（必填）'],
    chrom: Annotated[str, '染色体（可选）'] = '',
    start: Annotated[int | None, '起点（可选）'] = None,
    end: Annotated[int | None, '终点（可选）'] = None,
    svtype: Annotated[str, '变异类型过滤（可选）'] = '',
    limit: Annotated[int, '返回条数，默认 100，最大 1000'] = 100,
) -> dict:
    """按变异集与区间查询 SNP/InDel/SV 位点。"""
    return service.variant_region(
        set_id=set_id, chrom=chrom or None, start=start, end=end,
        svtype=svtype or None, limit=min(int(limit or 100), 1000))
