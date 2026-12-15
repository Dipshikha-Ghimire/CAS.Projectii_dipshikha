from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse

from .forms import ScoreEntryForm
from .models import (
    Assessment,
    AuditLog,
    Enrollment,
    SchoolClass,
    Score,
    Subject,
    TeachingAssignment,
)


def require_teacher(user):
    """Ensure the user is a superuser or linked to a Teacher profile."""
    if not (user.is_superuser or hasattr(user, "teacher")):
        raise PermissionDenied


def log_audit(user, action, model_name, object_id, old_value="", new_value=""):
    """Record an audit log entry."""
    AuditLog.objects.create(
        user=user,
        action=action,
        model_name=model_name,
        object_id=str(object_id),
        old_value=old_value,
        new_value=new_value,
    )


def get_class_subject_context(request):
    """Fetch class/subject dropdown options, current selections, and edit permission."""
    classes = SchoolClass.objects.filter(enrollments__isnull=False).distinct()
    subjects = Subject.objects.all()
    selected_class = classes.filter(pk=request.GET.get("class")).first() or classes.first()
    selected_subject = subjects.filter(pk=request.GET.get("subject")).first() or subjects.first()
    can_edit = False
    if selected_class is not None and selected_subject is not None:
        can_edit = request.user.is_superuser or TeachingAssignment.objects.filter(
            teacher__user=request.user,
            school_class=selected_class,
            subject=selected_subject,
        ).exists()
    return {
        "classes": classes,
        "subjects": subjects,
        "selected_class": selected_class,
        "selected_subject": selected_subject,
    }, can_edit


@login_required
def dashboard(request):
    require_teacher(request.user)
    context, can_enter_scores = get_class_subject_context(request)
    selected_class = context["selected_class"]
    selected_subject = context["selected_subject"]
    if selected_class is None or selected_subject is None:
        return render(request, "core/dashboard.html", context)

    assessments = (
        Assessment.objects.filter(school_class=selected_class, subject=selected_subject)
        .select_related("component")
        .order_by("date", "id")
    )
    assessment_id = request.GET.get("assessment")
    selected_assessment = assessments.filter(pk=assessment_id).first() if assessment_id else None
    score_form = None
    enrollments = []

    if request.method == "POST":
        if not can_enter_scores:
            raise PermissionDenied
        assessment_id = request.POST.get("assessment_id")
        selected_assessment = assessments.filter(pk=assessment_id).first() if assessment_id else None
        if selected_assessment is None:
            messages.error(request, "Choose a valid assessment before entering marks.")
            query = urlencode({"class": selected_class.pk, "subject": selected_subject.pk})
            return HttpResponseRedirect(f"{reverse('dashboard')}?{query}#score-entry")

        enrollments = list(
            Enrollment.objects.filter(school_class=selected_class, is_active=True)
            .select_related("student")
            .order_by("roll_no", "id")
        )
        score_form = ScoreEntryForm(
            request.POST, assessment=selected_assessment, enrollments=enrollments
        )
        if score_form.is_valid():
            saved_count = 0
            with transaction.atomic():
                for enrollment in enrollments:
                    field_name = score_form.student_fields[enrollment.student_id]
                    marks = score_form.cleaned_data[field_name]
                    if marks is None:
                        continue
                    Score.objects.update_or_create(
                        student=enrollment.student,
                        assessment=selected_assessment,
                        defaults={"marks_obtained": float(marks), "entered_by": request.user},
                    )
                    saved_count += 1
            messages.success(request, f"Saved marks for {saved_count} student(s).")
            query = urlencode({
                "class": selected_class.pk,
                "subject": selected_subject.pk,
                "assessment": selected_assessment.pk,
            })
            return HttpResponseRedirect(f"{reverse('dashboard')}?{query}#score-entry")
    elif selected_assessment and can_enter_scores:
        enrollments = list(
            Enrollment.objects.filter(school_class=selected_class, is_active=True)
            .select_related("student")
            .order_by("roll_no", "id")
        )
        score_form = ScoreEntryForm(assessment=selected_assessment, enrollments=enrollments)

    score_rows = []
    if score_form:
        score_rows = [
            {
                "roll_no": enrollment.roll_no,
                "student": enrollment.student,
                "field": score_form[score_form.student_fields[enrollment.student_id]],
            }
            for enrollment in enrollments
        ]

    enrollments_list = list(
        Enrollment.objects.filter(school_class=selected_class, is_active=True)
        .select_related("student")
        .order_by("roll_no", "student__full_name")
    )
    scores_by_student = {}
    for score in (
        Score.objects.filter(
            student_id__in=[e.student_id for e in enrollments_list],
            assessment__subject=selected_subject,
        )
        .select_related("assessment")
        .order_by("assessment__date", "assessment_id")
    ):
        scores_by_student.setdefault(score.student_id, []).append(score)

    rows = []
    for enrollment in enrollments_list:
        student_scores = scores_by_student.get(enrollment.student_id, [])
        latest = student_scores[-1].percentage if student_scores else None
        rows.append({
            "roll_no": enrollment.roll_no,
            "name": enrollment.student.full_name,
            "latest": latest,
            "n": len(student_scores),
        })

    context.update({
        "rows": rows,
        "assessments": assessments,
        "selected_assessment": selected_assessment,
        "can_enter_scores": can_enter_scores,
        "score_form": score_form,
        "score_rows": score_rows,
    })
    return render(request, "core/dashboard.html", context)
