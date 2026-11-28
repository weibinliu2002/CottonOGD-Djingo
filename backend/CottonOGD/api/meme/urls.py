"""meme 域路由。"""
from django.urls import path

from CottonOGD.api.meme import views

urlpatterns = [
    path('search/', views.search, name='v1_meme_search'),
    path('params/', views.params, name='v1_meme_params'),
    path('groups/', views.groups, name='v1_meme_groups'),
    path('result/', views.result, name='v1_meme_result'),
    path('raw/', views.raw, name='v1_meme_raw'),
    path('output/<str:run_id>/<str:filename>', views.output_file, name='v1_meme_output'),
]
