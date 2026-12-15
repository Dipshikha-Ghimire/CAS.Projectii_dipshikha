from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from core.forms import EmailAuthenticationForm

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(
            authentication_form=EmailAuthenticationForm,
            template_name="registration/login.html",
            redirect_authenticated_user=True,
            next_page="/",
        ),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(next_page="/accounts/login/"), name="logout"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("core.urls")),
]
