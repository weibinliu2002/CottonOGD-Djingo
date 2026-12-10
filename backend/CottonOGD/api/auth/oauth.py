"""
第三方 OAuth（ORCID / Google / GitHub）回调视图。

流程：
1. 复刻 allauth ``OAuth2CallbackView`` 的核心逻辑：解析 state、用 code 换取 access token、完成第三方登录（拿到用户与 social account）；
2. 不再走 allauth 的会话登录（complete_social_login），改为签发 SimpleJWT 的 access + refresh token（有效期由 settings.SIMPLE_JWT 控制）；
3. 302 重定向到前端 OAuth 回调页 ``https://frontEND.example.com/oauth/callback/?access=...&refresh=...&next=...``，前端解析后持有 JWT 登录 SPA。

所有配置（provider 凭据、回调地址）走 settings.SOCIALACCOUNT_PROVIDERS / settings.OAUTH_CALLBACK_BASE，不硬编码。
"""
from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import View

from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.internal import statekit
from allauth.socialaccount.providers.base import AuthError
from allauth.account.utils import get_next_redirect_url
from allauth.utils import get_request_param, build_absolute_uri

logger = logging.getLogger(__name__)

# 统一错误响应格式：{"error": {"code": ..., "message": ...}}
_ERROR_CODE = "oauth_callback_error"
_ERROR_MESSAGE = "第三方登录回调处理失败，请重试或返回登录页重新发起第三方登录"


def _oauth2_adapter_class(provider_id: str):
    """按 provider id 取对应的 allauth OAuth2Adapter 子类。"""
    if provider_id == "google":
        from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter

        return GoogleOAuth2Adapter
    if provider_id == "orcid":
        from allauth.socialaccount.providers.orcid.views import OrcidOAuth2Adapter

        return OrcidOAuth2Adapter
    if provider_id == "github":
        from allauth.socialaccount.providers.github.views import GitHubOAuth2Adapter

        return GitHubOAuth2Adapter
    raise PermissionDenied(f"unknown oauth provider: {provider_id}")


class _OAuthCallbackView(View):
    """通用第三方 OAuth 回调视图（不依赖 allauth 的 URL 路由，直接实现签发 JWT + 跳前端）。"""

    provider_id: str

    @method_decorator(csrf_exempt)
    def dispatch(self, request: HttpRequest, *args: Any, **kwargs) -> HttpResponseRedirect:
        provider = get_adapter().get_provider(request, self.provider_id)

        # ---- 解析 state ----
        state_id = get_request_param(request, "state")
        state: dict[str, Any] | None = None
        if state_id:
            state = statekit.unstash_state(request, state_id)
        if state is None:
            # 无 state：登录流程未发起带 state 的请求，直接拒绝
            return _render_oauth_error(request)

        # ---- 回调错误（取消/业务错误）----
        if "error" in request.GET or "code" not in request.GET:
            auth_error = request.GET.get("error", None)
            if auth_error == "access_denied":
                return HttpResponseRedirect(reverse("socialaccount_login_cancelled"))
            return _render_oauth_error(request)

        # ---- 换取 token + 完成第三方登录 ----
        oauth_adapter = _oauth2_adapter_class(self.provider_id)(request)
        app = provider.app
        client = oauth_adapter.get_client(request, app)

        try:
            access_token = oauth_adapter.get_access_token_data(
                request, app, client,
                pkce_code_verifier=state.get("pkce_code_verifier"),
            )
            token = oauth_adapter.parse_token(access_token)
            if app.pk:
                token.app = app
            login = oauth_adapter.complete_login(
                request, app, token, response=access_token,
            )
            login.token = token
            login.state = state
            sociallogin = login  # 已完成的社交登录（含用户与 social account）
        except Exception as exc:  # noqa: BLE001  第三方 API 异常统一转错误响应
            logger.exception('OAuth %s 回调处理失败: %s', self.provider_id, exc)
            return _render_oauth_error(request)

        user = sociallogin.user
        assert user is not None
        # 保存社交账号（创建/更新 SocialAccount），social account.user 指向当前用户
        sociallogin.save(request)

        # ---- 签发 SimpleJWT（access + refresh）----
        from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

        access_token_obj = AccessToken.for_user(user)
        refresh_token_obj = RefreshToken.for_user(user)

        next_url = get_next_redirect_url(request)
        redirect_url = (
            f"{settings.OAUTH_CALLBACK_BASE}"
            f"?access={str(access_token_obj)}"
            f"&refresh={str(refresh_token_obj)}"
            f"&next={next_url or '/'}"
        )
        return HttpResponseRedirect(build_absolute_uri(request, redirect_url))


def github_oauth_callback(request: HttpRequest, *args: Any, **kwargs) -> HttpResponseRedirect:
    """GitHub OAuth 回调（/accounts/github/login/callback/）。"""
    return _OAuthCallbackView(provider_id='github').dispatch(request, *args, **kwargs)


def _render_oauth_error(request: HttpRequest) -> HttpResponseRedirect:
    """统一错误响应：JSON 格式 + 中文错误信息，前端可据此提示。"""
    from rest_framework.response import Response
    from rest_framework import status

    return Response(
        {'error': {'code': _ERROR_CODE, 'message': _ERROR_MESSAGE}},
        status=status.HTTP_400_BAD_REQUEST,
    )


def google_oauth_callback(request: HttpRequest, *args: Any, **kwargs) -> HttpResponseRedirect:
    """Google OAuth 回调（/accounts/google/login/callback/）。"""
    return _OAuthCallbackView(provider_id='google').dispatch(request, *args, **kwargs)


def orcid_oauth_callback(request: HttpRequest, *args: Any, **kwargs) -> HttpResponseRedirect:
    """ORCID OAuth 回调（/accounts/orcid/login/callback/）。"""
    return _OAuthCallbackView(provider_id='orcid').dispatch(request, *args, **kwargs)


def github_oauth_callback(request: HttpRequest, *args: Any, **kwargs) -> HttpResponseRedirect:
    """GitHub OAuth 回调（/accounts/github/login/callback/）。"""
    return _OAuthCallbackView(provider_id='github').dispatch(request, *args, **kwargs)
