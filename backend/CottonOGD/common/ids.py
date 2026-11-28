"""ID 解析与归一化工具：基因/转录本 ID 列表拆分、清洗、归一化。

收敛原三套实现（views/gene_id_result._split_ids、views/location_ID.clean_gene_id、
server/ai_tools 内联拆分）中的通用部分。
"""
from __future__ import annotations

import re

# 支持：JSON 数组在 api 层解析；字符串列表用以下分隔符
# （逗号/分号/竖线/空白，兼容前端 URL 中 '+' 解码为空格）
_ID_SEPARATORS = re.compile(r'[,;|\s]+')

# 版本号/异构体后缀（转录本 .1、基因 v1.1 等），供归一化使用
_VERSION_SUFFIX_RE = re.compile(r'(\.\d+)$')


def split_ids(raw) -> list[str]:
    """把用户输入的基因/转录本 ID 拆成列表。

    支持 list/tuple（原样保留非空项）、JSON 数组字符串、逗号/分号/空白分隔字符串。
    """
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item).strip()]
    if not isinstance(raw, str):
        return [str(raw)] if str(raw).strip() else []
    return [part for part in _ID_SEPARATORS.split(raw.strip()) if part]


def clean_gene_id(gene_id: str) -> str:
    """清洗单个基因 ID：去引号、空白、URL 编码残留。"""
    if not isinstance(gene_id, str):
        return ''
    cleaned = gene_id.strip().strip('\'"').strip()
    return cleaned


def strip_version(gene_id: str) -> str:
    """去掉基因 ID 末尾的版本号（Gh_A01G000100.5 -> Gh_A01G000100）。

    仅当后缀是「点+纯数字」且主 ID 非空时生效；纯数字 ID 不受影响。
    """
    if not gene_id:
        return gene_id
    stripped = _VERSION_SUFFIX_RE.sub('', gene_id, count=1)
    return stripped or gene_id


def dedupe(ids: list[str]) -> list[str]:
    """保序去重。"""
    seen = set()
    out = []
    for item in ids:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out
