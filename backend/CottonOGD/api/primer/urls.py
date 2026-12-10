from django.urls import path

from CottonOGD.api.primer import views

urlpatterns = [
    path('design/', views.design, name='v1_primer_design'),
]