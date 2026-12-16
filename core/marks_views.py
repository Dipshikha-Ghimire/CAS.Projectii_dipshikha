"""Marks entry view: Class -> Subject -> Category -> Item with live percentage and AuditLog."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse

from .forms import ScoreEntryForm
from .internal_views import CATEGORY_ORDER
from .models import Assessment, AssessmentComponent, Enrollment, Score
from .views import get_class_subject_context, log_audit, require_teacher


@login_required
def marks_entry(request):
    require_teacher(request.user)
    selection, can_enter_scores = get_class_subject_context(request)
    selected_class = selection["selected_class"]
    selected_subject = selection["selected_subject"]

    categories = sorted(
        AssessmentComponent.objects.filter(name__in=CATEGORY_ORDER),
        key=lambda c: CATEGORY_ORDER[c.name],
    )
    cat_id = request.GET.get("category")
    selected_category = next((c for c in categories if str(c.pk) == str(cat_id)), None)
    if selected_category is None and categories:
        selected_category = categories[0]

    items = []
    selected_item = None
    if selected_class is not None and selected_subject is not None and selected_category is not None:
        items = list(
            Assessment.objects.filter(
                school_class=selected_class,
                subject=selected_subject,
                component=selected_category,
            ).order_by("date", "id")
        )
        item_id = request.GET.get("item") or request.POST.get("item_id")
        selected_item = next((i for i in items if str(i.pk) == str(item_id)), None)
        if selected_item is None and items:
            selected_item = items[0]

    enrollments = []
    score_form = None
    if selected_class is not None and selected_item is not None and can_enter_scores:
        enrollments = list(
            Enrollment.objects.filter(school_class=selected_class, is_active=True)
            .select_related("student")
            .order_by("roll_no", "id")
        )
        if request.method == "POST":
            score_form = ScoreEntryForm(
                request.POST, assessment=selected_item, enrollments=enrollments
            )
            if score_form.is_valid():
                saved_count = 0
                with transaction.atomic():
                    for enrollment in enrollments:
                        field_name = score_form.student_fields[enrollment.student_id]
                        marks = score_form.cleaned_data[field_name]
                        if marks is None:
                            continue
                        existing = Score.objects.filter(
                            student=enrollment.student, assessment=selected_item
                        ).first()
                        old_val = str(existing.marks_obtained) if existing else ""
                        score, created = Score.objects.update_or_create(
                            student=enrollment.student,
                            assessment=selected_item,
                            defaults={"marks_obtained": float(marks), "entered_by": request.user},
                        )
                        log_audit(
                            request.user,
                            "CREATE" if created else "UPDATE",
                            "Score",
                            score.pk,
                            old_value=old_val,
                            new_value=f"{marks}/{selected_item.max_marks}",
                        )
                        saved_count += 1
                messages.success(request, f"Saved marks for {saved_count} student(s).")
                query = urlencode({
                    "class": selected_class.pk,
                    "subject": selected_subject.pk,
                    "category": selected_category.pk,
                    "item": selected_item.pk,
                })
                return HttpResponseRedirect(f"{reverse('marks_entry')}?{query}")
        else:
            score_form = ScoreEntryForm(assessment=selected_item, enrollments=enrollments)
    elif request.method == "POST":
        raise PermissionDenied

    score_rows = []
    if score_form:
        for enrollment in enrollments:
            field = score_form[score_form.student_fields[enrollment.student_id]]
            val = field.value()
            pct = None
            if val not in (None, ""):
                try:
                    pct = round(float(val) / selected_item.max_marks * 100.0, 1)
                except (TypeError, ValueError, ZeroDivisionError):
                    pct = None
            score_rows.append({
                "roll_no": enrollment.roll_no,
                "student": enrollment.student,
                "field": field,
                "pct": pct,
            })

    return render(request, "core/marks_entry.html", {
        **selection,
        "categories": categories,
        "selected_category": selected_category,
        "items": items,
        "selected_item": selected_item,
        "can_enter_scores": can_enter_scores,
        "score_form": score_form,
        "score_rows": score_rows,
    })
