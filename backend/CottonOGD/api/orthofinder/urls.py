from django.urls import path

from CottonOGD.api.orthofinder import views

urlpatterns = [
    path('meta/', views.meta, name='v1_orthofinder_meta'),
    path('genes/orthogroups/', views.genes_orthogroups,
         name='v1_orthofinder_genes_orthogroups'),
    path('genes/orthologs/', views.genes_orthologs,
         name='v1_orthofinder_genes_orthologs'),
    path('genes/hogs/', views.genes_hogs, name='v1_orthofinder_genes_hogs'),
    path('orthogroups/search/', views.orthogroups_search,
         name='v1_orthofinder_orthogroups_search'),
    path('orthogroups/detail/', views.orthogroups_detail,
         name='v1_orthofinder_orthogroups_detail'),
    path('orthogroups/members/', views.orthogroups_members,
         name='v1_orthofinder_orthogroups_members'),
    path('hogs/detail/', views.hogs_detail, name='v1_orthofinder_hogs_detail'),
    path('genome-pairs/', views.genome_pairs, name='v1_orthofinder_genome_pairs'),
    path('species/tree/', views.species_tree, name='v1_orthofinder_species_tree'),
    path('statistics/', views.statistics, name='v1_orthofinder_statistics'),
    path('og/<str:og_code>/sequences/', views.og_sequences,
         name='v1_orthofinder_og_sequences'),
    path('og/<str:og_code>/msa/', views.og_msa, name='v1_orthofinder_og_msa'),
    path('og/<str:og_code>/tree/', views.og_tree, name='v1_orthofinder_og_tree'),
    path('og/<str:og_code>/tandem/', views.og_tandem,
         name='v1_orthofinder_og_tandem'),
]