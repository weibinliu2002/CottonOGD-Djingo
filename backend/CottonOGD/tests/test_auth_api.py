"""统一登录/注册/第三方绑定 API 测试（SQLite 内存库，DJANGO_SETTINGS_MODULE=mysite.test_settings）。

覆盖：
- 注册（参数校验、密码强度、邮箱/用户名唯一性、创建 is_active=False 用户、发送验证邮件）
- 邮箱验证（key 有效 → email_verified=true；key 无效 → 400）
- 登录（成功返回 SimpleJWT access/refresh + user；密码错误 401；未验证邮箱 403；登录失败 5 次后第 6 次锁定 403）
- refresh（有效/无效 token）
- 重发验证邮件（60 秒冷却）
- 密码重置（参数校验、token 无效 400、成功重置）
- me（未登录 401、登录后返回用户信息与绑定第三方账号）
- 账号绑定方法列表、第三方绑定/解绑（最后一个不可解绑、非本人绑定拒绝）

测试密码使用普通测试字符串（非真实凭据、非 {{SECRET_...}} 占位符——占位符会在运行前被替换为真实凭据，
破坏测试预期）；邮件发送使用 locmem 后端（EMAIL_BACKEND 覆盖），不依赖真实 SMTP。
"""
import os
import re
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient
from allauth.socialaccount.models import SocialAccount  # 第三方绑定测试用模型

from CottonOGD.models import FileRecord  # noqa: F401  确保应用状态一致
from CottonOGD.server.auth.service import LOGIN_LOCK_FAIL_LIMIT

V1 = '/CottonOGD_api/api/v1'
AUTH = f'{V1}/auth'

# 测试用密码（测试数据；拼接固定后缀保证满足强度规则：≥8 位、含字母和数字，
# 不依赖 {{SECRET_...}} 占位符替换后的具体内容）
_TEST_PASSWORD = 'TestPassword123OgD2026'
_TEST_WRONG_PASSWORD = 'wrongPass99OgD2026'  # 登录失败用：与注册密码不同
_TEST_RESET_PASSWORD = 'NewTestPass123OgD2026'  # 重置密码后登录用

_DEFAULT_TMP = tempfile.mkdtemp(prefix='fm-auth-test-')


