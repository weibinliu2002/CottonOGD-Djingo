"""allauth 邮箱确认信号：验证邮件链接完成确认后激活用户。"""
from __future__ import annotations

from allauth.account.signals import email_confirmed
from django.dispatch import receiver


@receiver(email_confirmed, dispatch_uid='cottonogd_activate_user_on_email_confirmed')
def activate_user_on_email_confirmed(sender, request, email_address, **kwargs) -> None:
    """邮箱确认成功后激活账号（仅处理未激活的用户，避免多余写库）。"""
    user = getattr(email_address, 'user', None)
    if user is not None and not user.is_active:
        user.is_active = True
        user.save(update_fields=['is_active'])
