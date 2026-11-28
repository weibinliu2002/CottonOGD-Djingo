"""LLM 工具框架：@tool 装饰器、schema 自动生成、注册表、执行器。

设计目标：函数即工具。新增工具只写一个带类型注解 + docstring 的函数，
OpenAI function schema 由本模块自动生成，无需手写 TOOL_SPECS。

server/<domain>/tools.py 中注册；server/ai/registry.py 聚合。
"""
from __future__ import annotations

import functools
import inspect
import logging
import time
import types
import typing
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, Literal, get_args, get_origin, get_type_hints

from CottonOGD.common.errors import ServiceError, INVALID_PARAM, NOT_FOUND

logger = logging.getLogger(__name__)

# JSON Schema 类型映射
_PY_TO_JSON: dict = {
    str: 'string', int: 'integer', float: 'number', bool: 'boolean',
}


@dataclass
class ToolContext:
    """工具执行上下文：由 api 层构造，executor 注入；不进入 JSON Schema。"""
    session_uuid: str | None = None
    user_id: int | None = None
    request_id: str | None = None
    max_items: int = 50
    timeout_s: int = 60
    locale: str = 'zh-CN'


@dataclass
class ToolSpec:
    name: str
    domain: str
    description: str
    parameters: dict          # JSON Schema
    func: Callable
    max_result_chars: int = 8000
    read_only: bool = True
    result_view: Callable | None = None


class ToolRegistry:
    """模块级工具注册表（每个进程一份）。"""

    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f'duplicate tool name: {spec.name}')
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def all(self) -> dict[str, ToolSpec]:
        return dict(self._tools)

    def specs(self, enabled_domains: list[str] | None = None) -> list[dict]:
        """输出 OpenAI tools 数组；enabled_domains=None 时全部只读工具。"""
        out = []
        for spec in self._tools.values():
            if enabled_domains is not None and spec.domain not in enabled_domains:
                continue
            if not spec.read_only:
                continue
            out.append({
                'type': 'function',
                'function': {
                    'name': spec.name,
                    'description': spec.description,
                    'parameters': spec.parameters,
                },
            })
        return out


REGISTRY = ToolRegistry()


def _annotation_to_schema(hint, meta: list) -> dict:
    """把类型注解转为 JSON Schema 片段；meta 为 Annotated 的附加描述。"""
    schema: dict = {}
    # 剥掉 Annotated
    if get_origin(hint) is Annotated or (hasattr(hint, '__metadata__')):
        base = get_args(hint)[0]
        for m in getattr(hint, '__metadata__', []):
            meta.append(m)
        hint = base

    origin = get_origin(hint)
    if origin is Literal:
        values = list(get_args(hint))
        first = _PY_TO_JSON.get(type(values[0]), 'string')
        schema = {'type': first, 'enum': values}
    elif origin in (list, typing.List):
        (item_hint,) = get_args(hint) or (str,)
        schema = {'type': 'array',
                  'items': _annotation_to_schema(item_hint, [])}
    elif origin in (dict, typing.Dict):
        schema = {'type': 'object'}
    elif origin is typing.Union or origin is types.UnionType:
        # Optional[X] / X | None / X | Y -> 取非 None 分支（JSON Schema 用 anyOf
        # 表达真正多分支，这里业务上只见 Optional，取首个非 None 类型即可）
        args = [a for a in get_args(hint) if a is not type(None)]
        if not args:
            schema = {'type': 'string'}
        else:
            schema = _annotation_to_schema(args[0], [])
    elif hint in _PY_TO_JSON:
        schema = {'type': _PY_TO_JSON[hint]}
    elif hint in (typing.Any, None) or hint is type(None):
        schema = {'type': 'string'}
    else:
        schema = {'type': 'string'}
    return schema


def schema_from_signature(func: Callable) -> dict:
    """从函数签名生成 JSON Schema（Annotated 提供描述，默认值决定 required）。"""
    sig = inspect.signature(func)
    hints = {}
    try:
        hints = get_type_hints(func, include_extras=True)
    except Exception:
        hints = {name: p.annotation for name, p in sig.parameters.items()}

    properties: dict = {}
    required: list = []
    for name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL,
                          inspect.Parameter.VAR_KEYWORD):
            continue
        if name == 'ctx' or (hints.get(name) is ToolContext):
            continue  # 上下文参数不进 schema
        hint = hints.get(name, str)
        meta: list = []
        schema = _annotation_to_schema(hint, meta)
        for m in meta:
            if isinstance(m, str):
                schema['description'] = m
            elif isinstance(m, dict):
                schema.update(m)
        if param.default is inspect.Parameter.empty:
            required.append(name)
        else:
            if param.default is not None:
                schema.setdefault('default', param.default)
        properties[name] = schema

    return {'type': 'object', 'properties': properties, 'required': required}


