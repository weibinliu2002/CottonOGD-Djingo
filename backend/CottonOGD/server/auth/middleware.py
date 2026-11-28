"""会话 token 中间件：token -> uuid 桥接（保留旧视图语义）。"""
from __future__ import annotations

from CottonOGD.common.auth import extract_token, resolve_session_token


class ClientTokenMiddleware:
    """校验 token 后把会话 uuid 注入 HTTP_UUID，供旧视图的 uuid 校验使用。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = extract_token(request)
        uuid = resolve_session_token(token)
        if uuid and not request.META.get('HTTP_UUID'):
            request.META['HTTP_UUID'] = uuid
        return self.get_response(request)
