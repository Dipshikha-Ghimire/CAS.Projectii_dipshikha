from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from . import services
from .forms import ScoreEntryForm
from .models import (
    AnalysisResult,
    Assessment,
    AssessmentComponent,
    AuditLog,
    Enrollment,
    SchoolClass,
    Score,
    Student,
    Subject,
    TeachingAssignment,
)

CATEGORY_CARDS = [
    ("Class participation", "Class participation & Attendance", "band-amber", True),
    ("Practical", "Practical", "band-blue", False),
    ("Project work", "Project work", "band-grey", False),
    ("Terminal exam", "Terminal exam", "band-pink", False),
]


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
    enrolled_ids = [e.student_id for e in enrollments_list]
    roll_by_student = {e.student_id: e.roll_no for e in enrollments_list}

    all_scores = list(
        Score.objects.filter(
            student_id__in=enrolled_ids,
            assessment__school_class=selected_class,
            assessment__subject=selected_subject,
        ).select_related("assessment")
    )
    score_lookup = {(s.student_id, s.assessment_id): s.marks_obtained for s in all_scores}
    scores_by_student = {}
    for s in sorted(all_scores, key=lambda x: (x.assessment.date, x.assessment_id)):
        scores_by_student.setdefault(s.student_id, []).append(s)

    categories_by_name = {
        c.name: c
        for c in AssessmentComponent.objects.filter(name__in=[name for name, _, _, _ in CATEGORY_CARDS])
    }
    ordered_cats = [categories_by_name[name] for name, _, _, _ in CATEGORY_CARDS if name in categories_by_name]
    items_by_comp = {}
    for a in assessments:
        items_by_comp.setdefault(a.component_id, []).append(a)

    analysis_by_student = {
        obj.student_id: obj
        for obj, _ in services.refresh_analysis(selected_class, selected_subject)
    }

    all_rows = []
    for enrollment in enrollments_list:
        sid = enrollment.student_id
        student_scores = scores_by_student.get(sid, [])
        latest = student_scores[-1].percentage if student_scores else None
        analysis = analysis_by_student.get(sid)
        raw_status = analysis.status if analysis else "INSUFFICIENT"
        status_key, status_label, status_colour, status_order = services.map_status_badge(raw_status)

        internal_total = 0.0
        for cat in ordered_cats:
            cat_marks, _ = services.calculate_category_marks(
                items_by_comp.get(cat.pk, []), score_lookup, sid, cat.cdc_max_marks
            )
            internal_total += cat_marks
        internal_total = round(internal_total, 2)

        all_rows.append({
            "student_id": sid,
            "roll_no": roll_by_student[sid],
            "name": enrollment.student.full_name,
            "latest": latest,
            "n": len(student_scores),
            "status_key": status_key,
            "status_label": status_label,
            "status_colour": status_colour,
            "status_order": status_order,
            "internal_total": internal_total,
            "internal_pct": round(min(100.0, internal_total / 25.0 * 100.0), 1),
        })

    status_filter = request.GET.get("status", "")
    if status_filter not in ("needs_attention", "watch", "good"):
        status_filter = ""
    rows = [r for r in all_rows if r["status_key"] == status_filter] if status_filter else all_rows

    q = request.GET.get("q", "").strip()
    sort_by = request.GET.get("sort", "default")
    view_mode = request.GET.get("view", "card")
    if view_mode not in ("card", "list"):
        view_mode = "card"

    overview_cards = []
    for comp_name, title, band_class, is_part in CATEGORY_CARDS:
        comp = categories_by_name.get(comp_name)
        if comp is None:
            continue
        cat_items = items_by_comp.get(comp.pk, [])
        weight_total = round(sum(i.weight for i in cat_items), 2)
        if q and q.lower() not in title.lower():
            continue
        marks_total = len(cat_items) * len(enrollments_list)
        marks_entered = sum(
            1 for item in cat_items for sid in enrolled_ids if (sid, item.pk) in score_lookup
        )
        overview_cards.append({
            "component": comp,
            "title": title,
            "band_class": band_class,
            "is_participation": is_part,
            "item_count": len(cat_items),
            "weight_total": weight_total,
            "weight_ok": abs(weight_total - 100.0) <= 0.01,
            "marks_entered": marks_entered,
            "marks_total": marks_total,
            "marks_pct": round(marks_entered / marks_total * 100.0, 1) if marks_total else 0,
        })
    if sort_by == "name":
        overview_cards.sort(key=lambda c: c["title"].lower())

    needs_attention_count = sum(1 for r in all_rows if r["status_key"] == "needs_attention")
    watch_count = sum(1 for r in all_rows if r["status_key"] == "watch")
    good_count = sum(1 for r in all_rows if r["status_key"] == "good")

    context.update({
        "rows": rows,
        "total_students": len(all_rows),
        "needs_attention_count": needs_attention_count,
        "watch_count": watch_count,
        "good_count": good_count,
        "status_filter": status_filter,
        "notification_count": needs_attention_count,
        "overview_cards": overview_cards,
        "q": q,
        "sort_by": sort_by,
        "view_mode": view_mode,
        "assessments": assessments,
        "selected_assessment": selected_assessment,
        "can_enter_scores": can_enter_scores,
        "score_form": score_form,
        "score_rows": score_rows,
    })
    return render(request, "core/dashboard.html", context)


def _student_chart(scores):
    """Build inline SVG line chart points for one student's assessment percentages."""
    if not scores:
        return None
    w, h, left, right, top, bottom = 560, 210, 40, 20, 15, 40
    n = len(scores)
    x = lambda i: left + (w - left - right) * (i / (n - 1) if n > 1 else 0.5)
    y = lambda v: top + (h - top - bottom) * (1 - v / 100.0)
    points = [
        {"x": round(x(i), 1), "y": round(y(s.percentage), 1), "label": s.assessment.name, "value": round(s.percentage, 1)}
        for i, s in enumerate(scores)
    ]
    return {
        "w": w,
        "h": h,
        "left": left,
        "right": w - right,
        "label_y": h - 15,
        "points": points,
        "polyline": " ".join(f"{p['x']},{p['y']}" for p in points),
        "grid": [{"y": round(y(g), 1), "label": g} for g in (0, 25, 50, 75, 100)],
    }


@login_required
def student_detail(request, student_id):
    """Show one student's percentage line chart, status badge, and written feedback."""
    require_teacher(request.user)
    student = get_object_or_404(Student, pk=student_id)
    selection, _ = get_class_subject_context(request)
    selected_class = selection["selected_class"]
    selected_subject = selection["selected_subject"]
    if selected_class is None or selected_subject is None:
        return render(request, "core/student_detail.html", {"student": student, "chart": None})

    services.refresh_analysis(selected_class, selected_subject)
    analysis = AnalysisResult.objects.filter(student=student, subject=selected_subject).first()
    raw_status = analysis.status if analysis else "INSUFFICIENT"
    status_key, status_label, status_colour, _ = services.map_status_badge(raw_status)
    weak = services.weak_topics(student, selected_subject)
    feedback = services.build_student_feedback(status_key, weak)
    trajectory = services.trajectory_scores(student, selected_subject)

    return render(request, "core/student_detail.html", {
        **selection,
        "student": student,
        "status_label": status_label,
        "status_colour": status_colour,
        "feedback": feedback,
        "chart": _student_chart(trajectory),
    })
