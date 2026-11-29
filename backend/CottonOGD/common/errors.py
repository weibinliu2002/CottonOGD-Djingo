"""统一错误体系（服务层抛 ServiceError 子类，api 层转 HTTP 响应）。

- server/** 只抛 ServiceError 子类，不返回 HTTP；
- api/** 通过 @v1_api 捕获并转成统一信封 {code, message, data}；
- 错误码为整数，HTTP 状态与语义对应（见 errors.md 文档）。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# =============================================================================
# 错误码常量（整数；HTTP 状态 = code // 100）
# =============================================================================
OK = 0
INVALID_PARAM = 40001          # 参数缺失 / 类型错误
INVALID_VALUE = 40002          # 参数取值非法 / 格式错误
PRECONDITION_FAILED = 40003    # 业务前置条件不满足
UNAUTHENTICATED = 40101        # 未认证 / 会话无效
TOKEN_EXPIRED = 40102          # JWT 过期
PERMISSION_DENIED = 40301      # 无权限 / 资源非本人
ACCOUNT_LOCKED = 40302         # 账号锁定
NOT_FOUND = 40401              # 资源不存在
CONFLICT = 40901               # 冲突（同名文件等）
UNSUPPORTED_MEDIA = 41501      # 上传类型不支持
PAYLOAD_TOO_LARGE = 41301      # 请求体超过上限
RATE_LIMITED = 42901           # 限流
INTERNAL_ERROR = 50001         # 内部错误
UPSTREAM_ERROR = 50201         # 上游服务（Meili/STRING/LLM）失败
NOT_CONFIGURED = 50301         # 服务未配置 / 不可用
INDEX_NOT_READY = 50302        # 注释描述索引未构建 / 版本不可用
UPSTREAM_TIMEOUT = 50401       # 外部工具超时


class ServiceError(Exception):
    """服务层统一异常基类：携带业务错误码与 HTTP 状态。

    code 默认按错误码常量的 HTTP 映射推导（code // 100）。
    """

    default_code = INTERNAL_ERROR

    def __init__(self, message: str, *, code: int | None = None,
                 details: Any = None):
        super().__init__(message)
        self.message = message
        self.code = code if code is not None else self.default_code
        self.http_status = self.code // 100
        self.details = details


class ValidationError(ServiceError):
    """40001 参数缺失 / 类型错误。"""
    default_code = INVALID_PARAM


class InvalidValueError(ServiceError):
    """40002 参数取值非法 / 格式错误。"""
    default_code = INVALID_VALUE


class PreconditionError(ServiceError):
    """40003 业务前置条件不满足。"""
    default_code = PRECONDITION_FAILED


class AuthenticationError(ServiceError):
    """40101 未认证 / 会话无效。"""
    default_code = UNAUTHENTICATED


class TokenExpiredError(ServiceError):
    """40102 JWT 过期。"""
    default_code = TOKEN_EXPIRED


class PermissionDeniedError(ServiceError):
    """40301 无权限 / 资源非本人。"""
    default_code = PERMISSION_DENIED


class AccountLockedError(ServiceError):
    """40302 账号锁定。"""
    default_code = ACCOUNT_LOCKED


class NotFoundError(ServiceError):
    """40401 资源不存在。"""
    default_code = NOT_FOUND


class ConflictError(ServiceError):
    """40901 冲突。"""
    default_code = CONFLICT


class UnsupportedMediaError(ServiceError):
    """41501 上传类型不支持。"""
    default_code = UNSUPPORTED_MEDIA


class RateLimitedError(ServiceError):
    """42901 限流。"""
    default_code = RATE_LIMITED


class UpstreamError(ServiceError):
    """50201 上游服务失败。"""
    default_code = UPSTREAM_ERROR


class ConfigurationError(ServiceError):
    """50301 服务未配置 / 不可用。"""
    default_code = NOT_CONFIGURED


class UpstreamTimeoutError(ServiceError):
    """50401 外部工具超时。"""
    default_code = UPSTREAM_TIMEOUT


class IndexLookupFailedError(ServiceError):
    """注释索引查询失败（SQLite 读取异常等）。"""
    default_code = INTERNAL_ERROR


class InternalError(ServiceError):
    """50001 内部错误（未分类异常的兜底）。"""
    default_code = INTERNAL_ERROR


def error_response_body(err: ServiceError) -> dict:
    """ServiceError -> 信封 body（供响应层使用）。"""
    return {'code': err.code, 'message': err.message,
            'data': err.details if isinstance(err.details, dict) else None}
