from django.urls import path

from . import views

app_name = "accounts"
urlpatterns = [
    path("", views.start, name="start"),
    path("password/", views.password, name="password"),
    path("otp/", views.request_otp, name="request_otp"),
    path("verify/", views.verify, name="verify"),
    path("register/", views.register, name="register"),
    path("reset/", views.reset, name="reset"),
    path("profile/", views.profile, name="profile"),
    path("profile/password/", views.change_password, name="change_password"),
    path("logout/", views.sign_out, name="logout"),
]
