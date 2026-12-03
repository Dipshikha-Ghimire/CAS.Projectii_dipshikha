from django.urls import path

from . import account_views, approval_views, internal_views, manage_views, views
from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("accounts/signup/", account_views.signup, name="signup"),
    path("accounts/approvals/", approval_views.approvals, name="approvals"),
    path("accounts/approvals/<int:user_id>/<str:action>/", approval_views.approval_action, name="approval_action"),
    path("internal/", internal_views.internal_marks, name="internal_marks"),
    path("manage/", manage_views.manage_home, name="manage_home"),
    path("manage/<str:section>/", manage_views.manage_list, name="manage_list"),
    path("manage/<str:section>/add/", manage_views.manage_edit, name="manage_add"),
    path("manage/<str:section>/<int:pk>/edit/", manage_views.manage_edit, name="manage_edit"),
    path("manage/<str:section>/<int:pk>/delete/", manage_views.manage_delete, name="manage_delete"),
]