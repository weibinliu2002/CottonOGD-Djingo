# CottonOGD 登录、注册与第三方登录 API 文档

> **归档说明（2026-12-01）**：文中 `/api/auth/*` 路径已在 v1 重构中迁移为
> `/CottonOGD_api/api/v1/auth/*`（错误响应亦改为统一信封）。
> 当前契约见 `docs/backend/api/auth.md` 与 `docs/backend/api/errors.md`；
> 本文仅保留 OAuth/邮件配置背景，不再作为前端对接依据。


模块说明：统一登录/注册/账号绑定（`/api/auth/*` JSON 接口）+ ORCID/Google 第三方登录（`/accounts/{google,orcid}/login/callback/`）。后端基于 django-allauth（邮箱验证、密码重置、社交账号模型与适配器）+ djangorestframework-simplejwt（签发 JWT）实现，所有凭据（SMTP 授权码、OAuth Client ID/Secret）仅通过环境变量配置（见 `backend/.env.example`），不硬编码、不下发给前端。

> **对外路径（部署约定）**：GossypiumOmics 的 nginx 只把 `/CottonOGD_api/`（及 `/admin/`、`/download_genome/`、`/jbrowse/`）反代到 Django，其余路径由前端 SPA 静态兜底。因此同一套接口**同时挂载在两个前缀**，行为完全一致：
> - `/api/auth/*`（本文档与本地直连的规范路径）
> - `/CottonOGD_api/api/auth/*`（**前端与 nginx 生产环境实际使用的路径**）
>
> 前端一律使用 `/CottonOGD_api/api/auth/*`；未挂载该前缀时请求会落到 SPA fallback（GET 返回 `index.html`，POST 被 Django CSRF 中间件拦成 HTML 403），见 `docs/登录注册前后端联调交接.md`。
>
> **邮件内链接**：验证/重置邮件由后端生成绝对 URL，同样受 nginx 前缀限制。`CottonOGD/server/auth_adapters.py` 的 `PUBLIC_ACCOUNTS_PREFIX` 将其固定为 `/CottonOGD_api/accounts/...`（`mysite/urls.py` 在根路径之外重复挂载了 `allauth.urls`）：
> - 邮箱验证：`/CottonOGD_api/accounts/confirm-email/{key}/`
> - 密码重置：`/CottonOGD_api/accounts/password/reset/key/{uidb36}-{key}/`
>
> 注意：第三方 OAuth 的 `login` 起始页与回调（`/accounts/{provider}/login/...`）仍需 nginx 额外反代 `/accounts/`，或改用 `/CottonOGD_api/accounts/...` 回调地址并在 provider 控制台同步修改 Redirect URI（当前凭据未配置，部署时一并确定）。

> 注意：登录复用 allauth 内置 `LoginForm`（凭据校验与失败限流），并保持 SimpleJWT 默认的 `is_active` 校验。注册后用户 `is_active=False`，**未完成邮箱验证的账号不能登录**（返回 403，提示先验证邮箱）；`verify-email/` 验证成功后会将该用户置为 `is_active=True`。验证/重置邮件使用自定义适配器（`CottonOGD/server/auth_adapters.py` 的 `OGDAccountAdapter`）渲染 HTML 正文（含项目名、操作按钮、有效期说明）。

## 统一响应格式

- 成功：`{"code": 0, "message": "...", "data": {...}}`
- 错误：`{"error": {"code": "...", "message": "..."}}`（中文错误信息）

## 一、统一登录/注册 API（`/api/auth/*`，全部 POST，公开接口 AllowAny）

