"""Moodle-style Gradebook views: 4 fixed CDC categories, weighted items, and student breakdown."""
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .models import (
    Assessment,
    AssessmentComponent,
    Enrollment,
    SchoolClass,
    Score,
    Student,
    Subject,
    Topic,
)
from .services import calculate_category_marks
from .views import get_class_subject_context, log_audit, require_teacher

CATEGORY_ORDER = {
    "Class participation": 0,
    "Practical": 1,
    "Project work": 2,
    "Terminal exam": 3,
}


def _ordered_categories():
    return sorted(
        AssessmentComponent.objects.filter(name__in=CATEGORY_ORDER),
        key=lambda c: CATEGORY_ORDER[c.name],
    )


class GradebookItemForm(forms.ModelForm):
    """Form to add or edit one assessment item inside a category."""

    class Meta:
        model = Assessment
        fields = ["name", "date", "max_marks", "weight", "topics"]
        labels = {
            "max_marks": "Full marks",
            "weight": "Weight (%)",
            "topics": "Topics covered",
        }
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "topics": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, school_class=None, subject=None, component=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.school_class = school_class
        self.subject = subject
        self.component = component
        self.fields["topics"].required = False
        if school_class and subject:
            self.fields["topics"].queryset = Topic.objects.filter(
                subject=subject, grade=school_class.grade
            ).order_by("name")

    def clean_max_marks(self):
        max_marks = self.cleaned_data["max_marks"]
        if self.instance.pk:
            too_high = Score.objects.filter(
                assessment=self.instance, marks_obtained__gt=max_marks
            ).count()
            if too_high:
                raise forms.ValidationError(
                    f"{too_high} saved mark(s) are higher than {max_marks}. Correct those marks first."
                )
        return max_marks

    def clean_weight(self):
        weight = self.cleaned_data["weight"]
        siblings = Assessment.objects.filter(
            school_class=self.school_class,
            subject=self.subject,
            component=self.component,
        )
        if self.instance.pk:
            siblings = siblings.exclude(pk=self.instance.pk)
        existing_total = sum(a.weight for a in siblings)
        if existing_total + weight > 100.001:
            raise forms.ValidationError(
                f"Weights in {self.component.name} cannot exceed 100% (currently {existing_total:g}%)."
            )
        return weight

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.school_class = self.school_class
        obj.subject = self.subject
        obj.component = self.component
        if commit:
            obj.save()
            self.save_m2m()
        return obj


def _gradebook_url(school_class, subject):
    query = urlencode({"class": school_class.pk, "subject": subject.pk})
    return f"{reverse('internal_marks')}?{query}"


@login_required
def internal_marks(request):
    require_teacher(request.user)
    selection, _ = get_class_subject_context(request)
    selected_class = selection["selected_class"]
    selected_subject = selection["selected_subject"]

    categories = _ordered_categories()
    context = {
        **selection,
        "categories": [],
        "category_headers": categories,
        "max_total": sum(c.cdc_max_marks for c in categories),
        "rows": [],
    }
    if selected_class is None or selected_subject is None:
        return render(request, "core/internal_marks.html", context)

    items_by_cat = {c.pk: [] for c in categories}
    all_items = list(
        Assessment.objects.filter(
            school_class=selected_class,
            subject=selected_subject,
            component__in=categories,
        ).order_by("date", "id")
    )
    for item in all_items:
        items_by_cat[item.component_id].append(item)

    category_blocks = []
    for cat in categories:
        items = items_by_cat[cat.pk]
        weight_total = round(sum(i.weight for i in items), 2)
        category_blocks.append({
            "component": cat,
            "items": items,
            "weight_total": weight_total,
            "weight_ok": abs(weight_total - 100.0) <= 0.01,
        })

    enrollments = list(
        Enrollment.objects.filter(school_class=selected_class, is_active=True)
        .select_related("student")
        .order_by("roll_no", "id")
    )
    score_lookup = {
        (s.student_id, s.assessment_id): s.marks_obtained
        for s in Score.objects.filter(
            student_id__in=[e.student_id for e in enrollments],
            assessment_id__in=[i.pk for i in all_items],
        )
    }

    rows = []
    for enrollment in enrollments:
        cat_marks = []
        total = 0.0
        incomplete = False
        for cat in categories:
            marks, cat_incomplete = calculate_category_marks(
                items_by_cat[cat.pk], score_lookup, enrollment.student_id, cat.cdc_max_marks
            )
            cat_marks.append(marks)
            total += marks
            if cat_incomplete:
                incomplete = True
        rows.append({
            "student_id": enrollment.student_id,
            "roll": enrollment.roll_no,
            "name": enrollment.student.full_name,
            "cat_marks": cat_marks,
            "total": total,
            "total_pct": round(min(100.0, total / 25.0 * 100.0), 1),
            "incomplete": incomplete,
        })

    context.update({
        "categories": category_blocks,
        "rows": rows,
    })
    return render(request, "core/internal_marks.html", context)


