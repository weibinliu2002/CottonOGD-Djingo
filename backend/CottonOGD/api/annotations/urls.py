"""annotations 域 v1 路由：GO/KEGG 注释与富集、字典查询、基因/OG 注释、iTAK。"""
from django.urls import path

from CottonOGD.api.annotations import views

urlpatterns = [
    path('go/annotation/', views.go_annotation,
         name='v1_annotations_go_annotation'),
    path('go/enrichment/', views.go_enrichment,
         name='v1_annotations_go_enrichment'),
    path('kegg/annotation/', views.kegg_annotation,
         name='v1_annotations_kegg_annotation'),
    path('kegg/enrichment/', views.kegg_enrichment,
         name='v1_annotations_kegg_enrichment'),
    path('dictionary/one/', views.dictionary_lookup_one,
         name='v1_annotations_dictionary_one'),
    path('dictionary/many/', views.dictionary_lookup_many,
         name='v1_annotations_dictionary_many'),
    path('gene/', views.gene_annotation_api,
         name='v1_annotations_gene'),
    path('orthogroup/', views.orthogroup_annotation_api,
         name='v1_annotations_orthogroup'),
    path('itek/', views.itak_classification_api,
         name='v1_annotations_itak'),
    path('eggnog/', views.eggnog_annotation,
         name='v1_annotations_eggnog'),
    path('interproscan/protein/', views.interproscan_protein,
         name='v1_annotations_interproscan_protein'),
    path('interproscan/annotation/', views.interproscan_annotation,
         name='v1_annotations_interproscan_annotation'),
    path('interproscan/matches/', views.interproscan_matches,
         name='v1_annotations_interproscan_matches'),
    path('functional/status/', views.functional_status,
         name='v1_annotations_functional_status'),
    path('functional/analyses/', views.functional_analyses,
         name='v1_annotations_functional_analyses'),
    path('interproscan/matches/gene/<str:gene_id>/', views.gene_interproscan_matches,
         name='v1_annotations_gene_interproscan_matches'),
]
