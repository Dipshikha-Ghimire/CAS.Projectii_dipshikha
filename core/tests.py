import random
from datetime import date
from statistics import mean

import unittest

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.forms import EmailAuthenticationForm
from core.models import Assessment, AssessmentComponent, Enrollment, SchoolClass, Score, Student, Subject

# pandas and scipy are only used to double-check our own maths. On a computer where
# Windows blocks their DLL files, those two checks are skipped and the rest still run.
try:
    import pandas as pd
except Exception:
    pd = None
try:
    from scipy.stats import theilslopes
except Exception:
    theilslopes = None

from core import analytics as an

# The planted students (same percentages as seed_demo.py)
PLANTED = {
    "01 Steady high": [78, 80, 76, 79, 81, 80],
    "02 Improving": [45, 48, 52, 57, 61, 66],
    "03 Declining": [82, 78, 73, 67, 60, 52],
    "04 Persistently low": [31, 33, 29, 32, 30, 31],
    "05 One bad day": [70, 72, 71, 73, 40, 72],
    "06 Insufficient": [62, 60, 64],
    "07 After extra class": [72, 66, 58, 50, 58, 67],
    "08 Stable middle": [55, 57, 54, 56, 55, 56],
}


class MethodsMatchLibraries(SimpleTestCase):
    @unittest.skipIf(theilslopes is None, "scipy is not available on this computer")
    def test_theil_sen_matches_scipy(self):
        random.seed(1)
        for _ in range(200):
            n = random.randint(2, 12)
            y = [random.uniform(0, 100) for _ in range(n)]
            expected = theilslopes(y, list(range(n)))[0]
            self.assertAlmostEqual(an.theil_sen_slope(y), expected, places=9)

    @unittest.skipIf(pd is None, "pandas is not available on this computer")
    def test_ewma_matches_pandas(self):
        random.seed(2)
        for alpha in (0.1, 0.3, 0.5):
            for _ in range(100):
                y = [random.uniform(0, 100) for _ in range(random.randint(1, 12))]
                expected = pd.Series(y).ewm(alpha=alpha, adjust=False).mean().tolist()
                for a, b in zip(an.ewma(y, alpha), expected):
                    self.assertAlmostEqual(a, b, places=9)

    def test_known_slope(self):
        self.assertEqual(an.theil_sen_slope([10, 12, 14, 16]), 2)
        self.assertIsNone(an.theil_sen_slope([50]))


class PlantedStudents(SimpleTestCase):
    def status(self, key, values=None):
        return an.classify(values or PLANTED[key])["status"]

    def test_declining_needs_attention(self):
        self.assertEqual(self.status("03 Declining"), an.NEEDS_ATTENTION)

    def test_persistently_low_is_found(self):
        self.assertEqual(self.status("04 Persistently low"), an.PERSISTENTLY_LOW)

    def test_one_bad_day_is_not_flagged(self):
        self.assertEqual(self.status("05 One bad day"), an.STABLE)

    def test_too_little_data(self):
        self.assertEqual(self.status("06 Insufficient"), an.INSUFFICIENT)

    def test_stable_students(self):
        for key in ("01 Steady high", "02 Improving", "08 Stable middle"):
            self.assertEqual(self.status(key), an.STABLE, key)

    def test_flagged_before_intervention_then_stable_after(self):
        values = PLANTED["07 After extra class"]
        self.assertEqual(an.classify(values[:4])["status"], an.NEEDS_ATTENTION)
        self.assertEqual(an.classify(values)["status"], an.STABLE)

    def test_baseline_excludes_latest_score(self):
        y = [60, 60, 60, 60, 20]
        result = an.classify(y)
        self.assertAlmostEqual(result["ewma_previous"], 60)   # not pulled down by the 20

    def test_settings_are_configurable(self):
        y = PLANTED["04 Persistently low"]
        self.assertEqual(an.classify(y, low_score_threshold=20)["status"], an.STABLE)
        self.assertEqual(an.classify(y, min_assessments=10)["status"], an.INSUFFICIENT)


class Recovery(SimpleTestCase):
    def test_class_adjusted_recovery(self):
        n_tests = 6
        class_means = []
        for i in range(n_tests):
            class_means.append(mean(v[i] for v in PLANTED.values() if len(v) > i))
        r = an.recovery(PLANTED["07 After extra class"], class_means, start_index=4, window=2)
        self.assertTrue(r["ready"])
        self.assertAlmostEqual(r["pre"], 54)
        self.assertAlmostEqual(r["post"], 62.5)
        self.assertAlmostEqual(r["change"], 8.5)
        self.assertAlmostEqual(r["adjusted"], r["change"] - r["class_change"])

    def test_not_enough_scores_after(self):
        r = an.recovery([50, 50, 50, 50, 60], [50] * 5, start_index=4, window=2)
        self.assertFalse(r["ready"])

    def test_no_improvement_label(self):
        r = an.recovery([60, 60, 50, 50], [60, 60, 60, 60], start_index=2, window=2)
        self.assertEqual(r["label"], "Score did not improve after the intervention.")

    def test_flat_score_is_not_called_improved(self):
        # the student stays flat while the class dips: adjusted change is positive, but nothing improved
        r = an.recovery([36, 38, 34, 35, 37, 35], [60, 60, 60, 59, 59, 59], start_index=3, window=2)
        self.assertAlmostEqual(r["change"], 0)
        self.assertGreater(r["adjusted"], 0)
        self.assertEqual(r["label"], "Score did not improve after the intervention.")