@login_required
def gradebook_item_edit(request, component_id=None, pk=None):
    require_teacher(request.user)
    if pk is not None:
        item = get_object_or_404(
            Assessment.objects.select_related("school_class", "subject", "component"),
            pk=pk,
        )
        school_class, subject, component = item.school_class, item.subject, item.component
    else:
        item = None
        component = get_object_or_404(AssessmentComponent, pk=component_id)
        school_class = get_object_or_404(SchoolClass, pk=request.GET.get("class"))
        subject = get_object_or_404(Subject, pk=request.GET.get("subject"))

    old = str(item) if item else ""
    form = GradebookItemForm(
        request.POST or None,
        instance=item,
        school_class=school_class,
        subject=subject,
        component=component,
    )
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        log_audit(
            request.user,
            "UPDATE" if item else "CREATE",
            "Assessment",
            saved.pk,
            old,
            f"{saved.name}; max={saved.max_marks}; weight={saved.weight}",
        )
        messages.success(request, "Item saved." if item else "Item added.")
        return redirect(_gradebook_url(school_class, subject))

    return render(request, "core/gradebook_item_form.html", {
        "form": form,
        "item": item,
        "component": component,
        "school_class": school_class,
        "subject": subject,
        "cancel_url": _gradebook_url(school_class, subject),
    })


@login_required
def gradebook_item_delete(request, pk):
    require_teacher(request.user)
    item = get_object_or_404(
        Assessment.objects.select_related("school_class", "subject", "component"),
        pk=pk,
    )
    cancel_url = _gradebook_url(item.school_class, item.subject)
    if request.method == "POST":
        text, item_id = str(item), item.pk
        item.delete()
        log_audit(request.user, "DELETE", "Assessment", item_id, old_value=text)
        messages.success(request, f"Deleted '{text}'.")
        return redirect(cancel_url)
    return render(request, "core/gradebook_item_delete.html", {
        "item": item,
        "cancel_url": cancel_url,
    })


@login_required
def gradebook_student(request, student_id):
    require_teacher(request.user)
    student = get_object_or_404(Student, pk=student_id)
    selection, _ = get_class_subject_context(request)
    selected_class = selection["selected_class"]
    selected_subject = selection["selected_subject"]
    if selected_class is None or selected_subject is None:
        return redirect("internal_marks")

    categories = _ordered_categories()
    all_items = list(
        Assessment.objects.filter(
            school_class=selected_class,
            subject=selected_subject,
            component__in=categories,
        ).order_by("date", "id")
    )
    score_lookup = {
        (s.student_id, s.assessment_id): s.marks_obtained
        for s in Score.objects.filter(student=student, assessment_id__in=[i.pk for i in all_items])
    }

    breakdown = []
    grand_total = 0.0
    any_incomplete = False
    for cat in categories:
        cat_items = [i for i in all_items if i.component_id == cat.pk]
        cat_marks, cat_incomplete = calculate_category_marks(
            cat_items, score_lookup, student.pk, cat.cdc_max_marks
        )
        grand_total += cat_marks
        if cat_incomplete:
            any_incomplete = True
        item_rows = []
        for item in cat_items:
            raw = score_lookup.get((student.pk, item.pk))
            weighted = (
                round(cat.cdc_max_marks * (item.weight / 100.0) * (raw / item.max_marks), 2)
                if raw is not None
                else None
            )
            item_rows.append({
                "name": item.name,
                "date": item.date,
                "max_marks": item.max_marks,
                "weight": item.weight,
                "raw": raw,
                "weighted": weighted,
            })
        breakdown.append({
            "category": cat,
            "items": item_rows,
            "marks": cat_marks,
            "incomplete": cat_incomplete,
        })

    return render(request, "core/gradebook_student.html", {
        "student": student,
        "school_class": selected_class,
        "subject": selected_subject,
        "breakdown": breakdown,
        "total": grand_total,
        "max_total": sum(c.cdc_max_marks for c in categories),
        "incomplete": any_incomplete,
        "back_url": _gradebook_url(selected_class, selected_subject),
    })


