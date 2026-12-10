from django.urls import path

from CottonOGD.api.genes import views

urlpatterns = [
    path('lookup/', views.lookup, name='v1_genes_lookup'),
]