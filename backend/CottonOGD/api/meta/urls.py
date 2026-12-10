from django.urls import path

from CottonOGD.api.meta import views

urlpatterns = [
    path('species/', views.species, name='v1_meta_species'),
    path('families/', views.families, name='v1_meta_families'),
    path('database-stats/', views.database_stats, name='v1_meta_database_stats'),
    path('orthofinder/statistics/', views.orthofinder_statistics,
         name='v1_meta_orthofinder_statistics'),
]