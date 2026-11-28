"""统一认证：JWT（SimpleJWT）与匿名会话 token 双通道解析。

Principal 三种形态：
- jwt:      SimpleJWT 用户（注册用户）
- session:  匿名会话（POST /v1/auth/session/ 签发，Redis auth_token:*）
- anonymous

api 层用 @require_session / @require_user 声明需求；
server 层不接触本模块。
"""
from __future__ import annotations

import functools
import logging
import secrets
import uuid as uuid_lib
import os
import shutil
from dataclasses import dataclass
from typing import Literal

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

SESSION_TOKEN_PREFIX = 'auth_token:'
SESSION_TOKEN_TTL = 60 * 60 * 24 * 7  # 7 天（与旧 server/auth.py 一致）
SESSION_COOKIE_NAME = 'auth_token'
# 会话临时目录（热图等生成文件），与旧 UuidManager 语义一致
SESSION_TEMP_PREFIX = 'uuid_session:'


@dataclass(frozen=True)
class Principal:
    kind: Literal['jwt', 'session', 'anonymous']
    user: object | None = None
    session_uuid: str | None = None
    token: str | None = None


# =============================================================================
# 会话 token 存取（原 server/auth.py 的 issue/resolve/revoke）
# =============================================================================
def issue_session_token(session_uuid: str) -> str:
    """为会话 uuid 签发 token，落 Redis。"""
    token = secrets.token_urlsafe(32)
    cache.set(f'{SESSION_TOKEN_PREFIX}{token}', session_uuid, SESSION_TOKEN_TTL)
    return token


def resolve_session_token(token: str | None) -> str | None:
    """token -> 会话 uuid；无效返回 None。"""
    if not token:
        return None
    return cache.get(f'{SESSION_TOKEN_PREFIX}{token}')


def revoke_session_token(token: str | None) -> None:
    cache.delete(f'{SESSION_TOKEN_PREFIX}{token}')


def extract_token(request) -> str | None:
    """Authorization: Bearer 优先，其次 auth_token cookie。"""
    auth = request.META.get('HTTP_AUTHORIZATION', '')
    if auth.startswith('Bearer '):
        return auth[7:].strip()
    return request.COOKIES.get(SESSION_COOKIE_NAME)


# =============================================================================
# 会话临时文件槽（原 views/base.py UuidManager / _CacheSessionMap）
# =============================================================================
def session_add_entry(session_uuid: str, file_type: str, file_path: str) -> None:
    """记录会话关联的生成文件；同类型旧文件先删除。"""
    entry = cache.get(f'{SESSION_TEMP_PREFIX}{session_uuid}')
    if entry is None:
        entry = {}
    old = entry.get(file_type)
    if old and os.path.exists(old):
        try:
            os.remove(old)
        except OSError:
            logger.warning('failed to remove stale session file %s', old)
    entry[file_type] = file_path
    cache.set(f'{SESSION_TEMP_PREFIX}{session_uuid}', entry,
              60 * 60 * 24)


def session_get_files(session_uuid: str, default=None) -> dict:
    value = cache.get(f'{SESSION_TEMP_PREFIX}{session_uuid}')
    return value if value is not None else (default if default is not None else {})


def session_delete_entry(session_uuid: str) -> None:
    """删除会话条目与临时目录。"""
    cache.delete(f'{SESSION_TEMP_PREFIX}{session_uuid}')
    session_path = os.path.join(settings.TEMP_DIR, session_uuid)
    try:
        if os.path.exists(session_path):
            shutil.rmtree(session_path)
    except OSError as exc:
        logger.error('failed to delete session dir %s: %s', session_path, exc)


def create_session() -> tuple[str, str]:
    """创建匿名会话：生成 uuid、建临时目录、签发 token。返回 (uuid, token)。"""
    session_uuid = str(uuid_lib.uuid4())
    token = issue_session_token(session_uuid)
    cache.set(f'{SESSION_TEMP_PREFIX}{session_uuid}',
              {'uuid': session_uuid}, 60 * 60 * 24)
    os.makedirs(os.path.join(settings.TEMP_DIR, session_uuid), exist_ok=True)
    return session_uuid, token


# =============================================================================
# Principal 解析与权限装饰器（api 层使用）
# =============================================================================
def resolve_principal(request) -> Principal:
    """从请求解析 Principal：JWT 优先，其次 session token，最后匿名。

    JWT 无效/过期按 session/anonymous 降级（与 LenientJWTAuthentication 语义一致），
    由 @require_user 决定是否拒绝。
    """
    token = extract_token(request)
    if token:
        # 1) 尝试 SimpleJWT
        user = _try_jwt_user(token)
        if user is not None:
            return Principal(kind='jwt', user=user, token=token)
        # 2) 尝试匿名会话
        session_uuid = resolve_session_token(token)
        if session_uuid:
            return Principal(kind='session', session_uuid=session_uuid,
                             token=token)
    # 3) 兼容：旧前端直接传 uuid header（灰度开关）
    if getattr(settings, 'SESSION_ACCEPT_UUID_HEADER', False):
        header_uuid = request.headers.get('uuid')
        if header_uuid and resolve_session_token(header_uuid):
            return Principal(kind='session', session_uuid=header_uuid)
    return Principal(kind='anonymous')


def _try_jwt_user(token: str):
    """尝试用 SimpleJWT 解码 token；失败返回 None。"""
    try:
        from rest_framework_simplejwt.authentication import JWTAuthentication
        from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
        validated = JWTAuthentication().get_validated_token(token)
        return JWTAuthentication().get_user(validated)
    except (InvalidToken, TokenError, Exception):
        return None


def principal_from_request(request) -> Principal:
    """视图内便捷获取（装饰器已解析时优先用缓存的 principal）。"""
    cached = getattr(request, '_principal', None)
    if cached is not None:
        return cached
    principal = resolve_principal(request)
    request._principal = principal
    return principal


def require_user(view_func):
    """要求 JWT 登录用户；否则 401 信封（由 @v1_api 输出）。"""

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        principal = principal_from_request(request)
        if principal.kind != 'jwt' or principal.user is None:
            from CottonOGD.common.errors import AuthenticationError
            raise AuthenticationError('login required')
        request.principal = principal
        return view_func(request, *args, **kwargs)

    return wrapper


def require_session(view_func):
    """要求有效会话（JWT 或 session token）；否则 401。"""

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        principal = principal_from_request(request)
        if principal.kind == 'anonymous':
            from CottonOGD.common.errors import AuthenticationError
            raise AuthenticationError('session required')
        request.principal = principal
        return view_func(request, *args, **kwargs)

    return wrapper
