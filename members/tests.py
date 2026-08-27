from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .models import Member, MembershipApplication, PaymentVerification

User = get_user_model()


def make_image(name='test.png'):
    buf = BytesIO()
    Image.new('RGB', (1, 1)).save(buf, format='PNG')
    buf.seek(0)
    return SimpleUploadedFile(name, buf.read(), content_type='image/png')


def make_user(email, role=User.MEMBER, is_staff=False, **overrides):
    defaults = dict(
        first_name='Test', last_name='User', username=email.split('@')[0],
        email=email, password='pw12345',
    )
    defaults.update(overrides)
    user = User.objects.create_user(**defaults)
    user.role = role
    user.is_active = True
    user.is_staff = is_staff
    user.save()
    return user


def form_post_data(instance):
    """model_to_dict(), with None values dropped -- the test client can't
    encode None as multipart POST data, and omitting an optional field is
    equivalent to it being blank."""
    return {k: v for k, v in model_to_dict(instance).items() if v is not None}


def make_application(user, **overrides):
    defaults = dict(
        user=user,
        full_name='Test User',
        date_of_birth='1990-01-01',
        state_of_origin='Lagos',
        state_of_residence='Lagos',
        profession='Trader',
        phone_number='+2348012345678',
        email=user.email,
        profile_picture=make_image(),
        bank_name='ACCESS',
        account_name='Test User',
        account_number='1234567890',
        savings_type='MONTHLY',
        next_of_kin_name='Kin',
        next_of_kin_relationship='Sister',
        next_of_kin_phone='+2348012345678',
        how_did_you_hear='Friend',
    )
    defaults.update(overrides)
    return MembershipApplication.objects.create(**defaults)


class PaymentVerificationSignalTests(TestCase):
    """Bug: signals.py referenced registration_fee_paid/welfare_fee_paid,
    fields that don't exist on MembershipApplication -> AttributeError on
    every PaymentVerification save."""

    def setUp(self):
        self.user = make_user('jane@example.com')
        self.application = make_application(self.user)

    def test_payment_completed_only_after_both_fee_types_verified(self):
        PaymentVerification.objects.create(
            application=self.application,
            payment_type='REGISTRATION',
            amount=Decimal('1000'),
            payment_proof=make_image('reg.png'),
            verified=True,
        )
        self.application.refresh_from_db()
        self.assertFalse(self.application.payment_completed)

        PaymentVerification.objects.create(
            application=self.application,
            payment_type='WELFARE',
            amount=Decimal('1000'),
            payment_proof=make_image('welfare.png'),
            verified=True,
        )
        self.application.refresh_from_db()
        self.assertTrue(self.application.payment_completed)

    def test_unverified_payment_does_not_mark_completed(self):
        PaymentVerification.objects.create(
            application=self.application,
            payment_type='REGISTRATION',
            amount=Decimal('1000'),
            payment_proof=make_image('reg.png'),
            verified=False,
        )
        self.application.refresh_from_db()
        self.assertFalse(self.application.payment_completed)


class ReviewApplicationApprovalTests(TestCase):
    """Bug: review_application's approve branch read
    application.registration_payment_proof / welfare_payment_proof, fields
    that don't exist on the model -> AttributeError on every approve click."""

    def setUp(self):
        self.admin = make_user('admin@example.com', role=User.ADMIN, is_staff=True)
        self.applicant = make_user('applicant@example.com')
        self.application = make_application(self.applicant)
        # Simulate a payment proof already uploaded/entered via the admin
        # inline (PaymentVerificationInline on MembershipApplicationAdmin),
        # awaiting verification.
        PaymentVerification.objects.create(
            application=self.application,
            payment_type='REGISTRATION',
            amount=Decimal('1000'),
            payment_proof=make_image('reg.png'),
            verified=False,
        )
        PaymentVerification.objects.create(
            application=self.application,
            payment_type='WELFARE',
            amount=Decimal('1000'),
            payment_proof=make_image('welfare.png'),
            verified=False,
        )

    def test_approve_verifies_pending_payments_and_creates_member(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])

        response = self.client.post(url, {'action': 'approve'})

        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'APPROVED')
        self.assertTrue(self.application.payment_completed)
        self.assertTrue(
            PaymentVerification.objects.filter(application=self.application, verified=False).count() == 0
        )
        self.assertTrue(Member.objects.filter(user=self.applicant).exists())

    def test_approve_with_already_completed_payment_still_creates_member(self):
        # Paystack combined-payment path: payment_completed already True,
        # no PaymentVerification rows pending.
        PaymentVerification.objects.filter(application=self.application).delete()
        self.application.payment_completed = True
        self.application.save()

        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        response = self.client.post(url, {'action': 'approve'})

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Member.objects.filter(user=self.applicant).exists())


