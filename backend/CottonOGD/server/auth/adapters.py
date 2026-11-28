"""
allauth 适配器（账号 + 第三方登录）。

AccountAdapter：
- 覆写 render_mail：为验证/重置邮件补充 HTML 正文（含项目名、操作按钮、有效期说明），
  同时在文本上下文中注入 project_name / validity_hours，普通文本邮件同样包含项目名。

ThirdPartySocialAccountAdapter（ORCID / Google）：
1. 第三方登录时，若该第三方账号（provider + uid）已连接到某个本地账号，
   直接关联到该账号（social_account.user = 已有用户），不再报错/走新注册；
2. 新账号自动创建（username 取 provider + uid 前缀或邮箱前缀）；
3. 第三方登录成功后由本项目回调视图签发 SimpleJWT token。

所有配置走环境变量（settings），不硬编码。
"""
from __future__ import annotations

from typing import Any

from django.conf import settings
from django.template import TemplateDoesNotExist
from django.template.loader import get_template, render_to_string

from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter

# 邮件有效期说明（小时）：邮箱验证链接 3 天、密码重置链接 30 分钟
_EMAIL_VALIDITY = {
    'account/email/email_confirmation_signup': ('邮箱验证', 72),
    'account/email/email_confirmation': ('邮箱验证', 72),
    'account/email/password_reset_key': ('密码重置', 0.5),
}

# 邮件内链接的对外前缀：生产环境 nginx 只反代 /CottonOGD_api/ 到 Django，
# allauth 的 /confirm-email/、/password/reset/key/ 直接放根路径会被 SPA 静态兜底
# 吞掉（返回 index.html）。因此邮件链接统一指向 /CottonOGD_api/accounts/ 下的
# 同一套 allauth 路由（mysite/urls.py 中已重复挂载 include('allauth.urls')）。
PUBLIC_ACCOUNTS_PREFIX = '/CottonOGD_api/accounts/'

# 使用中文模板的国内邮箱域名（及所有 .cn 域名）
_CHINESE_MAIL_DOMAINS = {
    'qq.com', 'foxmail.com', 'vip.qq.com', '163.com', '126.com', 'yeah.net',
    '139.com', '189.cn', 'sina.com', 'sina.cn', 'sohu.com', 'aliyun.com',
    '88.com', '263.net', '21cn.com', 'tom.com', 'wo.cn', 'china.com',
}
# 使用英文模板的国外邮箱域名；其余未知域名默认中文
_ENGLISH_MAIL_DOMAINS = {
    'gmail.com', 'googlemail.com', 'outlook.com', 'hotmail.com', 'live.com',
    'msn.com', 'icloud.com', 'me.com', 'mac.com', 'yahoo.com', 'ymail.com',
    'aol.com', 'protonmail.com', 'proton.me', 'gmx.com', 'gmx.net',
    'mail.com', 'zoho.com', 'yandex.com', 'yandex.ru', 'fastmail.com',
    'tutanota.com', 'hey.com',
}

# 注册验证与重发验证共用的本地化模板前缀（两者文案一致）
_LOCALIZED_PREFIX_ALIASES = {
    'account/email/email_confirmation_signup': 'account/email/email_confirmation',
}


def mail_language(email) -> str:
    """按收件邮箱域名选择邮件语言：国外邮箱用英文，其余（含国内邮箱/.cn）用中文。"""
    if isinstance(email, (list, tuple)):
        email = email[0] if email else ''
    domain = str(email or '').rsplit('@', 1)[-1].strip().lower()
    if domain in _ENGLISH_MAIL_DOMAINS:
        return 'en'
    # 国内邮箱与未知域名统一中文（含 .cn / 企业邮箱）
    return 'zh'


def _template_exists(name: str) -> bool:
    try:
        get_template(name)
        return True
    except TemplateDoesNotExist:
        return False


