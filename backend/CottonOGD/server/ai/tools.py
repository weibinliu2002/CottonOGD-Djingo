"""兼容入口：实际注册与执行见 server/ai/registry.py。"""
from CottonOGD.server.ai.registry import (  # noqa: F401
    execute_tool,
    tool_names,
    tool_specs,
)
