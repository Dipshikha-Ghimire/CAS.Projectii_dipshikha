"""Manage data: add, change and delete records inside CAS (no Django admin needed).

Sections shown as tabs: Classes (with Grade 9 / Grade 10 -> students),
Subjects (with Subject -> topics), Assessments, and My teaching.
Only superusers can add/edit/delete classes, sections and subjects.
"""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .models import (Assessment, Enrollment, SchoolClass, Score, Student,
                     Subject, Teacher, TeachingAssignment, Topic)
from .views import log_audit, require_teacher


# ---------- Forms ----------

class StudentForm(forms.ModelForm):
    """A student's name plus the class/section and roll number (stored as an Enrollment)."""
    school_class = forms.ModelChoiceField(SchoolClass.objects.all(), label="Section")
    roll_no = forms.IntegerField(min_value=1, label="Roll number")

    class Meta:
        model = Student
        fields = ["full_name"]
        labels = {"full_name": "Full name"}

    def __init__(self, *args, grade=None, **kwargs):
        super().__init__(*args, **kwargs)
        if grade is not None:
            self.fields["school_class"].queryset = SchoolClass.objects.filter(grade=grade)
            self.fields["school_class"].label_from_instance = lambda c: f"Section {c.section}"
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
        fields = ["grade", "name"]

    def __init__(self, *args, subject=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.subject = subject

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self.subject is not None:
            obj.subject = self.subject
        if commit:
            obj.save()
        return obj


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

class Section:
    def __init__(self, title, model, form, columns, queryset=None, can_edit=True,
                 needs_user=False, superuser_only_write=False, hint=""):
        self.title, self.model, self.form, self.columns = title, model, form, columns
        self.queryset = queryset or (lambda request: model.objects.all())
        self.can_edit, self.needs_user = can_edit, needs_user
        self.superuser_only_write, self.hint = superuser_only_write, hint


SECTIONS = {
    "classes": Section(
        "Classes", SchoolClass, SchoolClassForm,
        [("Grade", lambda o: f"Grade {o.grade}"), ("Section", lambda o: o.section)],
        superuser_only_write=True,
        hint="A class that still has students cannot be deleted."),
    "subjects": Section(
        "Subjects", Subject, SubjectForm, [("Subject", lambda o: o.name)],
        superuser_only_write=True),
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


def _check_write(user, sec):
    if sec.superuser_only_write and not user.is_superuser:
        raise PermissionDenied


def _describe(form):
    return "; ".join(f"{name}={value}" for name, value in form.cleaned_data.items())


def _valid_grade(grade):
    if grade not in (9, 10):
        raise Http404("Grade not found")
    return grade


# ---------- Section Views ----------

@login_required
def manage_home(request):
    require_teacher(request.user)
    return redirect("manage_list", section="classes")


@login_required
def manage_list(request, section):
    require_teacher(request.user)
    sec = _section(section)
    can_modify = (not sec.superuser_only_write) or request.user.is_superuser
    rows = [{"obj": obj, "cells": [fn(obj) for _, fn in sec.columns]} for obj in sec.queryset(request)]
    context = {
        "sections": SECTIONS,
        "key": section,
        "sec": sec,
        "can_modify": can_modify,
        "headers": [h for h, _ in sec.columns],
        "rows": rows,
    }
    if section == "classes":
        context["grades"] = [
            {
                "grade": g,
                "sections_count": SchoolClass.objects.filter(grade=g).count(),
                "students_count": Enrollment.objects.filter(school_class__grade=g, is_active=True).count(),
            }
            for g in (9, 10)
        ]
    return render(request, "core/manage_list.html", context)


@login_required
def manage_edit(request, section, pk=None):
    require_teacher(request.user)
    sec = _section(section)
    _check_write(request.user, sec)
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
        "sections": SECTIONS, "key": section, "title": sec.title,
        "form": form, "editing": obj, "cancel_url": reverse("manage_list", args=[section])})


@login_required
def manage_delete(request, section, pk):
    require_teacher(request.user)
    sec = _section(section)
    _check_write(request.user, sec)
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
        "sections": SECTIONS, "key": section, "hint": sec.hint,
        "obj": obj, "cancel_url": reverse("manage_list", args=[section])})