class AdminAjaxViewTests(TestCase):
    """Bug: request.is_ajax() was removed in Django 3.1+, and render_to_string
    was used without being imported -> both crash the AJAX branches of the
    admin update/delete views."""

    def setUp(self):
        self.admin = make_user('admin2@example.com', role=User.ADMIN, is_staff=True)
        self.applicant = make_user('applicant2@example.com')
        self.application = make_application(self.applicant)
        self.member = Member.objects.create(user=self.applicant, application=self.application)
        self.member.refresh_from_db()  # matches UpdateView.get_object(), a fresh DB read
        self.client.force_login(self.admin)

    def test_member_update_ajax(self):
        url = reverse('members:admin_member_update', args=[self.member.pk])
        data = form_post_data(self.member)
        response = self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)

    def test_member_delete_ajax(self):
        url = reverse('members:admin_member_delete', args=[self.member.pk])
        response = self.client.post(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)
        self.assertFalse(Member.objects.filter(pk=self.member.pk).exists())

    def test_application_update_ajax(self):
        url = reverse('members:admin_application_update', args=[self.application.pk])
        data = form_post_data(self.application)
        response = self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)

    def test_application_delete_ajax(self):
        # Detach the member first, application FK is SET_NULL on delete.
        another_app = make_application(make_user('applicant3@example.com'))
        url = reverse('members:admin_application_delete', args=[another_app.pk])
        response = self.client.post(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)


class AdminSearchTests(TestCase):
    """Bug: models.Q was used in get_queryset() without `models` being
    imported -> NameError on any ?search= admin list request."""

    def setUp(self):
        self.admin = make_user('admin3@example.com', role=User.ADMIN, is_staff=True)
        self.applicant = make_user('applicant4@example.com')
        self.application = make_application(self.applicant)
        Member.objects.create(user=self.applicant, application=self.application)
        self.client.force_login(self.admin)

    def test_member_list_search(self):
        url = reverse('members:admin_member_list')
        response = self.client.get(url, {'search': 'Test'})
        self.assertEqual(response.status_code, 200)

    def test_application_list_search(self):
        url = reverse('members:admin_application_list')
        response = self.client.get(url, {'search': 'Test'})
        self.assertEqual(response.status_code, 200)


class PaystackCallbackApprovalTests(TestCase):
    """Bug: on successful payment, the view created a Member directly AND
    left status='PENDING' with approval_date set -- inconsistent state, and
    (once status is corrected to APPROVED) a duplicate/conflicting Member
    creation racing the post_save signal."""

    def setUp(self):
        self.user = make_user('payer@example.com')
        self.application = make_application(self.user)

    @patch('members.views.verify_transaction')
    def test_successful_payment_approves_application_and_creates_single_member(self, mock_verify):
        mock_verify.return_value = {
            'status': 'success',
            'metadata': {'application_id': str(self.application.id)},
        }

        self.client.force_login(self.user)
        url = reverse('members:payment_callback')
        response = self.client.get(url, {'reference': 'MEM-TEST-REF'})

        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'APPROVED')
        self.assertTrue(self.application.payment_completed)
        self.assertEqual(Member.objects.filter(user=self.user).count(), 1)


from audit.models import AuditLog


class ReviewApplicationAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('audit_review_admin@example.com', role=User.ADMIN, is_staff=True)
        self.applicant = make_user('audit_review_applicant@example.com')
        self.application = make_application(self.applicant)
        PaymentVerification.objects.create(
            application=self.application, payment_type='REGISTRATION', amount=Decimal('1000'),
            payment_proof=make_image('reg.png'), verified=False,
        )
        PaymentVerification.objects.create(
            application=self.application, payment_type='WELFARE', amount=Decimal('1000'),
            payment_proof=make_image('welfare.png'), verified=False,
        )

    def test_approving_logs_action_with_payment_verification_summary(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        self.client.post(url, {'action': 'approve'})

        entry = AuditLog.objects.get(action='membership_application_approved')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn(self.application.application_number, entry.target_repr)
        self.assertIn('2 payment(s) verified', entry.description)
        self.assertIn('REGISTRATION', entry.description)
        self.assertIn('WELFARE', entry.description)

    def test_rejecting_logs_action_with_reason(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        self.client.post(url, {'action': 'reject', 'rejection_reason': 'Incomplete documents'})

        entry = AuditLog.objects.get(action='membership_application_rejected')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn('Incomplete documents', entry.description)

    def test_approving_twice_logs_only_one_audit_entry(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        self.client.post(url, {'action': 'approve'})
        self.client.post(url, {'action': 'approve'})

        self.assertEqual(
            AuditLog.objects.filter(action='membership_application_approved').count(), 1
        )


class AdminMemberExportViewTests(TestCase):
    def setUp(self):
        self.admin = make_user('export_admin@example.com', role=User.ADMIN, is_staff=True)

        self.member_user = make_user('export_member@example.com')
        self.member = Member.objects.create(
            user=self.member_user,
            application=make_application(self.member_user, email='export_member@example.com'),
        )

        self.blacklisted_user = make_user('export_blacklisted@example.com')
        self.blacklisted_member = Member.objects.create(
            user=self.blacklisted_user,
            application=make_application(self.blacklisted_user, email='export_blacklisted@example.com'),
            blacklisted=True,
            blacklist_reason='Fraud',
        )

        self.client.force_login(self.admin)

    def test_non_staff_cannot_export(self):
        self.client.force_login(self.member_user)
        response = self.client.get(reverse('members:admin_member_export'), secure=True)
        self.assertNotEqual(response.status_code, 200)

    def test_export_returns_csv_with_all_members(self):
        response = self.client.get(reverse('members:admin_member_export'), secure=True)
        self.assertEqual(response['Content-Type'], 'text/csv')
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(rows[0], 'Membership Number,Name,Email,Status,Join Date')
        self.assertEqual(len(rows), 3)

    def test_export_respects_status_filter(self):
        response = self.client.get(
            reverse('members:admin_member_export'), {'status': 'blacklisted'}, secure=True
        )
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(len(rows), 2)
        self.assertIn(self.blacklisted_member.membership_number, rows[1])


class AdminMembershipApplicationExportViewTests(TestCase):
    def setUp(self):
        self.admin = make_user('appexport_admin@example.com', role=User.ADMIN, is_staff=True)

        self.pending_applicant = make_user('appexport_pending@example.com')
        self.pending_application = make_application(
            self.pending_applicant, email='appexport_pending@example.com', full_name='Pending Applicant'
        )

        self.approved_applicant = make_user('appexport_approved@example.com')
        self.approved_application = make_application(
            self.approved_applicant, email='appexport_approved@example.com',
            full_name='Approved Applicant', status='APPROVED',
        )

        self.client.force_login(self.admin)

    def test_non_staff_cannot_export(self):
        self.client.force_login(self.pending_applicant)
        response = self.client.get(reverse('members:admin_application_export'), secure=True)
        self.assertNotEqual(response.status_code, 200)

    def test_export_returns_csv_with_all_applications(self):
        response = self.client.get(reverse('members:admin_application_export'), secure=True)
        self.assertEqual(response['Content-Type'], 'text/csv')
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(rows[0], 'Application Number,Full Name,Email,Phone,Status,Applied On')
        self.assertEqual(len(rows), 3)

    def test_export_respects_status_filter(self):
        response = self.client.get(
            reverse('members:admin_application_export'), {'status': 'approved'}, secure=True
        )
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(len(rows), 2)
        self.assertIn(self.approved_application.application_number, rows[1])