class OGDAccountAdapter(DefaultAccountAdapter):
    """账号适配器：按收件邮箱语言渲染中/英双套模板，HTML 邮件含项目名、按钮与有效期。"""

    def render_mail(self, template_prefix, email, context, headers=None):
        # 注入项目名与有效期说明（文本模板中同样可用）
        label, validity_hours = _EMAIL_VALIDITY.get(template_prefix, ('账号邮件', 24))
        context = dict(context)
        context.setdefault('project_name', getattr(settings, 'PROJECT_NAME', 'CottonOGD'))
        context.setdefault('email_kind', label)
        context.setdefault('validity_hours', validity_hours)

        # 按收件邮箱选择本地化模板；缺失时回退 allauth 默认模板
        lang = mail_language(email)
        localized_base = _LOCALIZED_PREFIX_ALIASES.get(template_prefix, template_prefix)
        localized_prefix = '%s_%s' % (localized_base, lang)
        if _template_exists('%s_subject.txt' % localized_prefix) and (
            _template_exists('%s_message.txt' % localized_prefix)
            or _template_exists('%s_message.html' % localized_prefix)
        ):
            template_prefix = localized_prefix

        msg = super().render_mail(template_prefix, email, context, headers)
        # 兜底：模板只有 HTML 正文时补 HTML alternative。
        # 注意 TEMPLATE_EXTENSION 默认 html，super() 已经带上 HTML，不能重复 attach——
        # 重复的 text/html 片段会让部分邮箱网关把一封邮件投递两次或显示为异常结构。
        if not any(
            content_type == 'text/html'
            for _, content_type in getattr(msg, 'alternatives', [])
        ):
            try:
                html = render_to_string(f'{template_prefix}_message.html', context)
                msg.attach_alternative(html, 'text/html')
            except Exception:
                pass
        return msg

    def get_email_confirmation_url(self, request, emailconfirmation):
        """邮箱验证链接：走 nginx 反代的 /CottonOGD_api/accounts/ 前缀。"""
        path = '%sconfirm-email/%s/' % (PUBLIC_ACCOUNTS_PREFIX, emailconfirmation.key)
        return request.build_absolute_uri(path) if request is not None else path

    def get_email_verification_redirect_url(self, email_address):
        """邮箱验证完成后的跳转地址：前端登录页（nginx 只反代 /CottonOGD_api/，
        allauth 默认的 /accounts/login/ 会被 SPA 静态兜底）。"""
        return '/login?verified=1'

    def get_reset_password_from_key_url(self, key):
        """密码重置链接：key 形如 ``{uidb36}-{token}``，同样走反代前缀。"""
        path = '%spassword/reset/key/%s/' % (PUBLIC_ACCOUNTS_PREFIX, key)
        request = getattr(self, 'request', None)
        return request.build_absolute_uri(path) if request is not None else path



class ThirdPartySocialAccountAdapter(DefaultSocialAccountAdapter):
    """第三方（ORCID / Google）登录适配器：自动关联已有账号 / 自动建新账号。"""

    def _get_existing_user_by_social(self, request: Any, sociallogin: Any) -> object | None:
        """查找已连接到该第三方账号的本地用户；未连接则返回 None。"""
        try:
            from allauth.socialaccount.models import SocialAccount

            account = SocialAccount.objects.get(
                provider=sociallogin.account.provider, uid=sociallogin.account.uid
            )
        except SocialAccount.DoesNotExist:
            return None
        return account.user

    def new_user(self, request: Any, sociallogin: Any):
        """第三方登录时自动创建新用户：username 取 provider+uid 前缀（避免与邮箱前缀重复冲突）。"""
        from allauth.account.utils import user_username
        from django.contrib.auth import get_user_model

        user = get_user_model()()
        # username 兜底：provider+uid 前缀，保证唯一且可读
        prefix = f"{sociallogin.account.provider}_{sociallogin.account.uid}"
        user_username(user, prefix)
        return user

    def populate_user(self, request: Any, sociallogin: Any, data):
        """填充用户字段；第三方未返回 email 时用邮箱登录方式兜底（可选）。"""
        from allauth.socialaccount.adapter import DefaultSocialAccountAdapter as _DefaultAdapter

        # 复用默认填充逻辑，再补 username 前缀兜底
        user = sociallogin.user
        _DefaultAdapter.populate_user(self, request, sociallogin, data)
        # 确保 username 已设置（默认 populate 会按 uid 生成兜底值）
        user_username_safe = getattr(user, "username", "") or f"{sociallogin.account.provider}_{sociallogin.account.uid}"
        # 仅在 username 为空时补默认值，避免覆盖已生成的合法用户名
        if not user.username:
            from allauth.account.utils import user_username

            user_username(user, user_username_safe)
        return user
