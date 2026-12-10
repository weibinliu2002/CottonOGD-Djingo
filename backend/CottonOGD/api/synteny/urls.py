from django.urls import path

from CottonOGD.api.synteny import views

urlpatterns = [
    path('genome/', views.genome, name='v1_synteny_genome'),
    path('micro/', views.micro, name='v1_synteny_micro'),
    path('block/', views.block, name='v1_synteny_block'),
    path('pairs/', views.pairs, name='v1_synteny_pairs'),
]