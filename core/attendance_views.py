# CDC Maths curriculum, attendance
ATTENDANCE_THRESHOLDS = [
    (90, 1.0),
    (85, 0.75),
    (80, 0.50),
    (75, 0.25),
]

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from .models import (
    Assessment,
    AssessmentComponent,
    AttendanceRecord,
    Enrollment,
    SchoolClass,
    Score,
    Subject,
)
from .views import log_audit, require_teacher


def calculate_attendance(days_present, total_days):
    """Return (percentage, marks) from CDC Maths attendance thresholds."""
    pct = (days_present / total_days) * 100.0
    for min_pct, marks in ATTENDANCE_THRESHOLDS:
        if pct >= min_pct:
            return round(pct, 2), marks
    return round(pct, 2), 0.0


def _ensure_attendance_item(school_class, subject, category):
    """Get or create the Attendance item (weight 33.3%) and split 66.7% across other items."""
    item, _ = Assessment.objects.get_or_create(
        school_class=school_class,
        subject=subject,
        component=category,
        name="Attendance",
        defaults={"date": timezone.localdate(), "max_marks": 1.0, "weight": 33.3},
    )
    if item.max_marks != 1.0 or item.weight != 33.3:
        item.max_marks = 1.0
        item.weight = 33.3
        item.save(update_fields=["max_marks", "weight"])

    others = list(
        Assessment.objects.filter(
            school_class=school_class, subject=subject, component=category
        )
        .exclude(pk=item.pk)
        .order_by("date", "id")
    )
    n = len(others)
    if n:
        share = round(66.7 / n, 2)
        for idx, other in enumerate(others):
            other.weight = round(66.7 - share * (n - 1), 2) if idx == n - 1 else share
            other.save(update_fields=["weight"])
    return item


@login_required
def attendance_view(request):
    require_teacher(request.user)
    classes = SchoolClass.objects.filter(enrollments__isnull=False).distinct()
    selected_class = classes.filter(pk=request.GET.get("class")).first() or classes.first()

    if selected_class is None:
        return render(request, "core/attendance.html", {"classes": classes, "selected_class": None, "rows": []})

    enrollments = list(
        Enrollment.objects.filter(school_class=selected_class, is_active=True)
        .select_related("student")
        .order_by("roll_no", "id")
    )
    existing = {
        r.student_id: r
        for r in AttendanceRecord.objects.filter(school_class=selected_class)
    }

    if request.method == "POST":
        parsed = []
        error = None
        for e in enrollments:
            raw_present = request.POST.get(f"present_{e.student_id}", "").strip()
            raw_total = request.POST.get(f"total_{e.student_id}", "").strip()
            if not raw_present and not raw_total:
                continue
            try:
                present = int(raw_present)
                total = int(raw_total)
            except ValueError:
                error = f"Enter whole numbers for {e.student.full_name}."
                break
            if total <= 0 or present < 0 or present > total:
                error = f"Invalid attendance days for {e.student.full_name}."
                break
            pct, marks = calculate_attendance(present, total)
            parsed.append((e.student, present, total, pct, marks))

        if error:
            messages.error(request, error)
        elif not parsed:
            messages.error(request, "Enter attendance for at least one student.")
        else:
            participation = AssessmentComponent.objects.get(name="Class participation")
            subjects = list(Subject.objects.all())
            with transaction.atomic():
                items = [_ensure_attendance_item(selected_class, subj, participation) for subj in subjects]
                for student, present, total, _, marks in parsed:
                    AttendanceRecord.objects.update_or_create(
                        student=student,
                        school_class=selected_class,
                        defaults={
                            "days_present": present,
                            "total_days": total,
                            "updated_by": request.user,
                        },
                    )
                    for item in items:
                        Score.objects.update_or_create(
                            student=student,
                            assessment=item,
                            defaults={"marks_obtained": marks, "entered_by": request.user},
                        )
                log_audit(
                    request.user,
                    "UPDATE",
                    "AttendanceRecord",
                    selected_class.pk,
                    new_value=f"Saved attendance for {len(parsed)} student(s) in {selected_class}",
                )
            messages.success(request, f"Saved attendance for {len(parsed)} student(s).")
            return HttpResponseRedirect(f"{reverse('attendance')}?class={selected_class.pk}")

    rows = []
    for e in enrollments:
        rec = existing.get(e.student_id)
        if rec:
            pct, marks = calculate_attendance(rec.days_present, rec.total_days)
        else:
            pct, marks = None, None
        rows.append({
            "roll": e.roll_no,
            "student": e.student,
            "days_present": rec.days_present if rec else "",
            "total_days": rec.total_days if rec else "",
            "percentage": pct,
            "marks": marks,
        })

    return render(request, "core/attendance.html", {
        "classes": classes,
        "selected_class": selected_class,
        "rows": rows,
    })