# ---------- Grade -> Students ----------

@login_required
def grade_students(request, grade):
    require_teacher(request.user)
    _valid_grade(grade)
    enrollments = (
        Enrollment.objects.filter(school_class__grade=grade, is_active=True)
        .select_related("student", "school_class")
        .order_by("school_class__section", "roll_no", "student__full_name")
    )
    return render(request, "core/grade_students.html", {
        "sections": SECTIONS,
        "key": "classes",
        "grade": grade,
        "enrollments": enrollments,
    })


@login_required
def grade_student_edit(request, grade, pk=None):
    require_teacher(request.user)
    _valid_grade(grade)
    student = get_object_or_404(Student, pk=pk, enrollments__school_class__grade=grade) if pk else None
    old = str(student) if student else ""
    form = StudentForm(request.POST or None, instance=student, grade=grade)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        log_audit(request.user, "UPDATE" if student else "CREATE", "Student", saved.pk, old, _describe(form))
        messages.success(request, "Changes saved." if student else "Added successfully.")
        return redirect("grade_students", grade=grade)
    return render(request, "core/manage_form.html", {
        "sections": SECTIONS, "key": "classes", "title": f"Grade {grade} Student",
        "form": form, "editing": student, "cancel_url": reverse("grade_students", args=[grade])})


@login_required
def grade_student_delete(request, grade, pk):
    require_teacher(request.user)
    _valid_grade(grade)
    student = get_object_or_404(Student, pk=pk, enrollments__school_class__grade=grade)
    if request.method == "POST":
        text, obj_id = str(student), student.pk
        student.delete()
        log_audit(request.user, "DELETE", "Student", obj_id, old_value=text)
        messages.success(request, f"Deleted '{text}'.")
        return redirect("grade_students", grade=grade)
    return render(request, "core/manage_delete.html", {
        "sections": SECTIONS, "key": "classes",
        "hint": "Deleting a student also deletes that student's marks.",
        "obj": student, "cancel_url": reverse("grade_students", args=[grade])})


# ---------- Subject -> Topics ----------

@login_required
def subject_topics(request, subject_id):
    require_teacher(request.user)
    subject = get_object_or_404(Subject, pk=subject_id)
    topics = Topic.objects.filter(subject=subject).order_by("grade", "name")
    return render(request, "core/subject_topics.html", {
        "sections": SECTIONS,
        "key": "subjects",
        "subject": subject,
        "topics": topics,
    })


@login_required
def subject_topic_edit(request, subject_id, pk=None):
    require_teacher(request.user)
    subject = get_object_or_404(Subject, pk=subject_id)
    topic = get_object_or_404(Topic, pk=pk, subject=subject) if pk else None
    old = str(topic) if topic else ""
    form = TopicForm(request.POST or None, instance=topic, subject=subject)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        log_audit(request.user, "UPDATE" if topic else "CREATE", "Topic", saved.pk, old, _describe(form))
        messages.success(request, "Changes saved." if topic else "Added successfully.")
        return redirect("subject_topics", subject_id=subject.pk)
    return render(request, "core/manage_form.html", {
        "sections": SECTIONS, "key": "subjects", "title": f"{subject.name} Topic",
        "form": form, "editing": topic, "cancel_url": reverse("subject_topics", args=[subject.pk])})


@login_required
def subject_topic_delete(request, subject_id, pk):
    require_teacher(request.user)
    subject = get_object_or_404(Subject, pk=subject_id)
    topic = get_object_or_404(Topic, pk=pk, subject=subject)
    if request.method == "POST":
        text, obj_id = str(topic), topic.pk
        topic.delete()
        log_audit(request.user, "DELETE", "Topic", obj_id, old_value=text)
        messages.success(request, f"Deleted '{text}'.")
        return redirect("subject_topics", subject_id=subject.pk)
    return render(request, "core/manage_delete.html", {
        "sections": SECTIONS, "key": "subjects", "hint": "",
        "obj": topic, "cancel_url": reverse("subject_topics", args=[subject.pk])})
