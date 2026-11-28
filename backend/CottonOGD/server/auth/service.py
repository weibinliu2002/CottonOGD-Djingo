"""账号服务：注册、邮箱验证、登录、JWT 刷新、密码、第三方绑定。

纯业务层：输入普通参数 / 用户对象，返回 dict；失败抛 ServiceError 子类。
HTTP 请求对象只作为 allauth 流程的上下文透传，不返回任何 HTTP 响应。
"""
from __future__ import annotations

import logging
import re
from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache

from CottonOGD.common.errors import (
    AccountLockedError,
    AuthenticationError,
    ConflictError,
    PreconditionError,
    InvalidValueError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationError,
)
from CottonOGD.server.auth import COOKIE_NAME, extract_token, issue_token, revoke_token

logger = logging.getLogger(__name__)

# 登录失败锁定：allauth login_failed 限流（settings.ACCOUNT_RATE_LIMITS），
# 5 次失败后的下一次请求被拒绝（15 分钟窗口）
LOGIN_LOCK_FAIL_LIMIT = 5
RESUBMIT_EMAIL_COOLDOWN_SECONDS = 60

_PASSWORD_LETTER_RE = re.compile(r'[A-Za-z]')
_PASSWORD_NUM_RE = re.compile(r'[0-9]')


# =============================================================================
# 校验与序列化
# =============================================================================
def check_password_strength(password: str) -> None:
    """密码强度：≥8 位且同时包含字母和数字；不满足抛 InvalidValueError。"""
    if len(password) < 8:
        raise InvalidValueError('密码长度不能少于8位（当前长度 %d）' % len(password))
    if not _PASSWORD_LETTER_RE.search(password):
        raise InvalidValueError('密码必须包含字母')
    if not _PASSWORD_NUM_RE.search(password):
        raise InvalidValueError('密码必须包含数字')


def user_dict(user, email_verified: bool | None = None) -> dict:
    """用户信息（不暴露敏感字段）。"""
    from allauth.account.models import EmailAddress

    if email_verified is None:
        email_verified = EmailAddress.objects.filter(
            user=user, email__iexact=user.email, verified=True
        ).exists()
    is_admin = bool(user.is_staff or user.is_superuser)
    return {
        'id': user.id,
        'username': user.username,
        'email': user.email,
        'email_verified': bool(email_verified),
        'is_staff': bool(user.is_staff),
        'is_superuser': bool(user.is_superuser),
        'role': 'admin' if is_admin else 'user',
    }


def _verification_mail_cooldown_key(email: str) -> str:
    return 'resubmit_verification:%s' % email


def _get_user_or_404(email: str):
    user = get_user_model().objects.filter(email=email).first()
    if user is None:
        raise NotFoundError('该邮箱未注册')
    return user


def _send_confirmation(email_address, request, *, signup: bool) -> None:
    """走 allauth 发送流程（保证确认记录带 sent 时间戳、HMAC/DB key 一致）。"""
    if email_address is not None:
        email_address.send_confirmation(request, signup=signup)


# =============================================================================
# 注册 / 邮箱验证
# =============================================================================
def register(*, email: str = '', username: str = '', password: str = '',
             confirm_password: str = '', request=None) -> dict:
    from allauth.account.models import EmailAddress

    email = (email or '').strip().lower()
    username = (username or '').strip()
    password = password or ''
    confirm_password = confirm_password or ''

    if not email:
        raise ValidationError('email 不能为空')
    if not username:
        raise ValidationError('username 不能为空')
    if not password:
        raise ValidationError('password 不能为空')
    if confirm_password != password:
        raise InvalidValueError('两次输入的密码不一致')
    check_password_strength(password)

    user_model = get_user_model()
    if user_model.objects.filter(email__iexact=email).exists():
        raise ConflictError('该邮箱已被注册，请直接登录或先解绑第三方账号')
    if user_model.objects.filter(username__iexact=username).exists():
        raise ConflictError('该用户名已被占用，请更换用户名')

    user = user_model()
    user.email = email
    user.username = username
    user.set_password(password)
    user.is_active = False  # 未验证邮箱，禁止直接登录
    user.save()
    EmailAddress.objects.create(user=user, email=email, verified=False)

    email_address = EmailAddress.objects.filter(
        user=user, email__iexact=email).first()
    _send_confirmation(email_address, request, signup=True)
    cache.set(_verification_mail_cooldown_key(email), 1,
              RESUBMIT_EMAIL_COOLDOWN_SECONDS)

    return {
        'email': email,
        'email_verified': False,
        'user': user_dict(user, email_verified=False),
    }


def verify_email(key: str = '', request=None) -> dict:
    if not key:
        raise ValidationError('key 不能为空')

    from allauth.account.adapter import get_adapter
    from allauth.account.models import get_emailconfirmation_model

    confirmation = get_emailconfirmation_model().from_key(key)
    if confirmation is None:
        raise InvalidValueError('验证邮件链接无效或已过期，请重新发起邮箱验证')

    if not get_adapter(request).confirm_email(request, confirmation.email_address):
        raise PreconditionError('邮箱验证失败，请稍后重试')

    verified_user = confirmation.email_address.user
    if not verified_user.is_active:
        verified_user.is_active = True
        verified_user.save(update_fields=['is_active'])
    return {'email_verified': True}


