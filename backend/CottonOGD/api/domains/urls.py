from django.urls import path
from CottonOGD.api.domains import views

urlpatterns = [path('search/', views.search, name='v1_domains_search')]
