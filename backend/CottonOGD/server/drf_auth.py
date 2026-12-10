"""DRF 认证类：宽松 JWT（兼容旧版前端残留的 UUID token）。

背景：旧版前端把会话 token（`secrets.token_urlsafe` 生成的 UUID 映射，不是 JWT）
存在 localStorage 的 `auth_token` 里，并在 axios 请求拦截器中统一加
`Authorization: Bearer <token>`。SimpleJWT 默认会对这种非 JWT 值直接抛
401「Given token not valid for any token type」，导致：
- 公开接口（登录/注册）在参数校验前就被拦截；
- 受保护接口返回 SimpleJWT 的英文错误，而不是项目文档约定的
  `{"error": {"code": "auth_error", "message": "未登录"}}`。

处理方式：无效/过期 token 视为「未认证」（返回 None），由视图/权限类决定行为。
公开接口照常执行；受保护接口统一返回项目自己的 401 JSON。
"""
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed, InvalidToken


class LenientJWTAuthentication(JWTAuthentication):
    """JWT 认证：token 无效时按匿名处理，而不是直接 401。"""

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except (InvalidToken, AuthenticationFailed):
            # 无效/过期 token，或 token 对应用户已被注销
            return None