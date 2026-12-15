from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (Assessment, AssessmentComponent, AuditLog, Enrollment, SchoolClass,
                     Score, Student, Subject, Teacher, Topic)

User = get_user_model()


class ManageDataTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("t@example.com", "t@example.com", "pass12345!")
        Teacher.objects.create(user=self.user, full_name="Test Teacher")
        self.admin = User.objects.create_superuser("admin", "admin@example.com", "pass12345!")
        self.client.force_login(self.user)
        self.cls = SchoolClass.objects.create(grade=9, section="A")
        self.subject = Subject.objects.create(name="Maths")

    def test_non_teacher_is_forbidden(self):
        other = User.objects.create_user("p@example.com", "p@example.com", "pass12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("manage_list", args=["classes"])).status_code, 403)
        self.assertEqual(self.client.get(reverse("grade_students", args=[9])).status_code, 403)
        self.assertEqual(self.client.get(reverse("subject_topics", args=[self.subject.pk])).status_code, 403)

    def test_no_separate_students_or_topics_tabs(self):
        resp = self.client.get(reverse("manage_list", args=["classes"]))
        self.assertNotContains(resp, "/manage/students/")
        self.assertNotContains(resp, "/manage/topics/")
        self.assertEqual(self.client.get("/manage/students/").status_code, 403)
        self.assertEqual(self.client.get("/manage/topics/").status_code, 403)

    def test_classes_page_lists_grades_and_grade_shows_students(self):
        s = Student.objects.create(full_name="Asha Gurung")
        Enrollment.objects.create(student=s, school_class=self.cls, roll_no=4)
        classes_resp = self.client.get(reverse("manage_list", args=["classes"]))
        self.assertContains(classes_resp, reverse("grade_students", args=[9]))
        self.assertContains(classes_resp, reverse("grade_students", args=[10]))

        grade_resp = self.client.get(reverse("grade_students", args=[9]))
        self.assertContains(grade_resp, "Asha Gurung")
        self.assertContains(grade_resp, "A")
        self.assertContains(grade_resp, "4")

    def test_teacher_add_edit_delete_student_under_grade(self):
        resp = self.client.post(
            reverse("grade_student_add", args=[9]),
            {"full_name": "Sita Rai", "school_class": self.cls.pk, "roll_no": 1},
        )
        self.assertRedirects(resp, reverse("grade_students", args=[9]))
        student = Student.objects.get(full_name="Sita Rai")
        self.assertEqual(student.enrollments.get().roll_no, 1)
        self.assertTrue(AuditLog.objects.filter(action="CREATE", model_name="Student").exists())

        self.client.post(
            reverse("grade_student_edit", args=[9, student.pk]),
            {"full_name": "Sita Karki", "school_class": self.cls.pk, "roll_no": 5},
        )
        student.refresh_from_db()
        self.assertEqual(student.full_name, "Sita Karki")
        self.assertEqual(student.enrollments.get().roll_no, 5)

        del_url = reverse("grade_student_delete", args=[9, student.pk])
        self.assertEqual(self.client.get(del_url).status_code, 200)
        self.client.post(del_url)
        self.assertFalse(Student.objects.filter(pk=student.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="DELETE", model_name="Student").exists())

    def test_duplicate_roll_number_is_rejected(self):
        first = Student.objects.create(full_name="A")
        Enrollment.objects.create(student=first, school_class=self.cls, roll_no=1)
        resp = self.client.post(
            reverse("grade_student_add", args=[9]),
            {"full_name": "B", "school_class": self.cls.pk, "roll_no": 1},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "already used")
        self.assertFalse(Student.objects.filter(full_name="B").exists())

    def test_teacher_subjects_and_topics_crud(self):
        subj_resp = self.client.get(reverse("manage_list", args=["subjects"]))
        self.assertContains(subj_resp, reverse("subject_topics", args=[self.subject.pk]))

        add_resp = self.client.post(
            reverse("subject_topic_add", args=[self.subject.pk]),
            {"grade": 9, "name": "Algebra"},
        )
        self.assertRedirects(add_resp, reverse("subject_topics", args=[self.subject.pk]))
        topic = Topic.objects.get(subject=self.subject, name="Algebra")

        self.client.post(
            reverse("subject_topic_edit", args=[self.subject.pk, topic.pk]),
            {"grade": 10, "name": "Linear Algebra"},
        )
        topic.refresh_from_db()
        self.assertEqual(topic.grade, 10)
        self.assertEqual(topic.name, "Linear Algebra")

        self.client.post(reverse("subject_topic_delete", args=[self.subject.pk, topic.pk]))
        self.assertFalse(Topic.objects.filter(pk=topic.pk).exists())

    def test_teacher_cannot_modify_classes_or_subjects_and_buttons_hidden(self):
        for section, pk in [("classes", self.cls.pk), ("subjects", self.subject.pk)]:
            list_resp = self.client.get(reverse("manage_list", args=[section]))
            self.assertNotContains(list_resp, reverse("manage_add", args=[section]))
            self.assertNotContains(list_resp, reverse("manage_edit", args=[section, pk]))
            self.assertNotContains(list_resp, reverse("manage_delete", args=[section, pk]))
            self.assertEqual(self.client.get(reverse("manage_add", args=[section])).status_code, 403)
            self.assertEqual(self.client.get(reverse("manage_edit", args=[section, pk])).status_code, 403)
            self.assertEqual(self.client.get(reverse("manage_delete", args=[section, pk])).status_code, 403)

    def test_superuser_can_modify_classes_and_subjects(self):
        self.client.force_login(self.admin)
        classes_resp = self.client.get(reverse("manage_list", args=["classes"]))
        self.assertContains(classes_resp, reverse("manage_add", args=["classes"]))
        self.client.post(reverse("manage_add", args=["classes"]), {"grade": 9, "section": "b"})
        self.assertTrue(SchoolClass.objects.filter(grade=9, section="B").exists())

        subjects_resp = self.client.get(reverse("manage_list", args=["subjects"]))
        self.assertContains(subjects_resp, reverse("manage_add", args=["subjects"]))
        self.client.post(reverse("manage_add", args=["subjects"]), {"name": "Opt Maths"})
        self.assertTrue(Subject.objects.filter(name="Opt Maths").exists())

    def test_class_with_students_cannot_be_deleted(self):
        self.client.force_login(self.admin)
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
