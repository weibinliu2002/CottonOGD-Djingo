from django.urls import path

from CottonOGD.api.conversion import views

urlpatterns = [
    path('pairs/', views.pairs, name='v1_conversion_pairs'),
    path('example/', views.example, name='v1_conversion_example'),
    path('coordinate/', views.coordinate, name='v1_conversion_coordinate'),
    path('gene-ids/', views.gene_ids, name='v1_conversion_gene_ids'),
    path('gene-ids/evidence/', views.gene_ids_evidence,
         name='v1_conversion_gene_ids_evidence'),
]