| 方法 | 路径 | 参数（请求体） | 返回（data 关键字段） | 错误码（HTTP 状态码） |
|------|------|----------------|----------------------|----------------------|
| POST | `/api/auth/register/` | `email`、`username`、`password`、`confirm_password`（密码 ≥8 位且必须同时含字母和数字；邮箱/用户名不重复） | `email`、`email_verified=false`、`user`（id/username/email/email_verified/is_staff/is_superuser/role）；同时通过 SMTP 发送邮箱验证邮件（邮件含项目名、验证按钮、有效期说明，返回的 key 即验证链接 key） | 校验失败：`invalid_param`（400）；邮箱或用户名已存在：`auth_error`（409）；密码强度不满足：`invalid_param`（400） |
| POST | `/api/auth/verify-email/` | `key`（邮箱验证邮件中的链接 key） | `email_verified=true`（验证成功后用户被激活，可正常登录） | key 为空：`invalid_param`（400）；key 无效/已过期：`auth_error`（400）；验证失败：`auth_error`（500） |
| POST | `/api/auth/login/` | `email` 或 `username`（二者只能提供一个）、`password` | `access`、`refresh`（SimpleJWT，access 15 分钟、refresh 7 天）、`user`（id/username/email/email_verified/is_staff/is_superuser/role） | 缺少必填参数或同时提供 email/username：`invalid_param`（400）；凭据错误：`auth_error`（401）；邮箱未验证（`is_active=False`）：`auth_error`（403）；失败 5 次后（按登录标识计数，15 分钟窗口，第 6 次请求起拒绝）：`account_locked`（403） |
| POST | `/api/auth/refresh/` | `refresh`（登录返回的 refresh token） | `access`（新的 access token；开启轮换时同时返回新 `refresh`） | 缺少参数：`invalid_param`（400）；token 无效或过期：`auth_error`（401） |
| POST | `/api/auth/resend-verification/` | `email` | `email` | 邮箱未注册：`not_found`（404）；60 秒内已重发过：`account_locked`（409，提示等待 60 秒后重试） |
| POST | `/api/auth/forgot-password/` | `email` | `email` | email 为空：`invalid_param`（400）；邮箱未注册（防枚举，返回与"未注册"一致的系统级错误）：`auth_error`（400）；密码重置邮件（链接含 30 分钟有效 token）已发送 |
| POST | `/api/auth/reset-password/` | `uidb36`（重置邮件中的账号标识）、`key`（重置链接 token，来自链接 `/password/reset/key/{uidb36}-{key}/`）、`new_password` | `reset=true` | 参数缺失：`invalid_param`（400）；密码强度不满足：`invalid_param`（400）；token 无效/过期：`auth_error`（400） |
| GET | `/api/auth/me/` | 无（需登录，携带 Authorization: Bearer <access>） | id、username、email、email_verified、`is_staff`、`is_superuser`、`role`（`admin`/`user`）、`bound_third_party_accounts`（列表：provider、uid、connected_at（date_joined ISO 时间）） | 未登录：`auth_error`（401） |
| DELETE | `/api/auth/me/` | 无（需登录，无需请求体） | `deleted=true`、`email` | 未登录/无效 token：`auth_error`（401）。注销会删除当前用户；`EmailAddress`、`EmailConfirmation`、`SocialAccount` 级联删除，`FileRecord.owner` 为 `SET_NULL`（个人文件记录保留为无主记录，磁盘文件不自动删除）。前端使用路径：`DELETE /CottonOGD_api/api/auth/me/` |
| POST | `/api/auth/set-password/` | `new_password`（≥8 位含字母数字） | `set=true` | 未登录：`auth_error`（401）；密码强度不满足：`invalid_param`（400） |
| POST | `/api/auth/password/change/` | `new_password` | `changed=true`（同时发送密码变更邮件） | 未登录：`auth_error`（401）；密码强度不满足：`invalid_param`（400） |
| GET | `/api/auth/methods/` | 无（需登录） | `methods`：邮箱登录、用户名登录、ORCID/Google 第三方登录、绑定第三方账号、解绑第三方账号（含 type/label/action/can_bind/can_unbind） | 未登录：`auth_error`（401） |
| POST | `/api/auth/bind-third-party/` | `provider`（orcid/google）、`uid`（第三方账号 uid） | `provider`、`uid` | 未登录：`auth_error`（401）；provider/uid 缺失：`invalid_param`（400）；该第三方账号未连接：`not_found`（404）；已绑定其他账号：`auth_error`（400） |
| POST | `/api/auth/unbind-third-party/` | `provider`、`uid` | `provider`、`uid` | 未登录：`auth_error`（401）；provider/uid 缺失：`invalid_param`（400）；只有一个第三方账号（最后绑定的不可解绑）：`auth_error`（400）；未绑定该账号：`not_found`（404） |

## 二、第三方登录 OAuth 回调（ORCID / Google）

### 1. 前置准备（应用创建步骤）

