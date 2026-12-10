from django.urls import path

from CottonOGD.api.expression import views

urlpatterns = [
    path('tissues/', views.tissues, name='v1_expression_tissues'),
    path('genomes/', views.genomes, name='v1_expression_genomes'),
    path('heatmap/', views.heatmap, name='v1_expression_heatmap'),
    path('heatmap/regenerate/', views.heatmap_regenerate,
         name='v1_expression_heatmap_regenerate'),
    path('efp/', views.efp_image, name='v1_expression_efp'),
]