# =============================================================================
# 登录 / token
# =============================================================================
def login(*, email: str = '', username: str = '', password: str = '',
          request=None) -> dict:
    from allauth.account.models import EmailAddress
    from allauth.account.forms import LoginForm

    email = (email or '').strip().lower()
    username = (username or '').strip()
    password = password or ''
    if not password:
        raise ValidationError('password 不能为空')
    if not email and not username:
        raise ValidationError('email 与 username 至少提供一个')
    if email and username:
        raise InvalidValueError('email 与 username 只能提供其中一个')

    form = LoginForm(data={'login': email or username, 'password': password},
                     request=request)
    if not form.is_valid():
        error_codes = [
            item.get('code')
            for items in form.errors.get_json_data().values()
            for item in items
        ]
        if 'too_many_login_attempts' in error_codes:
            raise AccountLockedError(
                '登录失败次数过多，账号已临时锁定，请 15 分钟后重试')
        raise AuthenticationError('登录失败：邮箱/用户名或密码不正确')

    user = form.user
    if not user.is_active:
        raise PermissionDeniedError(
            '邮箱尚未验证，请先查收验证邮件完成邮箱验证后再登录')

    email_verified = EmailAddress.objects.filter(
        user=user, email__iexact=user.email, verified=True).exists()

    from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

    return {
        'access': str(AccessToken.for_user(user)),
        'refresh': str(RefreshToken.for_user(user)),
        'user': user_dict(user, email_verified=email_verified),
    }


def refresh_access_token(refresh: str = '') -> dict:
    if not refresh:
        raise ValidationError('refresh 不能为空')

    from rest_framework_simplejwt.exceptions import TokenError
    from rest_framework_simplejwt.serializers import TokenRefreshSerializer

    try:
        serializer = TokenRefreshSerializer(data={'refresh': refresh})
        serializer.is_valid(raise_exception=True)
    except TokenError:
        raise AuthenticationError('刷新令牌无效或已过期')
    except Exception as exc:  # noqa: BLE001  DRF 校验错误（400）统一转 401
        if getattr(exc, 'status_code', None) != 400:
            raise
        raise AuthenticationError('刷新令牌无效或已过期')

    return {
        'access': serializer.validated_data.get('access'),
        'refresh': serializer.validated_data.get('refresh'),
    }


def obtain_token(*, username: str = '', email: str = '', password: str = '',
                 request=None) -> dict:
    """SimpleJWT 兼容端点：username/email + password -> access/refresh。"""
    return login(email=email, username=username, password=password,
                 request=request)


# =============================================================================
# 邮箱验证重发 / 密码重置
# =============================================================================
def resend_verification(email: str = '', request=None) -> dict:
    from allauth.account.models import EmailAddress

    email = (email or '').strip().lower()
    if not email:
        raise ValidationError('email 不能为空')
    user = _get_user_or_404(email)

    cooldown_key = _verification_mail_cooldown_key(email)
    if cache.get(cooldown_key) is not None:
        raise RateLimitedError(
            '邮箱验证邮件发送过于频繁，请 %d 秒后重试'
            % RESUBMIT_EMAIL_COOLDOWN_SECONDS)
    cache.set(cooldown_key, 1, RESUBMIT_EMAIL_COOLDOWN_SECONDS)

    email_address = EmailAddress.objects.filter(
        user=user, email__iexact=email).first()
    _send_confirmation(email_address, request, signup=False)
    return {'email': email}


def forgot_password(email: str = '', request=None) -> dict:
    email = (email or '').strip().lower()
    if not email:
        raise ValidationError('email 不能为空')

    users = get_user_model().objects.filter(email=email)
    if not users:
        # 防枚举：与「请求过于频繁」同一错误，不区分邮箱是否存在
        raise AuthenticationError('该邮箱对应的账号不存在，或密码重置请求过于频繁')

    from allauth.account import app_settings as allauth_app_settings
    from allauth.account.internal.flows.password_reset import request_password_reset

    request_password_reset(request, email, list(users),
                           allauth_app_settings.PASSWORD_RESET_TOKEN_GENERATOR())
    return {'email': email}


def reset_password(*, uidb36: str = '', key: str = '',
                   new_password: str = '', request=None) -> dict:
    if not uidb36 or not key:
        raise ValidationError('uidb36 与 key 不能为空')
    check_password_strength(new_password)

    from allauth.account.forms import ResetPasswordKeyForm, UserTokenForm

    token_form = UserTokenForm(data={'uidb36': uidb36, 'key': key})
    if not token_form.is_valid() or token_form.reset_user is None:
        raise InvalidValueError('密码重置令牌无效或已过期')

    reset_user = token_form.reset_user
    password_form = ResetPasswordKeyForm(
        data={'password1': new_password, 'password2': new_password},
        user=reset_user, temp_key=key)
    if not password_form.is_valid():
        raise InvalidValueError('密码重置失败：%s' % '；'.join(
            ' '.join(errors) for errors in password_form.errors.values()))
    password_form.save()

    from allauth.account.internal.flows.password_reset import finalize_password_reset

    finalize_password_reset(request, reset_user)
    return {'reset': True}


