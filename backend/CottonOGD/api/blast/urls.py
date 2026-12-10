from django.urls import path

from CottonOGD.api.blast import views

urlpatterns = [
    path('search/', views.search, name='v1_blast_search'),
]