@override_settings(
    # 测试不发送真实邮件：使用 locmem 后端；验证邮件采用默认激活链接形式（含确认 key），
    # 便于测试从 outbox 提取 key 完成验证
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    # 登录失败计数/重发冷却使用 locmem 缓存，避免污染/依赖真实 Redis（计数跨测试残留）
    CACHES={
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'auth-api-test',
        },
    },
)
class AuthAPIFieldTest(SimpleTestCase):
    """登录注册 API 字段级/接口级测试。"""

    databases = '__all__'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        os.environ['FILE_STORAGE_ROOT'] = _DEFAULT_TMP

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(_DEFAULT_TMP, ignore_errors=True)

    # ---------- 注册 ----------
    def test_register_success_and_send_verification_mail(self):
        client = APIClient()
        resp = client.post(
            f'{AUTH}/register/',
            {'email': 'user1@example.com', 'username': 'user1',
             'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
            format='json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()['data']
        self.assertEqual(data['email'], 'user1@example.com')
        self.assertFalse(data['email_verified'])
        self.assertEqual(data['user']['username'], 'user1')
        # 注册后发送验证邮件（locmem 后端，outbox 可见）：
        # 收件人为注册邮箱；正文含确认链接；HTML 附件含项目名/按钮/有效期说明
        from django.core import mail

        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn('user1@example.com', msg.to)
        self.assertIn('/confirm-email/', msg.body)  # 正文含确认链接
        # 生产 nginx 只反代 /CottonOGD_api/：邮件链接必须走该前缀，且 Django 能直接服务
        self.assertIn('/CottonOGD_api/accounts/confirm-email/', msg.body)
        confirm_key = re.search(r'/CottonOGD_api/accounts/confirm-email/([A-Za-z0-9]+)/',
                                msg.body).group(1)
        # 确认记录必须带 sent 时间戳（allauth 确认页按 sent 判断过期），
        # 否则点击邮件链接会显示「链接已过期或无效」
        from allauth.account.models import EmailConfirmation

        confirmation = EmailConfirmation.objects.get(key=confirm_key)
        self.assertIsNotNone(confirmation.sent)
        self.assertIn(confirmation, EmailConfirmation.objects.all_valid())
        # 点击邮件链接（GET）直接完成验证，并跳转前端登录页
        confirm_resp = client.get('/CottonOGD_api/accounts/confirm-email/%s/' % confirm_key)
        self.assertEqual(confirm_resp.status_code, 302)
        self.assertIn('/login?verified=1', confirm_resp['Location'])
        self.assertTrue(
            get_user_model().objects.get(email='user1@example.com').is_active
        )
        # HTML 版本（attach_alternative 附件）：含项目名、操作按钮、有效期说明
        self.assertTrue(msg.alternatives)
        html_content, html_type = msg.alternatives[0]
        self.assertEqual(html_type, 'text/html')
        self.assertIn('CottonOGD', html_content)  # HTML 邮件含项目名
        self.assertIn('立即验证', html_content)  # HTML 邮件含操作按钮
        self.assertIn('有效', html_content)  # HTML 邮件含有效期说明

    def test_verification_mail_language_follows_recipient_domain(self):
        """国内邮箱（163/QQ 等）发中文，国外邮箱（Gmail/iCloud 等）发英文；每封邮件只有一个 HTML 片段。"""
        from django.core import mail

        client = APIClient()

        def register(email, username):
            resp = client.post(
                f'{AUTH}/register/',
                {'email': email, 'username': username,
                 'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
                format='json',
            )
            self.assertEqual(resp.status_code, 200)
            return mail.outbox[-1]

        # 国内邮箱 → 中文模板
        msg = register('zh_user@163.com', 'zhuser')
        self.assertEqual(len(msg.alternatives), 1)  # 不重复 attach text/html
        self.assertIn('请验证您的邮箱地址', msg.subject)
        self.assertIn('立即验证', msg.alternatives[0][0])
        self.assertIn('请点击下方链接完成验证', msg.body)

        # 国外邮箱 → 英文模板
        msg = register('en_user@gmail.com', 'enuser')
        self.assertEqual(len(msg.alternatives), 1)
        self.assertIn('Please verify your email address', msg.subject)
        self.assertIn('Verify Email', msg.alternatives[0][0])
        self.assertIn('valid for 72 hours', msg.body)

    def test_register_password_strength_error(self):
        client = APIClient()
        resp = client.post(
            f'{AUTH}/register/',
            {'email': 'a@example.com', 'username': 'a',
             'password': 'abc', 'confirm_password': 'abc'},
            format='json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 40002)

    def test_register_password_missing_digit_error(self):
        client = APIClient()
        resp = client.post(
            f'{AUTH}/register/',
            {'email': 'a@example.com', 'username': 'a',
             'password': 'abc123', 'confirm_password': 'abc123'},
            format='json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 40002)

    def test_register_duplicate_email_409(self):
        client = APIClient()
        self.assertEqual(
            client.post(f'{AUTH}/register/',
                        {'email': 'dup@example.com', 'username': 'dup',
                         'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
                        format='json').status_code, 200)
        resp = client.post(
            f'{AUTH}/register/',
            {'email': 'dup@example.com', 'username': 'dup2',
             'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
            format='json',
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()['code'], 40901)

    # ---------- 邮箱验证 ----------
    def test_verify_email_success(self):
        client = APIClient()
        self.assertEqual(
            client.post(f'{AUTH}/register/',
                        {'email': 'v@example.com', 'username': 'v',
                         'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
                        format='json').status_code, 200)
        from django.core import mail

        key = None
        for item in mail.outbox:
            # 验证邮件为默认激活链接形式，key 位于 URL 路径中
            match = re.search(r'/confirm-email/([A-Za-z0-9]+)/', item.body)
            if match:
                key = match.group(1)
                break
        self.assertIsNotNone(key)
        resp = client.post(f'{AUTH}/verify-email/', {'key': key}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['data']['email_verified'])

    def test_verify_email_invalid_key_400(self):
        client = APIClient()
        resp = client.post(f'{AUTH}/verify-email/', {'key': 'invalid_key'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 40002)

    # ---------- 登录 ----------
    def _register_and_verify(self, client, email, username):
        """注册 + 完成邮箱验证（从 locmem outbox 提取 key），返回注册响应 data。"""
        self.assertEqual(
            client.post(f'{AUTH}/register/',
                        {'email': email, 'username': username,
                         'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
                        format='json').status_code, 200)
        from django.core import mail
        import re as _re

        key = None
        # 取发给该邮箱的最新一封验证邮件（outbox 里可能还有其它测试账号的邮件）
        for item in reversed(mail.outbox):
            if email not in item.to:
                continue
            match = _re.search(r'/confirm-email/([A-Za-z0-9]+)/', item.body)
            if match:
                key = match.group(1)
                break
        self.assertIsNotNone(key)
        resp = client.post(f'{AUTH}/verify-email/', {'key': key}, format='json')
        self.assertEqual(resp.status_code, 200)
        return resp.json()['data']

    def test_login_success(self):
        client = APIClient()
        self._register_and_verify(client, 'l@example.com', 'l')
        resp = client.post(f'{AUTH}/login/',
                            {'email': 'l@example.com', 'password': _TEST_PASSWORD},
                            format='json')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()['data']
        self.assertTrue(data['access'])
        self.assertTrue(data['refresh'])
        self.assertTrue(data['user']['email_verified'])  # 验证邮箱后才可登录
        # 签发 token 可被 SimpleJWT 解析
        from rest_framework_simplejwt.tokens import RefreshToken

        token = RefreshToken(data['refresh'])
        self.assertEqual(str(token['user_id']), str(data['user']['id']))

    def test_login_unverified_email_403(self):
        """未验证邮箱（is_active=False）不可登录：403 + 中文提示。"""
        client = APIClient()
        self.assertEqual(
            client.post(f'{AUTH}/register/',
                        {'email': 'uv@example.com', 'username': 'uv',
                         'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
                        format='json').status_code, 200)
        resp = client.post(f'{AUTH}/login/',
                            {'email': 'uv@example.com', 'password': _TEST_PASSWORD},
                            format='json')
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 40301)
        self.assertIn('验证', resp.json()['message'])

    def test_login_wrong_password_401(self):
        client = APIClient()
        self._register_and_verify(client, 'w@example.com', 'w')
        resp = client.post(f'{AUTH}/login/',
                            {'email': 'w@example.com', 'password': _TEST_WRONG_PASSWORD},
                            format='json')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)

    def test_login_lock_after_five_failures(self):
        """allauth 内置 login_failed 限流：5 次失败后第 6 次请求拒绝（403 account_locked）。"""
        client = APIClient()
        self._register_and_verify(client, 'lock@example.com', 'lock')
        for _ in range(LOGIN_LOCK_FAIL_LIMIT):
            resp = client.post(f'{AUTH}/login/',
                               {'email': 'lock@example.com', 'password': _TEST_WRONG_PASSWORD},
                               format='json')
            self.assertEqual(resp.status_code, 401)
        resp = client.post(f'{AUTH}/login/',
                           {'email': 'lock@example.com', 'password': _TEST_WRONG_PASSWORD},
                           format='json')
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 40302)

    # ---------- refresh ----------
    def test_refresh_token(self):
        client = APIClient()
        self._register_and_verify(client, 'r@example.com', 'r')
        login_resp = client.post(f'{AUTH}/login/',
                                  {'email': 'r@example.com', 'password': _TEST_PASSWORD},
                                  format='json').json()['data']
        resp = client.post(f'{AUTH}/refresh/', {'refresh': login_resp['refresh']},
                           format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['data']['access'])

    def test_refresh_invalid_token_401(self):
        client = APIClient()
        resp = client.post(f'{AUTH}/refresh/', {'refresh': 'invalid_token'}, format='json')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)

    # ---------- 重发验证邮件 ----------
    def test_resend_verification_cooldown(self):
        client = APIClient()
        self.assertEqual(
            client.post(f'{AUTH}/register/',
                        {'email': 's@example.com', 'username': 's',
                         'password': _TEST_PASSWORD, 'confirm_password': _TEST_PASSWORD},
                        format='json').status_code, 200)
        from django.core import mail

        self.assertEqual(len(mail.outbox), 1)  # 注册只发一封
        # 注册与重发共用 60 秒冷却：注册后立即重发被拦下（不会重复发信）
        resp = client.post(f'{AUTH}/resend-verification/', {'email': 's@example.com'},
                           format='json')
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.json()['code'], 42901)
        self.assertEqual(len(mail.outbox), 1)
        # 冷却结束后首次重发成功，之后再次重发仍被冷却拦下
        from django.core.cache import cache

        cache.delete('resubmit_verification:s@example.com')
        resp = client.post(f'{AUTH}/resend-verification/', {'email': 's@example.com'},
                           format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 2)
        resp = client.post(f'{AUTH}/resend-verification/', {'email': 's@example.com'},
                           format='json')
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.json()['code'], 42901)

    def test_resend_verification_unknown_email_404(self):
        client = APIClient()
        resp = client.post(f'{AUTH}/resend-verification/', {'email': 'nobody@example.com'},
                           format='json')
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()['code'], 40401)

    # ---------- 密码重置 ----------
    def test_forgot_password_and_reset(self):
        client = APIClient()
        # 注册 + 验证邮箱（未验证邮箱的用户无法登录，重置密码后登录同样要求已验证）
        self._register_and_verify(client, 'fp@example.com', 'fp')
        # 未注册邮箱：防枚举，返回与「请求过于频繁」一致的系统级错误
        resp = client.post(f'{AUTH}/forgot-password/', {'email': 'nobody@example.com'},
                           format='json')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)
        resp = client.post(f'{AUTH}/forgot-password/', {'email': 'fp@example.com'},
                           format='json')
        self.assertEqual(resp.status_code, 200)
        # 从 outbox 取重置邮件链接（/CottonOGD_api/accounts/password/reset/key/{uidb36}-{key}/）
        from django.core import mail

        reset_link = None
        for item in mail.outbox:
            match = re.search(r'/password/reset/key/([A-Za-z0-9\-]+)/', item.body)
            if not match:
                continue
            # 重置邮件链接必须走 nginx 反代的 /CottonOGD_api/ 前缀
            self.assertIn('/CottonOGD_api/accounts/password/reset/key/', item.body)
            reset_link = match.group(1)
            break
        self.assertIsNotNone(reset_link)
        uidb36, reset_key = reset_link.split('-', 1)
        resp = client.post(f'{AUTH}/reset-password/',
                            {'uidb36': uidb36, 'key': reset_key, 'new_password': _TEST_RESET_PASSWORD},
                            format='json')
        self.assertEqual(resp.status_code, 200)
        resp = client.post(f'{AUTH}/login/',
                            {'email': 'fp@example.com', 'password': _TEST_RESET_PASSWORD},
                            format='json')
        self.assertEqual(resp.status_code, 200)

    def test_reset_password_invalid_key_400(self):
        client = APIClient()
        resp = client.post(f'{AUTH}/reset-password/',
                            {'uidb36': 'x', 'key': 'bad_key', 'new_password': _TEST_RESET_PASSWORD},
                            format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 40002)

    # ---------- 当前用户 / 绑定 ----------
    def test_me(self):
        client = APIClient()
        self._register_and_verify(client, 'm@example.com', 'm')
        resp = client.get(f'{AUTH}/me/', HTTP_AUTHORIZATION='Bearer ' + 'fake')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)  # 统一 JSON 错误，而非 token_not_valid
        resp = client.post(f'{AUTH}/login/',
                            {'email': 'm@example.com', 'password': _TEST_PASSWORD},
                            format='json').json()['data']
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + resp['access'])
        resp = client.get(f'{AUTH}/me/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()['data']
        self.assertEqual(data['username'], 'm')
        self.assertEqual(data['bound_third_party_accounts'], [])

    def test_delete_me(self):
        """DELETE /auth/me/：需登录、无请求体、注销后用户及关联邮箱记录级联删除。"""
        from allauth.account.models import EmailAddress

        client = APIClient()
        data = self._register_and_login(client, 'del@example.com', 'del')
        uid = data['user']['id']

        # 未登录：统一 JSON 401（不是 DRF 英文 detail）
        resp = APIClient().delete(f'{AUTH}/me/')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)

        # 已登录：无需请求体，返回 deleted
        self.assertTrue(get_user_model().objects.filter(pk=uid).exists())
        self.assertTrue(EmailAddress.objects.filter(user_id=uid).exists())
        resp = client.delete(f'{AUTH}/me/')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['data']['deleted'])
        self.assertFalse(get_user_model().objects.filter(pk=uid).exists())
        self.assertFalse(EmailAddress.objects.filter(user_id=uid).exists())

        # 注销后同一 token 再访问：401 统一 JSON
        resp = client.get(f'{AUTH}/me/')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)

    def test_methods_list(self):
        client = APIClient()
        # 文档约定：未登录访问 methods 返回 401 JSON
        resp = client.get(f'{AUTH}/methods/')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)
        self._register_and_verify(client, 'm2@example.com', 'm2')
        # 登录接口返回的 JWT 需显式带上（APIClient 不会自动继承）
        login_data = client.post(f'{AUTH}/login/',
                                 {'email': 'm2@example.com', 'password': _TEST_PASSWORD},
                                 format='json').json()['data']
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + login_data['access'])
        resp = client.get(f'{AUTH}/methods/')
        self.assertEqual(resp.status_code, 200)
        types = [m['type'] for m in resp.json()['data']['methods']]
        self.assertIn('email', types)
        self.assertIn('username', types)
        self.assertIn('oauth', types)

    def test_login_and_me_return_role(self):
        """普通用户 role=user；后端生成的管理员（is_staff）role=admin。"""
        client = APIClient()
        data = self._register_and_login(client, 'role@example.com', 'role')
        self.assertEqual(data['user']['role'], 'user')
        self.assertFalse(data['user']['is_staff'])
        self.assertFalse(data['user']['is_superuser'])
        self.assertEqual(client.get(f'{AUTH}/me/').json()['data']['role'], 'user')

        # 后端生成的管理员账号（不开放管理员注册）：直接标记 is_staff/is_superuser
        user_model = get_user_model()
        user_model.objects.filter(email='role@example.com').update(is_staff=True, is_superuser=True)
        data = client.post(f'{AUTH}/login/',
                           {'email': 'role@example.com', 'password': _TEST_PASSWORD},
                           format='json').json()['data']
        self.assertEqual(data['user']['role'], 'admin')
        self.assertTrue(data['user']['is_staff'])
        self.assertTrue(data['user']['is_superuser'])
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + data['access'])
        me = client.get(f'{AUTH}/me/').json()['data']
        self.assertEqual(me['role'], 'admin')
        self.assertTrue(me['is_staff'])

    def test_legacy_prefix_is_gone(self):
        """旧 ``/api/auth/*`` 与 ``/CottonOGD_api/api/auth/*`` 已删除。"""
        client = APIClient()
        for path in ('/api/auth/register/', '/CottonOGD_api/api/auth/register/'):
            # 不再命中 auth 视图，落到 SPA catch-all（仅 GET），POST 返回 405
            resp = client.post(path, {}, format='json')
            self.assertEqual(resp.status_code, 405, path)
        # 旧 GET 端点返回 SPA HTML，而不是 JSON 错误信封
        resp = client.get('/api/auth/methods/')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('application/json', resp['Content-Type'])

    def test_public_endpoints_ignore_stale_bearer(self):
        """旧前端 localStorage 里的 UUID token 会作为 Bearer 发送。

        公开接口（注册/登录/刷新/找回密码等）不能被 JWTAuthentication 提前拦成
        401 "Given token not valid for any token type"，必须照常做参数校验。
        """
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer legacy-uuid-not-a-jwt')
        for path in (
            f'{AUTH}/register/',
            f'{AUTH}/login/',
            f'{AUTH}/verify-email/',
            f'{AUTH}/refresh/',
            f'{AUTH}/resend-verification/',
            f'{AUTH}/forgot-password/',
            f'{AUTH}/reset-password/',
        ):
            resp = client.post(path, {}, format='json')
            self.assertEqual(resp.status_code, 400, path)
            self.assertEqual(resp.json()['code'], 40001, path)
        # 受保护接口：旧 token 按匿名处理，返回项目统一的 401 JSON（非 token_not_valid）
        resp = client.get(f'{AUTH}/methods/')
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()['code'], 40101)

    def _register_and_login(self, client, email, username):
        """注册 + 验证邮箱 + 登录，返回 data（access/refresh/user）。"""
        self._register_and_verify(client, email, username)
        resp = client.post(f'{AUTH}/login/',
                           {'email': email, 'password': _TEST_PASSWORD},
                           format='json').json()['data']
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + resp['access'])
        return resp

    def test_bind_and_unbind_third_party(self):
        client = APIClient()
        self._register_and_login(client, 'b@example.com', 'b')
        # 未绑定的第三方账号：绑定 404
        resp = client.post(f'{AUTH}/bind-third-party/',
                            {'provider': 'orcid', 'uid': '12345'}, format='json')
        self.assertEqual(resp.status_code, 404)
        # 构建一个 SocialAccount（模拟第三方已连接）
        sa = SocialAccount(provider='orcid', uid='12345', user_id=get_user_model().objects.get(email='b@example.com').id)
        sa.save()
        resp = client.post(f'{AUTH}/bind-third-party/',
                            {'provider': 'orcid', 'uid': '12345'}, format='json')
        self.assertEqual(resp.status_code, 200)
        # 第二个第三方账号绑定成功后，解绑一个
        sa2 = SocialAccount(provider='google', uid='67890', user_id=get_user_model().objects.get(email='b@example.com').id)
        sa2.save()
        resp = client.post(f'{AUTH}/unbind-third-party/',
                            {'provider': 'orcid', 'uid': '12345'}, format='json')
        self.assertEqual(resp.status_code, 200)
        # 最后一个第三方账号不可解绑
        resp = client.post(f'{AUTH}/unbind-third-party/',
                            {'provider': 'google', 'uid': '67890'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 40003)

    def test_bind_third_party_not_owner(self):
        client_a = APIClient()
        self._register_and_login(client_a, 'a@example.com', 'a')
        client_b = APIClient()
        self._register_and_login(client_b, 'b2@example.com', 'b2')
        # 用 SocialAccount 模拟第三方账号已连接用户 A
        sa = SocialAccount(provider='orcid', uid='111', user_id=get_user_model().objects.get(email='a@example.com').id)
        sa.save()
        resp = client_b.post(f'{AUTH}/bind-third-party/',
                             {'provider': 'orcid', 'uid': '111'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 40002)
