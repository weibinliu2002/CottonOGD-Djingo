from django.urls import path

from CottonOGD.api.meta import views

urlpatterns = [
    path('species/', views.species, name='v1_meta_species'),
    path('families/', views.families, name='v1_meta_families'),
    path('orthofinder/statistics/', views.orthofinder_statistics,
         name='v1_meta_orthofinder_statistics'),
]