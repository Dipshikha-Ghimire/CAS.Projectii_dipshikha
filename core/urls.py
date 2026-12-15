from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import account_views, internal_views, manage_views, views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("accounts/signup/", account_views.signup, name="signup"),
    path("accounts/profile/", account_views.profile, name="profile"),
    path(
        "accounts/settings/",
        auth_views.PasswordChangeView.as_view(
            template_name="core/password_change.html",
            success_url=reverse_lazy("settings_done"),
        ),
        name="settings",
    ),
    path(
        "accounts/settings/done/",
        auth_views.PasswordChangeDoneView.as_view(
            template_name="core/password_change_done.html",
        ),
        name="settings_done",
    ),
    path("internal/", internal_views.internal_marks, name="internal_marks"),
    path("manage/", manage_views.manage_home, name="manage_home"),
    path("manage/<str:section>/", manage_views.manage_list, name="manage_list"),
    path("manage/<str:section>/add/", manage_views.manage_edit, name="manage_add"),
    path("manage/<str:section>/<int:pk>/edit/", manage_views.manage_edit, name="manage_edit"),
    path("manage/<str:section>/<int:pk>/delete/", manage_views.manage_delete, name="manage_delete"),
]
