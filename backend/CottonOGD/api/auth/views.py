"""auth 域 v1 接口：注册/登录/会话/密码/第三方绑定。

公开端点关闭 DRF 认证类，避免旧前端残留的无效 Bearer 在参数校验前被拦；
受保护端点用 @require_user（统一 40101 信封）。
"""
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.permissions import AllowAny

from CottonOGD.common.auth import require_user
from CottonOGD.common.response import ok, v1_api
from CottonOGD.server.auth import service


def _data(request):
    return request.data if request.method == 'POST' else request.query_params


def _public(view):
    """公开端点：忽略无效/过期 Bearer。"""
    view = v1_api(view)
    view = authentication_classes([])(view)
    return api_view(['POST'])(view)


@_public
def register(request):
    """POST /v1/auth/register/"""
    data = _data(request)
    return ok(service.register(
        email=data.get('email'), username=data.get('username'),
        password=data.get('password'),
        confirm_password=data.get('confirm_password'), request=request),
        message='注册成功，请查收验证邮件完成邮箱验证')


@_public
def verify_email(request):
    """POST /v1/auth/verify-email/"""
    return ok(service.verify_email(_data(request).get('key'), request=request),
              message='邮箱验证成功，现在可以正常登录使用')


@_public
def login(request):
    """POST /v1/auth/login/ — 邮箱或用户名 + 密码 -> JWT。"""
    data = _data(request)
    return ok(service.login(email=data.get('email'),
                            username=data.get('username'),
                            password=data.get('password'), request=request),
              message='登录成功')


@_public
def refresh(request):
    """POST /v1/auth/refresh/"""
    return ok(service.refresh_access_token(_data(request).get('refresh')),
              message='刷新成功')


@_public
def token(request):
    """POST /v1/auth/token/ — SimpleJWT 兼容签发端点。"""
    data = _data(request)
    return ok(service.obtain_token(username=data.get('username', ''),
                                   email=data.get('email', ''),
                                   password=data.get('password', ''),
                                   request=request),
              message='登录成功')


@_public
def token_refresh(request):
    """POST /v1/auth/token/refresh/"""
    return ok(service.refresh_access_token(_data(request).get('refresh')),
              message='刷新成功')


@_public
def resend_verification(request):
    """POST /v1/auth/resend-verification/"""
    return ok(service.resend_verification(_data(request).get('email'),
                                          request=request),
              message='邮箱验证邮件已重新发送')


@_public
def forgot_password(request):
    """POST /v1/auth/forgot-password/"""
    return ok(service.forgot_password(_data(request).get('email'),
                                      request=request),
              message='密码重置邮件已发送，请按邮件中的链接重置密码')


@_public
def reset_password(request):
    """POST /v1/auth/reset-password/"""
    data = _data(request)
    return ok(service.reset_password(uidb36=data.get('uidb36'),
                                     key=data.get('key'),
                                     new_password=data.get('new_password'),
                                     request=request),
              message='密码已重置，请使用新密码登录')


@api_view(['POST', 'DELETE'])
@v1_api
def session(request):
    """POST /v1/auth/session/ 创建匿名会话；DELETE 注销并清 cookie。"""
    if request.method == 'DELETE':
        response = ok(service.destroy_session(request), message='已退出登录')
        response.delete_cookie(service.COOKIE_NAME)
        return response

    data = service.create_session()
    response = ok(data, message='会话已创建')
    response.set_cookie(
        service.COOKIE_NAME, data['token'],
        max_age=60 * 60 * 24 * 7, httponly=True, samesite='Lax',
        secure=request.is_secure())
    return response


@api_view(['GET', 'DELETE'])
@v1_api
@require_user
def me(request):
    """GET /v1/auth/me/ 当前用户；DELETE 注销账号。"""
    user = request.principal.user
    if request.method == 'DELETE':
        return ok(service.delete_account(user, request=request),
                  message='账号已注销')
    return ok(service.current_user(user), message='当前用户信息获取成功')


@api_view(['POST'])
@v1_api
@require_user
def change_password(request):
    """POST /v1/auth/password/change/"""
    return ok(service.change_password(
        request.principal.user,
        _data(request).get('new_password'), request=request),
        message='密码修改成功')


@api_view(['POST'])
@v1_api
@require_user
def set_password(request):
    """POST /v1/auth/set-password/"""
    return ok(service.set_password(
        request.principal.user,
        _data(request).get('new_password'), request=request),
        message='密码设置成功，现在可以使用邮箱/用户名密码登录')


@api_view(['GET'])
@v1_api
@require_user
def methods(request):
    """GET /v1/auth/methods/"""
    return ok(service.account_methods(), message='账号绑定方法列表获取成功')


@api_view(['POST'])
@v1_api
@require_user
def bind_third_party(request):
    """POST /v1/auth/bind-third-party/"""
    data = _data(request)
    return ok(service.bind_third_party(
        request.principal.user, provider=data.get('provider'),
        uid=data.get('uid')), message='第三方账号绑定成功')


@api_view(['POST'])
@v1_api
@require_user
def unbind_third_party(request):
    """POST /v1/auth/unbind-third-party/"""
    data = _data(request)
    return ok(service.unbind_third_party(
        request.principal.user, provider=data.get('provider'),
        uid=data.get('uid')), message='第三方账号解绑成功')