def _parse_docstring_description(func: Callable) -> str:
    doc = inspect.getdoc(func) or ''
    # 取 docstring 首段（到空行或 Args: 为止）
    lines = []
    for line in doc.splitlines():
        if line.strip() in ('', 'Args:', 'Returns:', 'Raises:'):
            break
        lines.append(line.strip())
    return ' '.join(lines).strip()


def validate_arguments(spec: ToolSpec, arguments: dict) -> dict:
    """用 pydantic 动态建模校验参数；失败抛 ValidationError 错误码。

    校验通过后返回类型规整后的参数（str/int/float/bool 已转换）。
    """
    try:
        import pydantic
    except ImportError:
        return arguments  # 无 pydantic 时跳过强校验

    fields: dict = {}
    for name, schema in spec.parameters.get('properties', {}).items():
        py_type = {'string': str, 'integer': int, 'number': float,
                   'boolean': bool,
                   'array': list, 'object': dict}.get(schema.get('type'), str)
        required = name in spec.parameters.get('required', [])
        if required:
            fields[name] = (py_type, ...)
        else:
            fields[name] = (py_type | None,
                            pydantic.Field(default=schema.get('default')))
    model = pydantic.create_model(f'{spec.name}_args', **fields)
    try:
        validated = model(**arguments)
    except pydantic.ValidationError as exc:
        raise ServiceError(
            'invalid tool arguments: ' + exc.errors()[0].get('msg', ''),
            code=INVALID_PARAM,
            details={'errors': exc.errors()}) from exc
    return {k: v for k, v in validated.model_dump().items() if v is not None}


def tool(*, domain: str, name: str | None = None,
         description: str | None = None,
         max_result_chars: int = 8000,
         read_only: bool = True,
         result_view: Callable | None = None):
    """@tool 装饰器：注册函数为 LLM 工具，自动生成 schema。"""
    def decorator(func: Callable) -> Callable:
        spec = ToolSpec(
            name=name or func.__name__,
            domain=domain,
            description=description or _parse_docstring_description(func),
            parameters=schema_from_signature(func),
            func=func,
            max_result_chars=max_result_chars,
            read_only=read_only,
            result_view=result_view,
        )
        REGISTRY.register(spec)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)

        wrapper.tool_spec = spec
        return wrapper

    return decorator


def execute_tool(name: str, arguments, *,
                 ctx: ToolContext | None = None) -> tuple[dict, int]:
    """执行工具：白名单 -> 参数校验 -> 调用 -> 结果精简。

    返回 (result_dict, elapsed_ms)。任何异常都转为
    {'error': code, 'message': ...} 返回给模型，不中断对话。
    """
    start = time.monotonic()
    spec = REGISTRY.get(name)
    if spec is None:
        return ({'error': NOT_FOUND, 'message': f'unknown tool: {name}'}, 0)

    # arguments 可能是 JSON 字符串（OpenAI tool_calls 约定）
    if isinstance(arguments, str):
        try:
            import json
            arguments = json.loads(arguments or '{}')
        except ValueError:
            return ({'error': INVALID_PARAM,
                     'message': 'arguments is not valid JSON'}, 0)
    if not isinstance(arguments, dict):
        arguments = {}

    try:
        validated = validate_arguments(spec, arguments)
        result = spec.func(**validated, ctx=ctx) if _accepts_ctx(spec.func) \
            else spec.func(**validated)
        if spec.result_view is not None:
            result = spec.result_view(result)
        elapsed = int((time.monotonic() - start) * 1000)
        return (result if isinstance(result, dict) else {'result': result},
                elapsed)
    except ServiceError as err:
        elapsed = int((time.monotonic() - start) * 1000)
        body = {'error': err.code, 'message': err.message}
        if err.details is not None:
            body['details'] = err.details
        return (body, elapsed)
    except Exception as exc:  # noqa: BLE001 工具异常回给模型
        logger.exception('tool %s failed', name)
        elapsed = int((time.monotonic() - start) * 1000)
        return ({'error': 50001, 'message': f'tool failed: {exc}'}, elapsed)


def _accepts_ctx(func: Callable) -> bool:
    try:
        hints = get_type_hints(func)
        return hints.get('ctx') is ToolContext or 'ctx' in inspect.signature(func).parameters
    except Exception:
        return False
