from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import account_views, attendance_views, internal_views, manage_views, marks_views, views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("student/<int:student_id>/", views.student_detail, name="student_detail"),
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
    path("gradebook/", internal_views.internal_marks, name="internal_marks"),
    path("gradebook/category/<int:component_id>/", internal_views.category_detail, name="category_detail"),
    path("gradebook/category/<int:component_id>/add/", internal_views.gradebook_item_edit, name="gradebook_item_add"),
    path("gradebook/item/<int:pk>/edit/", internal_views.gradebook_item_edit, name="gradebook_item_edit"),
    path("gradebook/item/<int:pk>/delete/", internal_views.gradebook_item_delete, name="gradebook_item_delete"),
    path("gradebook/student/<int:student_id>/", internal_views.gradebook_student, name="gradebook_student"),
    path("attendance/", attendance_views.attendance_view, name="attendance"),
    path("marks/", marks_views.marks_entry, name="marks_entry"),
    path("manage/", manage_views.manage_home, name="manage_home"),
    path("manage/classes/grade/<int:grade>/", manage_views.grade_students, name="grade_students"),
    path("manage/classes/grade/<int:grade>/students/add/", manage_views.grade_student_edit, name="grade_student_add"),
    path("manage/classes/grade/<int:grade>/students/<int:pk>/edit/", manage_views.grade_student_edit, name="grade_student_edit"),
    path("manage/classes/grade/<int:grade>/students/<int:pk>/delete/", manage_views.grade_student_delete, name="grade_student_delete"),
    path("manage/subjects/<int:subject_id>/topics/", manage_views.subject_topics, name="subject_topics"),
    path("manage/subjects/<int:subject_id>/topics/add/", manage_views.subject_topic_edit, name="subject_topic_add"),
    path("manage/subjects/<int:subject_id>/topics/<int:pk>/edit/", manage_views.subject_topic_edit, name="subject_topic_edit"),
    path("manage/subjects/<int:subject_id>/topics/<int:pk>/delete/", manage_views.subject_topic_delete, name="subject_topic_delete"),
    path("manage/<str:section>/", manage_views.manage_list, name="manage_list"),
    path("manage/<str:section>/add/", manage_views.manage_edit, name="manage_add"),
    path("manage/<str:section>/<int:pk>/edit/", manage_views.manage_edit, name="manage_edit"),
    path("manage/<str:section>/<int:pk>/delete/", manage_views.manage_delete, name="manage_delete"),
]
