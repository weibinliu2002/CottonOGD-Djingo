"""文本工具：截断（LLM 结果裁剪、日志摘要）。"""
from __future__ import annotations

import json


def clip_text(text: str, max_chars: int, *, suffix: str = '…[truncated]') -> str:
    """按字符数截断文本；保证返回值长度不超过 max_chars。"""
    if max_chars <= 0:
        return ''
    if len(text) <= max_chars:
        return text
    suffix = suffix[:max_chars]
    return text[:max(0, max_chars - len(suffix))] + suffix


def clip_json(obj, max_chars: int):
    """把对象序列化后按 max_chars 裁剪；返回（可能截断的）JSON 字符串。

    LLM 工具结果统一经此裁剪，避免超出上下文。
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(obj)
    return clip_text(text, max_chars)
