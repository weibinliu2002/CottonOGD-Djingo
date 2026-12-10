"""ai 域路由：/v1/ai/"""
from django.urls import path

from CottonOGD.api.ai import views

urlpatterns = [
    path('chat/', views.chat, name='v1_ai_chat'),
    path('tools/', views.tools, name='v1_ai_tools'),
]