@login_required
def category_detail(request, component_id):
    """Show one category's items and students' marks with inline save."""
    require_teacher(request.user)
    component = get_object_or_404(AssessmentComponent, pk=component_id)
    selection, can_enter_scores = get_class_subject_context(request)
    selected_class = selection["selected_class"]
    selected_subject = selection["selected_subject"]
    if selected_class is None or selected_subject is None:
        return redirect("dashboard")

    items = list(
        Assessment.objects.filter(
            school_class=selected_class,
            subject=selected_subject,
            component=component,
        ).order_by("date", "id")
    )
    enrollments = list(
        Enrollment.objects.filter(school_class=selected_class, is_active=True)
        .select_related("student")
        .order_by("roll_no", "id")
    )
    cat_url = (
        f"{reverse('category_detail', args=[component.pk])}"
        f"?class={selected_class.pk}&subject={selected_subject.pk}"
    )

    if request.method == "POST":
        if not can_enter_scores:
            raise PermissionDenied
        updates = []
        error = None
        for e in enrollments:
            for item in items:
                raw = request.POST.get(f"score_{e.student_id}_{item.pk}", "").strip()
                if raw == "":
                    continue
                try:
                    val = float(raw)
                except ValueError:
                    error = f"Enter a valid number for {e.student.full_name} ({item.name})."
                    break
                if val < 0 or val > item.max_marks:
                    error = f"Marks for {e.student.full_name} ({item.name}) must be between 0 and {item.max_marks:g}."
                    break
                updates.append((e.student, item, val))
            if error:
                break

        if error:
            messages.error(request, error)
        elif not updates:
            messages.error(request, "Enter marks for at least one student.")
        else:
            with transaction.atomic():
                for student, item, val in updates:
                    existing = Score.objects.filter(student=student, assessment=item).first()
                    old_val = str(existing.marks_obtained) if existing else ""
                    score, created = Score.objects.update_or_create(
                        student=student,
                        assessment=item,
                        defaults={"marks_obtained": val, "entered_by": request.user},
                    )
                    log_audit(
                        request.user,
                        "CREATE" if created else "UPDATE",
                        "Score",
                        score.pk,
                        old_value=old_val,
                        new_value=f"{val}/{item.max_marks}",
                    )
            messages.success(request, f"Saved {len(updates)} mark(s).")
            return HttpResponseRedirect(cat_url)

    score_lookup = {
        (s.student_id, s.assessment_id): s.marks_obtained
        for s in Score.objects.filter(
            student_id__in=[e.student_id for e in enrollments],
            assessment_id__in=[i.pk for i in items],
        )
    }
    rows = []
    for e in enrollments:
        cat_marks, incomplete = calculate_category_marks(
            items, score_lookup, e.student_id, component.cdc_max_marks
        )
        cells = [
            {"item": item, "value": score_lookup.get((e.student_id, item.pk))}
            for item in items
        ]
        rows.append({
            "roll": e.roll_no,
            "student": e.student,
            "cells": cells,
            "cat_marks": cat_marks,
            "incomplete": incomplete,
        })

    weight_total = round(sum(i.weight for i in items), 2)
    title = "Class participation & Attendance" if component.name == "Class participation" else component.name
    return render(request, "core/category_detail.html", {
        **selection,
        "component": component,
        "category_title": title,
        "items": items,
        "weight_total": weight_total,
        "weight_ok": abs(weight_total - 100.0) <= 0.01,
        "rows": rows,
        "can_enter_scores": can_enter_scores,
    })
