from django.urls import path

from CottonOGD.api.structure import views

urlpatterns = [
    path('search/', views.search, name='v1_structure_search'),
    path('methods/', views.methods, name='v1_structure_methods'),
]