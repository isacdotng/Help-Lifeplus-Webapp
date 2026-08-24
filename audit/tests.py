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


from django.urls import reverse

from .services import log_action


def make_staff_user(email, role=User.ADMIN, is_staff=True):
    user = User.objects.create_user(
        first_name='Test', last_name='User', username=email.split('@')[0],
        email=email, password='pw12345',
    )
    user.role = role
    user.is_active = True
    user.is_staff = is_staff
    user.save()
    return user


class AdminAuditLogListViewTests(TestCase):
    def setUp(self):
        self.admin = make_staff_user('audit_listadmin@example.com', role=User.ADMIN, is_staff=True)
        self.member = make_staff_user('audit_listmember@example.com', role=User.MEMBER, is_staff=False)
        log_action(self.admin, 'guarantor_verified', self.admin, description='first')
        log_action(self.admin, 'membership_application_approved', self.member, description='second')

    def test_non_admin_cannot_view_audit_log(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertNotEqual(response.status_code, 200)

    def test_anonymous_user_cannot_view_audit_log(self):
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertNotEqual(response.status_code, 200)

    def test_admin_sees_all_entries(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['audit_logs']), 2)

    def test_filter_by_action(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('audit:admin_audit_log_list'), {'action': 'guarantor_verified'})
        entries = list(response.context['audit_logs'])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].action, 'guarantor_verified')

    def test_pagination_controls_render_when_multiple_pages(self):
        for _ in range(26):
            log_action(self.admin, 'guarantor_verified', self.admin, description='bulk')
        self.client.force_login(self.admin)
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'page=2')
