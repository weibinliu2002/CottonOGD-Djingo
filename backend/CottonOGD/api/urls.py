"""v1 总路由：/CottonOGD_api/api/v1/ 下按域 include。

各域 urls.py 在对应批次接入；本文件先承载系统端点。
"""
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from CottonOGD.api import views as system_views

urlpatterns = [
    path('health/', system_views.health, name='v1_health'),
    # 在线契约：OpenAPI 3.1 JSON/YAML + Swagger UI
    path('schema/', SpectacularAPIView.as_view(), name='v1_schema'),
    path('docs/', SpectacularSwaggerView.as_view(url_name='v1_schema'),
         name='v1_docs'),
    path('meta/', include('CottonOGD.api.meta.urls')),
    path('search/', include('CottonOGD.api.search.urls')),
    path('genes/', include('CottonOGD.api.genes.urls')),
    path('annotations/', include('CottonOGD.api.annotations.urls')),
    path('expression/', include('CottonOGD.api.expression.urls')),
    path('sequences/', include('CottonOGD.api.sequences.urls')),
    path('blast/', include('CottonOGD.api.blast.urls')),
    path('structure/', include('CottonOGD.api.structure.urls')),
    path('primer/', include('CottonOGD.api.primer.urls')),
    path('genome/', include('CottonOGD.api.genome.urls')),
    path('synteny/', include('CottonOGD.api.synteny.urls')),
    path('jbrowse/', include('CottonOGD.api.jbrowse.urls')),
    path('variants/', include('CottonOGD.api.variants.urls')),
    path('gwas/', include('CottonOGD.api.gwas.urls')),
    path('ppi/', include('CottonOGD.api.ppi.urls')),
    path('conversion/', include('CottonOGD.api.conversion.urls')),
    path('orthofinder/', include('CottonOGD.api.orthofinder.urls')),
    path('meme/', include('CottonOGD.api.meme.urls')),
    path('files/', include('CottonOGD.api.files.urls')),
    path('auth/', include('CottonOGD.api.auth.urls')),
    path('ai/', include('CottonOGD.api.ai.urls')),
]
