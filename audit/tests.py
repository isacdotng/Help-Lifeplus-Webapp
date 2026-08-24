from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import AuditLog
from .services import log_action, log_status_transition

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


class LogActionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='audit_admin2',
            email='audit_admin2@example.com', password='pw12345',
        )
        self.target = User.objects.create_user(
            first_name='Target', last_name='Member', username='audit_target1',
            email='audit_target1@example.com', password='pw12345',
        )

    def test_log_action_creates_entry_with_target_repr_snapshot(self):
        log_action(self.admin, 'guarantor_verified', self.target, description='note')

        entry = AuditLog.objects.get()
        self.assertEqual(entry.actor, self.admin)
        self.assertEqual(entry.action, 'guarantor_verified')
        self.assertEqual(entry.target, self.target)
        self.assertEqual(entry.target_repr, str(self.target))
        self.assertEqual(entry.description, 'note')


class LogStatusTransitionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='audit_admin3',
            email='audit_admin3@example.com', password='pw12345',
        )

    def test_logs_when_status_becomes_approved(self):
        self.admin.status = 'approved'  # duck-typed for this test; obj only needs .pk/.status
        log_status_transition(
            self.admin, 'pending', self.admin,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
        )
        self.assertEqual(AuditLog.objects.count(), 1)
        self.assertEqual(AuditLog.objects.get().action, 'loan_transaction_approved')

    def test_logs_when_status_becomes_rejected(self):
        self.admin.status = 'rejected'
        log_status_transition(
            self.admin, 'pending', self.admin,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
        )
        self.assertEqual(AuditLog.objects.get().action, 'loan_transaction_rejected')

    def test_no_op_when_status_unchanged(self):
        self.admin.status = 'pending'
        log_status_transition(
            self.admin, 'pending', self.admin,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
        )
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_no_op_when_new_status_is_neither_approved_nor_rejected(self):
        self.admin.status = 'disbursed'
        log_status_transition(
            self.admin, 'under_review', self.admin,
            approved_action='loan_application_approved',
            rejected_action='loan_application_rejected',
        )
        self.assertEqual(AuditLog.objects.count(), 0)
