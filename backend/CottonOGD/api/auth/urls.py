from django.urls import path

from CottonOGD.api.auth import views

urlpatterns = [
    path('session/', views.session, name='v1_auth_session'),
    path('register/', views.register, name='v1_auth_register'),
    path('verify-email/', views.verify_email, name='v1_auth_verify_email'),
    path('login/', views.login, name='v1_auth_login'),
    path('refresh/', views.refresh, name='v1_auth_refresh'),
    path('token/', views.token, name='v1_auth_token'),
    path('token/refresh/', views.token_refresh, name='v1_auth_token_refresh'),
    path('resend-verification/', views.resend_verification,
         name='v1_auth_resend_verification'),
    path('forgot-password/', views.forgot_password,
         name='v1_auth_forgot_password'),
    path('reset-password/', views.reset_password,
         name='v1_auth_reset_password'),
    path('me/', views.me, name='v1_auth_me'),
    path('password/change/', views.change_password,
         name='v1_auth_password_change'),
    path('set-password/', views.set_password, name='v1_auth_set_password'),
    path('methods/', views.methods, name='v1_auth_methods'),
    path('bind-third-party/', views.bind_third_party,
         name='v1_auth_bind_third_party'),
    path('unbind-third-party/', views.unbind_third_party,
         name='v1_auth_unbind_third_party'),
]
