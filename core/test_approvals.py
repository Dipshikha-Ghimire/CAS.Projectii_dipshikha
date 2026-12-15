from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import Teacher

User = get_user_model()


class AdminApprovalTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "admin@example.com", "pass12345!")
        self.pending = User.objects.create_user("p@example.com", "p@example.com", "pass12345!", is_active=False)
        Teacher.objects.create(user=self.pending, full_name="Pending Teacher")
        self.client.force_login(self.admin)

    def test_teacher_accounts_page_is_removed(self):
        self.assertEqual(self.client.get("/accounts/approvals/").status_code, 404)
        self.assertNotContains(self.client.get("/"), "Teacher accounts")

    def test_superuser_can_approve_pending_account_via_django_admin_action(self):
        resp = self.client.post("/admin/auth/user/", {
            "action": "approve_accounts",
            "_selected_action": [str(self.pending.pk)],
        })
        self.assertEqual(resp.status_code, 302)
        self.pending.refresh_from_db()
        self.assertTrue(self.pending.is_active)

    def test_approved_teacher_can_log_in_with_email(self):
        self.client.post("/admin/auth/user/", {
            "action": "approve_accounts",
            "_selected_action": [str(self.pending.pk)],
        })
        self.client.logout()
        self.assertTrue(self.client.login(username="p@example.com", password="pass12345!"))

    def test_staff_non_superuser_cannot_access_admin_user_approval(self):
        staff_teacher = User.objects.create_user(
            "staff@example.com", "staff@example.com", "pass12345!", is_staff=True
        )
        Teacher.objects.create(user=staff_teacher, full_name="Staff Teacher")
        self.client.force_login(staff_teacher)
        self.assertEqual(self.client.get("/admin/auth/user/").status_code, 403)
