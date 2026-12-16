from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from unfold.admin import ModelAdmin
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from .models import (SchoolClass, Subject, Teacher, TeachingAssignment, Student, Enrollment,
                     Topic, LearningResource, AssessmentComponent, Assessment, Score,
                     TopicScore, Intervention, AnalyticsSetting, AnalysisResult, AuditLog)


@admin.register(Enrollment)
class EnrollmentAdmin(ModelAdmin):
    list_display = ("student", "school_class", "roll_no", "academic_year", "is_active")
    list_filter = ("school_class", "academic_year")


@admin.register(Assessment)
class AssessmentAdmin(ModelAdmin):
    list_display = ("name", "subject", "school_class", "component", "date", "max_marks", "weight")
    list_filter = ("school_class", "subject", "component")


@admin.register(Score)
class ScoreAdmin(ModelAdmin):
    list_display = ("student", "assessment", "marks_obtained", "entered_by", "updated_at")
    list_filter = ("assessment__subject", "assessment__school_class")

    def save_model(self, request, obj, form, change):
        if not obj.entered_by_id:
            obj.entered_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(AuditLog)
class AuditLogAdmin(ModelAdmin):
    list_display = ("timestamp", "user", "action", "model_name", "object_id")
    readonly_fields = [f.name for f in AuditLog._meta.fields]


for m in (SchoolClass, Subject, Teacher, TeachingAssignment, Student, Topic, LearningResource,
          AssessmentComponent, TopicScore, Intervention, AnalyticsSetting, AnalysisResult):
    admin.site.register(m, ModelAdmin)

User = get_user_model()
admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class CASUserAdmin(BaseUserAdmin, ModelAdmin):
    """Users list with a superuser-only way to approve new sign-ups."""
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm
    list_display = ("email", "first_name", "last_name", "is_active", "is_staff", "date_joined")
    list_filter = ("is_active", "is_staff", "is_superuser")
    actions = ["approve_accounts"]

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop("approve_accounts", None)
        return actions

    @admin.action(description="Approve selected accounts (make active)")
    def approve_accounts(self, request, queryset):
        if not request.user.is_superuser:
            raise PermissionDenied
        count = queryset.filter(is_superuser=False).update(is_active=True)
        self.message_user(request, f"{count} account(s) approved.")


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass