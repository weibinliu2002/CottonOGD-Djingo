"""ai 域 v1 接口：对话与工具 schema。

- POST /v1/ai/chat/   需有效会话（JWT 或 session token），历史由服务端按
  user:<id> 或匿名 session_uuid 管理；未配置 LLM 返回 50301，上游失败 50201。
- GET  /v1/ai/tools/  公开，返回 LLM 工具 schema（供前端/调试 introspection）。
"""
from django.conf import settings
from openai import OpenAIError
from rest_framework.decorators import api_view, authentication_classes

from CottonOGD.common.auth import require_session
from CottonOGD.common.errors import (
    ConfigurationError,
    InvalidValueError,
    UpstreamError,
    ValidationError,
)
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.ai.registry import tool_specs
from CottonOGD.server.ai_chat import AIChatNotConfigured, run_ai_chat

# 与 server.ai_chat.MAX_MESSAGE_CHARS 保持一致
MAX_MESSAGE_CHARS = 8000


def _truthy(value, *, default=False):
    if value in (None, ''):
        return default
    return str(value).strip().lower() not in ('0', 'false', 'no')


def _public(view):
    """公开端点：忽略无效/过期 Bearer。"""
    view = v1_api(view)
    view = authentication_classes([])(view)
    return view


@api_view(['POST'])
@v1_api
@require_session
def chat(request):
    """POST /v1/ai/chat/

    请求体：{"message": str(必填), "clear_history": bool(可选)}
    响应 data：{"answer", "tool_calls", "history_turns"}
    """
    data = request.data
    message = str(data.get('message') or '').strip()
    if not message:
        raise ValidationError('message is required')
    if len(message) > MAX_MESSAGE_CHARS:
        raise InvalidValueError(
            f'message too long (max {MAX_MESSAGE_CHARS} chars)')
    reset = _truthy(data.get('clear_history'), default=False)

    if not settings.AI_CHAT_ENABLED:
        raise ConfigurationError(
            'AI Chat 未启用：请在服务端 .env 配置 AI_CHAT_API_KEY / AI_CHAT_MODEL')

    # 历史按主体隔离：登录用户用 user:<id>，匿名会话用 session_uuid
    principal = request.principal
    if principal.kind == 'jwt' and principal.user is not None:
        history_key = f'user:{principal.user.id}'
        user_id = principal.user.id
    else:
        history_key = principal.session_uuid
        user_id = None

    try:
        result = run_ai_chat(message, uuid=history_key, reset=reset,
                             user_id=user_id)
    except AIChatNotConfigured as exc:
        raise ConfigurationError(str(exc)) from exc
    except OpenAIError as exc:
        raise UpstreamError(f'AI 模型调用失败：{exc}') from exc
    return ok(result)


@api_view(['GET'])
@_public
def tools(request):
    """GET /v1/ai/tools/ — LLM 工具 schema 列表。"""
    specs = tool_specs()
    return ok({
        'tools': specs,
        'count': len(specs),
        'names': [t['function']['name'] for t in specs],
    })
