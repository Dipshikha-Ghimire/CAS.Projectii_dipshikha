"""Manage data: add, change and delete records inside CAS (no Django admin needed).

One small set of views serves six "sections" (students, classes, subjects, topics,
assessments, teaching). Each section is described once in SECTIONS below.
"""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render

from .models import (Assessment, Enrollment, SchoolClass, Score, Student,
                     Subject, Teacher, TeachingAssignment, Topic)
from .views import log_audit, require_teacher


# ---------- Forms ----------

class StudentForm(forms.ModelForm):
    """A student's name plus the class and roll number (stored as an Enrollment)."""
    school_class = forms.ModelChoiceField(SchoolClass.objects.all(), label="Class")
    roll_no = forms.IntegerField(min_value=1, label="Roll number")

    class Meta:
        model = Student
        fields = ["full_name"]
        labels = {"full_name": "Full name"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enrollment = None
        if self.instance.pk:
            self.enrollment = self.instance.enrollments.order_by("-academic_year").first()
            if self.enrollment:
                self.initial["school_class"] = self.enrollment.school_class_id
                self.initial["roll_no"] = self.enrollment.roll_no

    def clean(self):
        data = super().clean()
        school_class, roll_no = data.get("school_class"), data.get("roll_no")
        if school_class and roll_no:
            year = self.enrollment.academic_year if self.enrollment else \
                Enrollment._meta.get_field("academic_year").default
            clash = Enrollment.objects.filter(school_class=school_class, academic_year=year, roll_no=roll_no)
            if self.instance.pk:
                clash = clash.exclude(student=self.instance)
            if clash.exists():
                self.add_error("roll_no", f"Roll number {roll_no} is already used in {school_class}.")
        return data

    def save(self, commit=True):
        student = super().save()
        values = {"school_class": self.cleaned_data["school_class"],
                  "roll_no": self.cleaned_data["roll_no"], "is_active": True}
        if self.enrollment:
            Enrollment.objects.filter(pk=self.enrollment.pk).update(**values)
        else:
            Enrollment.objects.create(student=student, **values)
        return student


class SchoolClassForm(forms.ModelForm):
    class Meta:
        model = SchoolClass
        fields = ["grade", "section"]

    def clean_section(self):
        return self.cleaned_data["section"].strip().upper()


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ["name"]


class TopicForm(forms.ModelForm):
    class Meta:
        model = Topic
        fields = ["subject", "grade", "name"]


class AssessmentForm(forms.ModelForm):
    class Meta:
        model = Assessment
        fields = ["school_class", "subject", "component", "name", "date", "max_marks", "topics"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "topics": forms.CheckboxSelectMultiple}

    def clean_max_marks(self):
        max_marks = self.cleaned_data["max_marks"]
        if self.instance.pk:
            too_high = Score.objects.filter(assessment=self.instance, marks_obtained__gt=max_marks).count()
            if too_high:
                raise forms.ValidationError(
                    f"{too_high} saved mark(s) are higher than {max_marks}. Correct those marks first.")
        return max_marks

    def clean(self):
        data = super().clean()
        subject = data.get("subject")
        for topic in data.get("topics", []):
            if subject and topic.subject_id != subject.pk:
                self.add_error("topics", f"'{topic.name}' belongs to {topic.subject}, not {subject}.")
        return data


class TeachingForm(forms.ModelForm):
    """The logged-in teacher says which class and subject they teach."""
    class Meta:
        model = TeachingAssignment
        fields = ["school_class", "subject"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        data = super().clean()
        if self.user and data.get("school_class") and data.get("subject"):
            if TeachingAssignment.objects.filter(teacher__user=self.user, school_class=data["school_class"],
                                                 subject=data["subject"]).exists():
                raise forms.ValidationError("You already teach this subject in this class.")
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.teacher, _ = Teacher.objects.get_or_create(
            user=self.user, defaults={"full_name": self.user.get_full_name() or self.user.get_username()})
        obj.save()
        return obj


# ---------- Sections ----------

def _class_of(student):
    enrollment = next(iter(student.enrollments.all()), None)
    return enrollment.school_class if enrollment else "-"


def _roll_of(student):
    enrollment = next(iter(student.enrollments.all()), None)
    return enrollment.roll_no if enrollment else "-"


class Section:
    def __init__(self, title, model, form, columns, queryset=None, can_edit=True, needs_user=False, hint=""):
        self.title, self.model, self.form, self.columns = title, model, form, columns
        self.queryset = queryset or (lambda request: model.objects.all())
        self.can_edit, self.needs_user, self.hint = can_edit, needs_user, hint


SECTIONS = {
    "students": Section(
        "Students", Student, StudentForm,
        [("Name", lambda o: o.full_name),
         ("Class", _class_of), ("Roll", _roll_of)],
        queryset=lambda r: Student.objects.prefetch_related("enrollments__school_class"),
        hint="Deleting a student also deletes that student's marks."),
    "classes": Section(
        "Classes", SchoolClass, SchoolClassForm,
        [("Class", str)],
        hint="A class that still has students cannot be deleted."),
    "subjects": Section(
        "Subjects", Subject, SubjectForm, [("Subject", lambda o: o.name)]),
    "topics": Section(
        "Topics", Topic, TopicForm,
        [("Topic", lambda o: o.name), ("Subject", lambda o: o.subject), ("Grade", lambda o: o.grade)],
        queryset=lambda r: Topic.objects.select_related("subject")),
    "assessments": Section(
        "Assessments", Assessment, AssessmentForm,
        [("Name", lambda o: o.name), ("Class", lambda o: o.school_class), ("Subject", lambda o: o.subject),
         ("Component", lambda o: o.component.name), ("Date", lambda o: o.date), ("Full marks", lambda o: o.max_marks)],
        queryset=lambda r: Assessment.objects.select_related("school_class", "subject", "component"),
        hint="Marks are entered on the dashboard. Deleting an assessment also deletes its marks."),
    "teaching": Section(
        "My teaching", TeachingAssignment, TeachingForm,
        [("Teacher", lambda o: o.teacher), ("Class", lambda o: o.school_class), ("Subject", lambda o: o.subject)],
        queryset=lambda r: TeachingAssignment.objects.select_related("teacher", "school_class", "subject")
        if r.user.is_superuser else
        TeachingAssignment.objects.filter(teacher__user=r.user).select_related("teacher", "school_class", "subject"),
        can_edit=False, needs_user=True,
        hint="You can enter marks only for the classes and subjects listed here."),
}


# ---------- Helpers ----------

def _section(key):
    if key not in SECTIONS:
        raise PermissionDenied
    return SECTIONS[key]


def _describe(form):
    return "; ".join(f"{name}={value}" for name, value in form.cleaned_data.items())


# ---------- Views ----------

@login_required
def manage_home(request):
    require_teacher(request.user)
    return redirect("manage_list", section="students")


@login_required
def manage_list(request, section):
    require_teacher(request.user)
    sec = _section(section)
    rows = [{"obj": obj, "cells": [fn(obj) for _, fn in sec.columns]} for obj in sec.queryset(request)]
    return render(request, "core/manage_list.html", {
        "sections": SECTIONS, "key": section, "sec": sec,
        "headers": [h for h, _ in sec.columns], "rows": rows})


@login_required
def manage_edit(request, section, pk=None):
    require_teacher(request.user)
    sec = _section(section)
    obj = get_object_or_404(sec.queryset(request), pk=pk) if pk else None
    if obj and not sec.can_edit:
        raise PermissionDenied
    old = str(obj) if obj else ""
    kwargs = {"user": request.user} if sec.needs_user else {}
    form = sec.form(request.POST or None, instance=obj, **kwargs)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        log_audit(request.user, "UPDATE" if obj else "CREATE", sec.model.__name__, saved.pk, old, _describe(form))
        messages.success(request, "Changes saved." if obj else "Added successfully.")
        return redirect("manage_list", section=section)
    return render(request, "core/manage_form.html", {
        "sections": SECTIONS, "key": section, "sec": sec, "form": form, "editing": obj})


@login_required
def manage_delete(request, section, pk):
    require_teacher(request.user)
    sec = _section(section)
    obj = get_object_or_404(sec.queryset(request), pk=pk)
    if request.method == "POST":
        text, obj_id = str(obj), obj.pk
        try:
            obj.delete()
        except ProtectedError:
            messages.error(request, f"'{text}' cannot be deleted because other records still depend on it. "
                                    "Move or delete those first.")
        else:
            log_audit(request.user, "DELETE", sec.model.__name__, obj_id, old_value=text)
            messages.success(request, f"Deleted '{text}'.")
        return redirect("manage_list", section=section)
    return render(request, "core/manage_delete.html", {
        "sections": SECTIONS, "key": section, "sec": sec, "obj": obj})
