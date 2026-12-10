"""AI 工具共用的小工具：结果裁剪、基因/物种解析。"""
from __future__ import annotations

from CottonOGD.common.errors import InvalidValueError, NotFoundError
from CottonOGD.models import Species_info


def clip_text(text, limit: int = 4000) -> str:
    text = text or ''
    return text if len(text) <= limit else text[:limit] + '…(已截断)'


def clip_items(items, limit: int) -> list:
    items = list(items or [])
    return items[:limit]


def resolve_genome(genome: str = '') -> str | None:
    """把模型给的基因组名解析成 Species_info.name。

    精确优先；否则子串唯一命中；歧义/不存在抛 InvalidValueError（附候选）。
    """
    genome = str(genome or '').strip()
    if not genome:
        return None
    exact = Species_info.objects.filter(name=genome).values_list(
        'name', flat=True).first()
    if exact:
        return exact
    fuzzy = list(Species_info.objects.filter(name__icontains=genome)
                 .values_list('name', flat=True)[:10])
    if len(fuzzy) == 1:
        return fuzzy[0]
    if fuzzy:
        raise InvalidValueError(
            f"genome '{genome}' 匹配到多个物种，请从候选中选择：{fuzzy}")
    raise NotFoundError(
        f"genome '{genome}' 不存在；可留空 genome 或提供正确物种名")
