"""顶层路由：只保留 v1 API、账号系统与原始文件端点。

所有业务接口统一走 ``/CottonOGD_api/api/v1/``（``CottonOGD.api.urls``）。
旧 ``CottonOGD/urls.py``（``/CottonOGD_api/<view>/`` 与 ``/api/*``）已在
后端重构批 8 中删除；旧路径 → 新路径映射见 ``docs/api/migration-map.md``。

非 API 的字节流端点（JBrowse / SyntenyTrack / 基因组下载别名 / TF 树）
保留原 URL，生产环境由 nginx 直出或 X-Accel，Django 侧仅作开发回退。
"""
import os

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path, re_path
from django.views.generic import TemplateView
from django.views.static import serve as static_serve
from debug_toolbar.toolbar import debug_toolbar_urls

from CottonOGD.api.auth.oauth import (
    google_oauth_callback,
    orcid_oauth_callback,
    github_oauth_callback,
)
# 基因组下载旧别名：与 v1/files/genome/<id>/<type>/ 共用同一个视图/服务
from CottonOGD.api.files.views import genome_download as download_genome_file
from CottonOGD.api.files.static_views import serve_large_file, serve_synteny_file


def chrome_devtools_config(request):
    return HttpResponse(status=204)


urlpatterns = [
    # allauth 内置路由（/accounts/...）：邮箱验证链接、登出等
    path('', include('allauth.urls')),
    # 生产 nginx 只反代 /CottonOGD_api/：邮件链接使用该前缀下的同一套路由
    # （见 CottonOGD.server.auth.adapters.PUBLIC_ACCOUNTS_PREFIX）
    path('CottonOGD_api/accounts/', include('allauth.urls')),
    path('admin/', admin.site.urls),

    # v1 统一 API（唯一业务入口）
    path('CottonOGD_api/api/v1/', include('CottonOGD.api.urls')),

    path('.well-known/appspecific/com.chrome.devtools.json',
         chrome_devtools_config),

    # ---- 原始文件端点（非 API，无信封） ----------------------------------
    path('jbrowse/large/<str:genome_name>/<str:filename>',
         serve_large_file, name='serve_large_file'),
    path('static/jbrowse/data/<str:genome_name>/<str:filename>',
         serve_large_file, name='serve_large_file_static'),
    path('synteny/<str:source_id_to_target_id>/work/<str:filename>',
         serve_synteny_file, name='serve_synteny_file'),
    # JBrowse 前端包：生产由 nginx alias 直出。开发环境 DEBUG=False 时
    # django.conf.urls.static.static() 不生效，必须在此显式回退，否则 vite
    # 代理拿到 SPA 的 index.html（text/html），JBrowse 模块脚本无法加载。
    re_path(r'^assets/jbrowse/(?P<path>.*)$', static_serve,
            kwargs={'document_root': os.path.join(
                settings.BASE_DIR, 'static', 'jbrowse')}),
    # 旧下载别名（保留原 URL 兼容 nginx 现有 location；新前端应改用 v1 路径）
    path('download_genome/<str:genome_id>/<str:file_type>',
         download_genome_file, name='download_genome_file'),
    # TF/TR 系统发生树文本：开发回退；生产建议 nginx alias /tf-tree/
    re_path(r'^CottonOGD_api/tf_tree/(?P<path>tree/genome/[^/]+/(?:TF|TR)/'
            r'[^/]+\.treefile)$',
            static_serve,
            kwargs={'document_root': str(settings.BASE_DIR / 'data' /
                                         'tf_phylogeny')},
            name='tf_tree_file'),

    # 第三方 OAuth 回调（ORCID/Google/GitHub：签发 SimpleJWT + 跳前端回调页）
    path('accounts/google/login/callback/', google_oauth_callback),
    path('accounts/orcid/login/callback/', orcid_oauth_callback),
    path('accounts/github/login/callback/', github_oauth_callback),
] + static(
    '/data/genome/',
    document_root=os.path.join(settings.BASE_DIR, 'data', 'genome'),
) + static(
    '/vendor/',
    document_root=os.path.join(os.path.dirname(settings.BASE_DIR),
                               'frontend', 'public', 'vendor'),
) + static(
    '/assets/jbrowse/',
    document_root=os.path.join(settings.BASE_DIR, 'static', 'jbrowse'),
) + static(
    settings.STATIC_URL,
    document_root=os.path.join(os.path.dirname(settings.BASE_DIR),
                               'frontend', 'dist', 'assets'),
) + debug_toolbar_urls() + [
    # SPA catch-all：未匹配的 GET 交给 Vue Router
    path('', TemplateView.as_view(template_name='index.html')),
    path('<path:path>', TemplateView.as_view(template_name='index.html')),
]