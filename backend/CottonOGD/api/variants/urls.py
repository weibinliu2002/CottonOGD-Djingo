from django.urls import path

from CottonOGD.api.variants import views

urlpatterns = [
    path('syri/pairs/', views.syri_pairs, name='v1_variants_syri_pairs'),
    path('syri/structural/', views.syri_structural,
         name='v1_variants_syri_structural'),
    path('syri/sequence/', views.syri_sequence,
         name='v1_variants_syri_sequence'),
    path('sets/', views.sets, name='v1_variants_sets'),
    path('region/', views.region, name='v1_variants_region'),
    path('detail/', views.detail, name='v1_variants_detail'),
    path('density/', views.density, name='v1_variants_density'),
    path('genotype/', views.genotype, name='v1_variants_genotype'),
]