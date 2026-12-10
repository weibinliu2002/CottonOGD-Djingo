from django.urls import path

from CottonOGD.api.search import views

urlpatterns = [
    path('genes/', views.genes, name='v1_search_genes'),
    path('indexes/', views.indexes, name='v1_search_indexes'),
    path('indexes/<str:index>/search/', views.index_search,
         name='v1_search_index_search'),
]