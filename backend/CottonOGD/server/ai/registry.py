"""LLM 工具注册表：导入各域 tools.py 触发 @tool 注册，并对外提供查询/执行。"""
from __future__ import annotations

from CottonOGD.common.tooling import REGISTRY, ToolContext, execute_tool as _execute

# 导入即注册（顺序决定 tools 列表顺序）
_TOOL_MODULES = (
    'CottonOGD.server.search.tools',
    'CottonOGD.server.genes.tools',
    'CottonOGD.server.annotations.tools',
    'CottonOGD.server.sequences.tools',
    'CottonOGD.server.expression.tools',
    'CottonOGD.server.genome.tools',
    'CottonOGD.server.orthofinder.tools',
    'CottonOGD.server.conversion.tools',
    'CottonOGD.server.synteny.tools',
    'CottonOGD.server.variants.tools',
    'CottonOGD.server.ppi.tools',
)


def _load():
    import importlib

    for module in _TOOL_MODULES:
        importlib.import_module(module)


_load()


def tool_specs(enabled_domains: list[str] | None = None) -> list[dict]:
    """OpenAI tools 数组（仅只读工具）。"""
    return REGISTRY.specs(enabled_domains)


def tool_names() -> list[str]:
    return sorted(REGISTRY.all())


def execute_tool(name: str, arguments, *,
                 ctx: ToolContext | None = None) -> tuple[dict, int]:
    return _execute(name, arguments, ctx=ctx)