# =============================================================================
# 当前用户 / 密码 / 第三方绑定
# =============================================================================
def current_user(user) -> dict:
    from allauth.socialaccount.models import SocialAccount

    bound = [
        {
            'provider': sa.provider,
            'uid': sa.uid,
            'connected_at': sa.date_joined.isoformat() if sa.date_joined else None,
        }
        for sa in SocialAccount.objects.filter(user=user).order_by('date_joined')
    ]
    return {**user_dict(user), 'bound_third_party_accounts': bound}


def delete_account(user, request=None) -> dict:
    from django.contrib.auth import logout

    email = user.email
    logout(request) if request is not None else None
    user.delete()
    return {'deleted': True, 'email': email}


def change_password(user, new_password: str = '', request=None) -> dict:
    from allauth.account.adapter import get_adapter

    check_password_strength(new_password)
    adapter = get_adapter(request)
    adapter.set_password(user, new_password)
    user.save()
    adapter.send_notification_mail('account/email/password_changed', user)
    return {'changed': True}


def set_password(user, new_password: str = '', request=None) -> dict:
    from allauth.account.adapter import get_adapter

    check_password_strength(new_password)
    adapter = get_adapter(request)
    adapter.set_password(user, new_password)
    user.save()
    return {'set': True}


def account_methods() -> dict:
    return {
        'methods': [
            {'type': 'email', 'label': '邮箱登录', 'action': 'login',
             'can_bind': False, 'can_unbind': False},
            {'type': 'username', 'label': '用户名登录', 'action': 'login',
             'can_bind': False, 'can_unbind': False},
            {'type': 'oauth', 'label': 'ORCID / Google 第三方登录',
             'action': 'oauth_login', 'can_bind': True, 'can_unbind': True},
            {'type': 'bind', 'label': '绑定第三方账号', 'action': 'bind',
             'can_bind': True, 'can_unbind': False},
            {'type': 'unbind', 'label': '解绑第三方账号', 'action': 'unbind',
             'can_bind': False, 'can_unbind': True},
        ],
    }


def bind_third_party(user, *, provider: str = '', uid: str = '') -> dict:
    from allauth.socialaccount.models import SocialAccount

    provider = (provider or '').strip()
    uid = (uid or '').strip()
    if not provider or not uid:
        raise ValidationError('provider 与 uid 不能为空')

    existing = SocialAccount.objects.filter(provider=provider, uid=uid).first()
    if existing is None:
        raise NotFoundError('该第三方账号尚未连接，无法绑定')
    if existing.user_id != user.id:
        raise InvalidValueError('该第三方账号已绑定其他账号，请先解绑')

    existing.user = user
    existing.save()
    return {'provider': provider, 'uid': uid}


def unbind_third_party(user, *, provider: str = '', uid: str = '') -> dict:
    from allauth.socialaccount.models import SocialAccount

    provider = (provider or '').strip()
    uid = (uid or '').strip()
    if not provider or not uid:
        raise ValidationError('provider 与 uid 不能为空')

    social_accounts = SocialAccount.objects.filter(user=user)
    if len(social_accounts) <= 1:
        raise PreconditionError('当前账号只有一个第三方账号，不可解绑')

    target = social_accounts.filter(provider=provider, uid=uid).first()
    if target is None:
        raise NotFoundError('该第三方账号未绑定，无法解绑')
    target.delete()
    return {'provider': provider, 'uid': uid}


# =============================================================================
# 匿名会话（旧 UUID/token 通道）
# =============================================================================
def create_session() -> dict:
    from CottonOGD.common.auth import create_session as _create

    session_uuid, token = _create()
    return {'uuid': session_uuid, 'token': token}


def destroy_session(request) -> dict:
    token = extract_token(request) or (request.data.get('token')
                                       if hasattr(request, 'data') else None)
    if token:
        revoke_token(token)
    session_uuid = (request.data.get('uuid')
                    if hasattr(request, 'data') else None) or request.headers.get('uuid')
    if session_uuid:
        from CottonOGD.common.auth import session_delete_entry

        session_delete_entry(session_uuid)
    return {'logged_out': True}


__all__ = [
    'COOKIE_NAME', 'LOGIN_LOCK_FAIL_LIMIT', 'RESUBMIT_EMAIL_COOLDOWN_SECONDS',
    'check_password_strength', 'user_dict', 'register', 'verify_email',
    'login', 'refresh_access_token', 'obtain_token', 'resend_verification',
    'forgot_password', 'reset_password', 'current_user', 'delete_account',
    'change_password', 'set_password', 'account_methods',
    'bind_third_party', 'unbind_third_party', 'create_session',
    'destroy_session',
]
