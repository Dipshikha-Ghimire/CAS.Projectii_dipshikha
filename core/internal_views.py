from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from .models import (
    Assessment,
    AssessmentComponent,
    Enrollment,
    Score,
)
from .views import get_class_subject_context, require_teacher

GROUP_ORDER = {
    "Class participation": 0,
    "Terminal exam": 1,
    "Practical / project work": 2,
}


@login_required
def internal_marks(request):
    require_teacher(request.user)
    selection, can_edit = get_class_subject_context(request)
    selected_class = selection["selected_class"]
    selected_subject = selection["selected_subject"]

    components = sorted(
        AssessmentComponent.objects.filter(cdc_max_marks__gt=0),
        key=lambda c: (GROUP_ORDER.get(c.group, 99), c.group, c.id),
    )
    groups = []
    for comp in components:
        group_name = comp.group or comp.name
        if groups and groups[-1]["name"] == group_name:
            groups[-1]["span"] += 1
            groups[-1]["marks"] += comp.cdc_max_marks
        else:
            groups.append({"name": group_name, "span": 1, "marks": comp.cdc_max_marks})

    context = {
        **selection,
        "components": components,
        "groups": groups,
        "max_total": sum(c.cdc_max_marks for c in components),
        "missing_components": [],
        "can_edit": False,
        "rows": [],
    }
    if selected_class is None or selected_subject is None:
        return render(request, "core/internal_marks.html", context)

    latest_by_component = {}
    for assessment in (
        Assessment.objects.filter(school_class=selected_class, subject=selected_subject)
        .order_by("date", "id")
    ):
        latest_by_component[assessment.component_id] = assessment

    missing_components = [c for c in components if c.pk not in latest_by_component]

    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied
        created = 0
        for comp in missing_components:
            Assessment.objects.create(
                school_class=selected_class,
                subject=selected_subject,
                component=comp,
                name=comp.name,
                date=timezone.localdate(),
                max_marks=comp.cdc_max_marks,
            )
            created += 1
        if created:
            messages.success(request, f"Created {created} CDC assessment(s).")
        query = urlencode({"class": selected_class.pk, "subject": selected_subject.pk})
        return HttpResponseRedirect(f"{reverse('internal_marks')}?{query}")

    enrollments = list(
        Enrollment.objects.filter(school_class=selected_class, is_active=True)
        .select_related("student")
        .order_by("roll_no", "id")
    )
    assessment_ids = [a.pk for a in latest_by_component.values()]
    score_lookup = {
        (s.student_id, s.assessment_id): s.marks_obtained
        for s in Score.objects.filter(
            student_id__in=[e.student_id for e in enrollments],
            assessment_id__in=assessment_ids,
        )
    }

    rows = []
    for enrollment in enrollments:
        cells = []
        total = 0.0
        missing = False
        for comp in components:
            assessment = latest_by_component.get(comp.pk)
            if assessment is None:
                cells.append(None)
                missing = True
                continue
            raw_marks = score_lookup.get((enrollment.student_id, assessment.pk))
            if raw_marks is None:
                cells.append(None)
                missing = True
            else:
                scaled = raw_marks / assessment.max_marks * comp.cdc_max_marks
                cells.append(scaled)
                total += scaled
        rows.append({
            "roll": enrollment.roll_no,
            "name": enrollment.student.full_name,
            "total": total,
            "missing": missing,
            "cells": cells,
        })

    context.update({
        "missing_components": missing_components,
        "can_edit": can_edit,
        "rows": rows,
    })
    return render(request, "core/internal_marks.html", context)
