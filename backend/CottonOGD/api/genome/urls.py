from django.urls import path

from CottonOGD.api.genome import views

urlpatterns = [
    path('location/', views.location, name='v1_genome_location'),
    path('distribution/', views.distribution, name='v1_genome_distribution'),
]