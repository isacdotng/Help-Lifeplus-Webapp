from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import AuditLog

User = get_user_model()


class AuditLogModelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='audit_admin1',
            email='audit_admin1@example.com', password='pw12345',
        )

    def test_default_ordering_is_newest_first(self):
        first = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='A')
        second = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='B')
        self.assertEqual(list(AuditLog.objects.all()), [second, first])

    def test_str_includes_action_actor_and_target(self):
        entry = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='Jane Guarantor')
        self.assertIn('Jane Guarantor', str(entry))
        self.assertIn('Admin User', str(entry))

    def test_actor_survives_as_null_when_user_is_deleted(self):
        entry = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='X')
        self.admin.delete()
        entry.refresh_from_db()
        self.assertIsNone(entry.actor)
