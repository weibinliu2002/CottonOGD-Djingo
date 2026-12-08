from django.urls import path

from CottonOGD.api.jbrowse import views

urlpatterns = [
    path('config/', views.config, name='v1_jbrowse_config'),
    path('registry/', views.registry_view, name='v1_jbrowse_registry'),
]