- **ORCID（orcid.org 生产环境）**：登录 https://orcid.org/developer-tools → 创建 OAuth 应用，填写 Redirect URI（使用本项目注册的回调地址）→ 创建 Client ID 与 Client Secret，把 Client ID/Secret 填入环境变量 `ORCID_CLIENT_ID`、`ORCID_CLIENT_SECRET`。Scope 保持 ORCID 内置默认（仅 `/authenticate`，可选追加 `/read-limited`）。
- **Google（Google Cloud Console）**：登录 https://console.cloud.google.com → APIs & Services → OAuth consent screen → 创建 OAuth 应用 → 配置回调 URL（`https://api.example.com/accounts/google/login/callback/`，需与 `GOOGLE_CALLBACK_URL` 环境变量一致，或通过 `GOOGLE_CALLBACK_URL` 环境变量覆盖）→ 生成 Client ID 与 Client Secret，填入 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`。
- 回调地址与 `SOCIALACCOUNT_PROVIDERS` 中对应 provider 的 `redirect_uris` 保持一致（回调视图在 OAuth 成功后签发 SimpleJWT 并跳转前端 OAuth 回调页）。

### 2. 回调路由与跳转

| 第三方 | 回调地址（后端） | 成功跳转（前端） |
|--------|------------------|------------------|
| ORCID | `https://api.example.com/accounts/orcid/login/callback/` | `https://frontEND.example.com/oauth/callback/?access=<access_token>&refresh=<refresh_token>&next=<next_url>`（前端解析 JWT 后持有登录态） |
| Google | `https://api.example.com/accounts/google/login/callback/` | 同上（access/refresh + next） |

回调处理逻辑：解析 OAuth state → 用授权码换取第三方 access token → 完成第三方登录（创建/更新 `SocialAccount`）→ 签发 SimpleJWT access（15 分钟）+ refresh（7 天，Bearer 认证头）→ 302 跳转前端 OAuth 回调页。回调处理失败时返回统一错误 JSON（`{"error":{"code":"oauth_callback_error", ...}}`，HTTP 400），前端据此提示重试或重新发起第三方登录。

### 3. 账号绑定（第三方登录后）

- `GET /api/auth/methods/` 获取账号绑定方法列表（含第三方登录与绑定/解绑入口）。
- 第三方账号连接后，可调用 `POST /api/auth/bind-third-party/`（`provider`+`uid`）将第三方账号关联到当前本地账号；`POST /api/auth/unbind-third-party/` 解绑，最后一个绑定的第三方账号不可解绑。

## 三、配置说明（全部通过环境变量，见 `backend/.env.example`）

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `EMAIL_HOST` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` / `EMAIL_PORT` / `EMAIL_USE_SSL` | `smtp.163.com` / 空 / 空 / 465 / True | SMTP 授权码仅后端使用，禁止下发给前端 |
| `DEFAULT_FROM_EMAIL` | `CottonOGD <cottonogd@example.com>` | 邮件发件人 |
| `PROJECT_NAME` | `CottonOGD 棉属直系同源基因数据库` | HTML 邮件中展示的项目名（邮件含项目名、按钮、有效期说明） |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_CALLBACK_URL` | 空 / 空 / `https://api.example.com/accounts/google/login/callback/` | Google OAuth 应用凭据与回调地址 |
| `ORCID_CLIENT_ID` / `ORCID_CLIENT_SECRET` | 空 / 空 | ORCID 应用凭据（回调地址固定为 `https://api.example.com/accounts/orcid/login/callback/`） |
| `OAUTH_CALLBACK_BASE` | `https://frontEND.example.com/oauth/callback/` | 第三方登录成功后的前端跳转基础地址 |
| `ACCOUNT_EMAIL_VERIFICATION` | `mandatory` | 强制邮箱验证（未验证邮箱不可登录） |
| `AUTHENTICATION_BACKENDS` | `allauth.account.auth_backends.AuthenticationBackend` | 登录走 allauth 后端（支持邮箱/用户名 + 密码校验） |
| `ACCOUNT_LOGIN_METHODS` | `{'username', 'email'}` | 允许用用户名或邮箱登录 |
| `ACCOUNT_RATE_LIMITS` | `login_failed: 10/m/ip,5/900s/key` | 登录失败限流（5 次/15 分钟按登录标识，10 次/分钟按 IP），超限返回 `account_locked` |
| `SIMPLE_JWT` | access 15 分钟、refresh 7 天、`AUTH_HEADER_TYPES: Bearer` | 第三方登录签发 token 的有效期与认证头 |
