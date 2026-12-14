from django.urls import path
from account import views

app_name = "account"

urlpatterns = [
    path("", views.AccountView, name="account"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("new-pin/", views.new_pin, name="new-pin"),
    path("password/", views.ChangePasswordView.as_view(), name="password"),
    path("kyc-reg/", views.kyc_registration, name="kyc-reg"),
]
