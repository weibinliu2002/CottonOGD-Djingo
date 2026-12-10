"""认证域：会话 token、账号服务、allauth 适配器。"""
from CottonOGD.common.auth import (  # noqa: F401
    SESSION_COOKIE_NAME as COOKIE_NAME,
    extract_token,
    issue_session_token as issue_token,
    resolve_session_token as resolve_token,
    revoke_session_token as revoke_token,
)
from CottonOGD.server.auth.middleware import ClientTokenMiddleware  # noqa: F401
