from django.urls import path

from CottonOGD.api.sequences import views

urlpatterns = [
    path('genes/', views.genes, name='v1_sequences_genes'),
    path('region/', views.region, name='v1_sequences_region'),
]