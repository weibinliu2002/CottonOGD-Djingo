from django.urls import path

from CottonOGD.api.gwas import views

urlpatterns = [
    path('traits/', views.traits, name='v1_gwas_traits'),
    path('accessions/', views.accessions, name='v1_gwas_accessions'),
    path('phenotype/', views.phenotype, name='v1_gwas_phenotype'),
    path('markers/', views.markers, name='v1_gwas_markers'),
    path('associations/', views.associations, name='v1_gwas_associations'),
]