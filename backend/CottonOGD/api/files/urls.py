from django.urls import path

from CottonOGD.api.files import views

urlpatterns = [
    path('public/tree/', views.public_tree, name='v1_files_public_tree'),
    path('public/<uuid:file_id>/download/', views.public_download,
         name='v1_files_public_download'),
    path('my/tree/', views.my_tree, name='v1_files_my_tree'),
    path('my/upload/', views.my_upload, name='v1_files_my_upload'),
    path('my/<uuid:file_id>/', views.my_delete, name='v1_files_my_delete'),
    path('my/<uuid:file_id>/move/', views.my_move, name='v1_files_my_move'),
    path('genome/<str:genome_id>/<str:file_type>/', views.genome_download,
         name='v1_files_genome_download'),
]
