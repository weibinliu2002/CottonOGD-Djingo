from django.urls import path

from CottonOGD.api.ppi import views

urlpatterns = [
    path('string/', views.string, name='v1_ppi_string'),
]