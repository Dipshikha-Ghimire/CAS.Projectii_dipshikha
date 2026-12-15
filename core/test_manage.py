from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (Assessment, AssessmentComponent, AuditLog, Enrollment, SchoolClass,
                     Score, Student, Subject, Teacher)

User = get_user_model()


class ManageDataTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("t@example.com", "t@example.com", "pass12345!")
        Teacher.objects.create(user=self.user, full_name="Test Teacher")
        self.client.force_login(self.user)
        self.cls = SchoolClass.objects.create(grade=9, section="A")
        self.subject = Subject.objects.create(name="Maths")

    def test_non_teacher_is_forbidden(self):
        other = User.objects.create_user("p@example.com", "p@example.com", "pass12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("manage_list", args=["students"])).status_code, 403)

    def test_add_student_creates_enrollment_and_audit_log(self):
        resp = self.client.post(reverse("manage_add", args=["students"]),
                                {"full_name": "Sita Rai", "school_class": self.cls.pk, "roll_no": 1})
        self.assertRedirects(resp, reverse("manage_list", args=["students"]))
        student = Student.objects.get(full_name="Sita Rai")
        self.assertEqual(student.enrollments.get().roll_no, 1)
        self.assertTrue(AuditLog.objects.filter(action="CREATE", model_name="Student").exists())

    def test_duplicate_roll_number_is_rejected(self):
        first = Student.objects.create(full_name="A")
        Enrollment.objects.create(student=first, school_class=self.cls, roll_no=1)
        resp = self.client.post(reverse("manage_add", args=["students"]),
                                {"full_name": "B", "school_class": self.cls.pk, "roll_no": 1})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "already used")
        self.assertFalse(Student.objects.filter(full_name="B").exists())

    def test_edit_student_changes_name_and_roll(self):
        s = Student.objects.create(full_name="Old")
        Enrollment.objects.create(student=s, school_class=self.cls, roll_no=1)
        self.client.post(reverse("manage_edit", args=["students", s.pk]),
                         {"full_name": "New", "school_class": self.cls.pk, "roll_no": 5})
        s.refresh_from_db()
        self.assertEqual(s.full_name, "New")
        self.assertEqual(s.enrollments.get().roll_no, 5)

    def test_delete_needs_post_and_removes_student(self):
        s = Student.objects.create(full_name="Gone")
        url = reverse("manage_delete", args=["students", s.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertTrue(Student.objects.filter(pk=s.pk).exists())
        self.client.post(url)
        self.assertFalse(Student.objects.filter(pk=s.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="DELETE").exists())

    def test_class_with_students_cannot_be_deleted(self):
        s = Student.objects.create(full_name="X")
        Enrollment.objects.create(student=s, school_class=self.cls, roll_no=1)
        resp = self.client.post(reverse("manage_delete", args=["classes", self.cls.pk]), follow=True)
        self.assertTrue(SchoolClass.objects.filter(pk=self.cls.pk).exists())
        self.assertContains(resp, "cannot be deleted")

    def test_assessment_full_marks_cannot_drop_below_saved_marks(self):
        comp = AssessmentComponent.objects.first()
        a = Assessment.objects.create(school_class=self.cls, subject=self.subject, component=comp,
                                      name="Unit Test 1", date=date(2026, 12, 1), max_marks=20)
        s = Student.objects.create(full_name="S")
        Score.objects.create(student=s, assessment=a, marks_obtained=18)
        resp = self.client.post(reverse("manage_edit", args=["assessments", a.pk]),
                                {"school_class": self.cls.pk, "subject": self.subject.pk,
                                 "component": comp.pk, "name": "Unit Test 1",
                                 "date": "2026-12-01", "max_marks": 10})
        self.assertContains(resp, "higher than")
        a.refresh_from_db()
        self.assertEqual(a.max_marks, 20)

    def test_teacher_can_add_own_teaching_assignment_once(self):
        url = reverse("manage_add", args=["teaching"])
        data = {"school_class": self.cls.pk, "subject": self.subject.pk}
        self.client.post(url, data)
        resp = self.client.post(url, data)
        self.assertContains(resp, "already teach")
        self.assertEqual(self.user.teacher.teachingassignment_set.count(), 1)

    def test_unknown_section_is_refused(self):
        self.assertEqual(self.client.get("/manage/nothing/").status_code, 403)