class EmailAuthentication(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="teacher",
            email="teacher@example.com",
            password="SecurePass123!",
        )

    def test_login_page_uses_email_input(self):
        response = self.client.get("/accounts/login/")
        self.assertContains(response, 'type="email"')
        self.assertContains(response, 'autocomplete="current-password"')

    def test_authenticates_with_email(self):
        form = EmailAuthenticationForm(
            data={"username": "teacher@example.com", "password": "SecurePass123!"}
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.get_user(), self.user)

    def test_rejects_malformed_email(self):
        form = EmailAuthenticationForm(
            data={"username": "not-an-email", "password": "SecurePass123!"}
        )
        self.assertFalse(form.is_valid())
        self.assertIn("username", form.errors)

    def test_rejects_incorrect_password(self):
        form = EmailAuthenticationForm(
            data={"username": "teacher@example.com", "password": "incorrect"}
        )
        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())


class DashboardScoreEntry(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_superuser(
            username="demo-teacher",
            email="demo-teacher@example.com",
            password="SecurePass123!",
        )
        self.client.force_login(self.user)
        self.school_class = SchoolClass.objects.create(grade=9, section="A")
        self.subject = Subject.objects.create(name="Score Test Mathematics")
        self.component = AssessmentComponent.objects.create(
            name="Score Test Terminal Performance", cdc_max_marks=12, used_for_trajectory=True
        )
        self.assessment = Assessment.objects.create(
            school_class=self.school_class,
            subject=self.subject,
            component=self.component,
            name="Unit Test 1",
            date=date(2026, 9, 7),
            max_marks=20,
        )
        self.student = Student.objects.create(full_name="Demo Student")
        Enrollment.objects.create(
            student=self.student, school_class=self.school_class, roll_no=1
        )
        self.url = (
            f"{reverse('dashboard')}?class={self.school_class.pk}"
            f"&subject={self.subject.pk}&assessment={self.assessment.pk}"
        )

    def test_saving_marks_updates_existing_score(self):
        first_response = self.client.post(
            self.url,
            {"assessment_id": self.assessment.pk, f"marks_{self.student.pk}": "15"},
        )
        self.assertEqual(first_response.status_code, 302)
        score = Score.objects.get(student=self.student, assessment=self.assessment)
        self.assertEqual(score.marks_obtained, 15)
        self.assertEqual(score.entered_by, self.user)

        updated_response = self.client.post(
            self.url,
            {"assessment_id": self.assessment.pk, f"marks_{self.student.pk}": "10"},
        )
        self.assertEqual(updated_response.status_code, 302)
        self.assertEqual(Score.objects.filter(student=self.student, assessment=self.assessment).count(), 1)
        self.assertEqual(
            Score.objects.get(student=self.student, assessment=self.assessment).marks_obtained, 10
        )

        dashboard_response = self.client.get(self.url)
        rows = dashboard_response.context["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Demo Student")
        self.assertAlmostEqual(rows[0]["latest"], 50)

    def test_dashboard_excludes_scores_without_active_enrollment(self):
        Score.objects.create(
            student=self.student,
            assessment=self.assessment,
            marks_obtained=10,
        )
        unenrolled_student = Student.objects.create(full_name="Unenrolled Student")
        Score.objects.create(
            student=unenrolled_student,
            assessment=self.assessment,
            marks_obtained=20,
        )

        response = self.client.get(self.url)
        rows = response.context["rows"]
        self.assertEqual([row["name"] for row in rows], ["Demo Student"])
        self.assertAlmostEqual(rows[0]["latest"], 50)

    def test_marks_above_assessment_maximum_are_not_saved(self):
        response = self.client.post(
            self.url,
            {"assessment_id": self.assessment.pk, f"marks_{self.student.pk}": "21"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Score.objects.exists())

    def test_blank_submission_is_rejected(self):
        response = self.client.post(self.url, {"assessment_id": self.assessment.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Score.objects.exists())


class SignUpAndApproval(TestCase):
    good = {"first_name": "Sita", "last_name": "Rai", "email": "Sita@School.edu.np",
            "password1": "Kathmandu-2026-ok", "password2": "Kathmandu-2026-ok"}

    def test_signup_page_loads_and_login_links_to_it(self):
        self.assertEqual(self.client.get(reverse("signup")).status_code, 200)
        self.assertContains(self.client.get(reverse("login")), reverse("signup"))

    def test_signup_creates_inactive_teacher_account(self):
        response = self.client.post(reverse("signup"), self.good)
        self.assertRedirects(response, reverse("login"))
        user = get_user_model().objects.get(email="sita@school.edu.np")      # stored in lower case
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password("Kathmandu-2026-ok"))
        self.assertEqual(user.teacher.full_name, "Sita Rai")

    def test_bad_email_is_rejected(self):
        response = self.client.post(reverse("signup"), {**self.good, "email": "not-an-email"})
        self.assertContains(response, "Enter a valid email address")
        self.assertFalse(get_user_model().objects.filter(first_name="Sita").exists())

    def test_duplicate_email_is_rejected_ignoring_case(self):
        get_user_model().objects.create_user("a", "sita@school.edu.np", "x")
        response = self.client.post(reverse("signup"), self.good)
        self.assertContains(response, "already exists")

    def test_password_rules(self):
        mismatch = self.client.post(reverse("signup"), {**self.good, "password2": "Different-pass-9"})
        self.assertContains(mismatch, "do not match")
        simple = self.client.post(reverse("signup"), {**self.good, "password1": "1234", "password2": "1234"})
        self.assertRedirects(simple, reverse("login"))

    def test_pending_account_sees_approval_message_then_can_log_in(self):
        self.client.post(reverse("signup"), self.good)
        credentials = {"username": "sita@school.edu.np", "password": "Kathmandu-2026-ok"}
        self.assertContains(self.client.post(reverse("login"), credentials), "waiting for administrator approval")
        get_user_model().objects.filter(email="sita@school.edu.np").update(is_active=True)
        self.assertRedirects(self.client.post(reverse("login"), credentials), "/", fetch_redirect_response=False)

    def test_wrong_password_on_pending_account_gives_no_hint(self):
        self.client.post(reverse("signup"), self.good)
        response = self.client.post(reverse("login"), {"username": "sita@school.edu.np", "password": "wrong"})
        self.assertNotContains(response, "waiting for administrator")


class InternalMarksViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin-internal", email="admin-internal@example.com", password="pass"
        )
        self.client.force_login(self.user)
        self.cls = SchoolClass.objects.create(grade=9, section="B")
        self.subject, _ = Subject.objects.get_or_create(name="Science")
        self.student = Student.objects.create(full_name="Rina Shrestha")
        Enrollment.objects.create(student=self.student, school_class=self.cls, roll_no=1)

    def test_internal_marks_populates_class_and_subject_dropdowns_and_creates_missing(self):
        resp = self.client.get(reverse("internal_marks"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, str(self.cls))
        self.assertContains(resp, self.subject.name)
        self.assertEqual(resp.context["selected_class"], self.cls)
        self.assertEqual(resp.context["selected_subject"], Subject.objects.first())

        url = f"{reverse('internal_marks')}?class={self.cls.pk}&subject={self.subject.pk}"
        post_resp = self.client.post(url)
        self.assertEqual(post_resp.status_code, 302)
        self.assertEqual(
            Assessment.objects.filter(school_class=self.cls, subject=self.subject).count(),
            AssessmentComponent.objects.filter(cdc_max_marks__gt=0).count(),
        )
        sheet_resp = self.client.get(url)
        self.assertContains(sheet_resp, "Rina Shrestha")


class ProfileMenuTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="teacher@example.com",
            email="teacher@example.com",
            password="old-password",
            first_name="Sita",
            last_name="Rai",
        )
        from core.models import Teacher
        Teacher.objects.create(user=self.user, full_name="Sita Rai")
        self.client.force_login(self.user)

    def test_header_has_profile_dropdown_with_profile_settings_logout(self):
        resp = self.client.get(reverse("dashboard"))
        self.assertContains(resp, '<details class="profile-menu">')
        self.assertContains(resp, reverse("profile"))
        self.assertContains(resp, reverse("settings"))
        self.assertContains(resp, reverse("logout"))

    def test_profile_page_shows_name_email_and_role(self):
        resp = self.client.get(reverse("profile"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Sita Rai")
        self.assertContains(resp, "teacher@example.com")
        self.assertContains(resp, "Teacher")

    def test_settings_changes_password(self):
        resp = self.client.post(
            reverse("settings"),
            {
                "old_password": "old-password",
                "new_password1": "new-password",
                "new_password2": "new-password",
            },
        )
        self.assertRedirects(resp, reverse("settings_done"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("new-password"))