import hashlib
import hmac
import json
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.hlp_contributions.models import EnrollmentCharge, ReservedCredit
from apps.hlp_ledgers.models import Ledger
from members.tests import make_application, make_user


@override_settings(PAYSTACK_WEBHOOK_SECRET='whsec_test_signing_secret')
class EnrollmentRecoveryTests(TestCase):
    def setUp(self):
        self.user = make_user('recovery@example.test')
        self.application = make_application(self.user)
        call_command('hlp_seed_stages', verbosity=0)
        self.reference = 'MEM-RECOVERY-1'
        self.charge = EnrollmentCharge.objects.create(
            user=self.user, application_key=self.application.application_number,
            reference=self.reference, amount=2800, admin_amount=1000, programme_amount=1800,
        )

    def verified(self, reference=None, **changes):
        result = {
            'status': 'success', 'reference': reference or self.reference,
            'currency': 'NGN', 'amount': 280000, 'fees': 14200,
            'metadata': {'application_id': str(self.application.pk), 'user_id': str(self.user.pk)},
        }
        result.update(changes)
        return result

    def webhook(self, reference=None, signature_valid=True):
        body = json.dumps({'event': 'charge.success', 'data': {'reference': reference or self.reference}}).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(b'whsec_test_signing_secret', timestamp.encode() + b'.' + body, hashlib.sha512).hexdigest()
        if not signature_valid:
            signature = '0' * 128
        return self.client.post(
            reverse('members:payment_webhook'), body, content_type='application/json',
            HTTP_PAYSTACK_SIGNATURE=f't={timestamp},v1=whk_test:{signature}',
        )

    @patch('members.enrollment.verify_transaction')
    def test_webhook_approves_without_browser_return_and_replay_is_idempotent(self, verify):
        verify.return_value = self.verified()
        self.assertEqual(self.webhook().status_code, 200)
        self.assertEqual(self.webhook().status_code, 200)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'APPROVED')
        self.assertEqual(Ledger.objects.filter(member__user=self.user).count(), 1)
        self.assertEqual(ReservedCredit.objects.count(), 9)

    @patch('members.enrollment.verify_transaction')
    def test_invalid_signature_and_mismatched_payment_never_enroll(self, verify):
        verify.return_value = self.verified(amount=10000)
        self.assertEqual(self.webhook(signature_valid=False).status_code, 401)
        verify.assert_not_called()
        self.assertEqual(self.webhook().status_code, 503)
        self.assertFalse(Ledger.objects.exists())
        self.charge.refresh_from_db()
        self.assertEqual(self.charge.status, EnrollmentCharge.Status.INITIATED)

    @patch('members.enrollment.verify_transaction')
    def test_scheduled_recovery_checks_old_initiated_charge(self, verify):
        verify.return_value = self.verified()
        EnrollmentCharge.objects.filter(pk=self.charge.pk).update(created_at=timezone.now() - timedelta(minutes=10))
        output = StringIO()
        call_command('hlp_reconcile_enrollments', stdout=output)
        self.assertIn('confirmed 1', output.getvalue())
        self.assertEqual(Ledger.objects.count(), 1)

    @patch('members.enrollment.verify_transaction')
    def test_unresolved_charge_does_not_starve_other_recovery(self, verify):
        second_user = make_user('recovery-second@example.test')
        second_application = make_application(second_user)
        second = EnrollmentCharge.objects.create(
            user=second_user, application_key=second_application.application_number,
            reference='MEM-RECOVERY-2', amount=2800, admin_amount=1000, programme_amount=1800,
        )
        EnrollmentCharge.objects.filter(pk__in=(self.charge.pk, second.pk)).update(created_at=timezone.now() - timedelta(minutes=10))

        def provider_response(reference):
            if reference == self.reference:
                return {'status': 'pending'}
            return {
                'status': 'success', 'reference': reference, 'currency': 'NGN',
                'amount': 280000, 'fees': 14200,
                'metadata': {'application_id': str(second_application.pk), 'user_id': str(second_user.pk)},
            }

        verify.side_effect = provider_response
        call_command('hlp_reconcile_enrollments', limit=1, stdout=StringIO())
        call_command('hlp_reconcile_enrollments', limit=1, stdout=StringIO())
        self.assertEqual(EnrollmentCharge.objects.get(pk=second.pk).status, EnrollmentCharge.Status.CONFIRMED)
        self.assertEqual(EnrollmentCharge.objects.get(pk=self.charge.pk).status, EnrollmentCharge.Status.INITIATED)

    @patch('members.enrollment.verify_transaction')
    def test_callback_cannot_reconcile_another_users_charge(self, verify):
        other = make_user('other-recovery@example.test')
        self.client.force_login(other)
        self.client.get(reverse('members:payment_callback'), {'reference': self.reference})
        verify.assert_not_called()
        self.assertFalse(Ledger.objects.exists())


class PaystackWebhookSignatureTests(TestCase):
    @override_settings(PAYSTACK_WEBHOOK_SECRET='', PAYSTACK_SECRET_KEY='sk_test_example')
    def test_legacy_signature_is_checked_over_raw_body(self):
        body = b'{"event":"ignored"}'
        signature = hmac.new(b'sk_test_example', body, hashlib.sha512).hexdigest()
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse('members:payment_webhook'), body, content_type='application/json', HTTP_X_PAYSTACK_SIGNATURE=signature).status_code, 200)

    @override_settings(PAYSTACK_WEBHOOK_SECRET='whsec_example')
    def test_expired_modern_signature_is_rejected(self):
        timestamp = str(int(time.time()) - 600)
        body = b'{"event":"ignored"}'
        signature = hmac.new(b'whsec_example', timestamp.encode() + b'.' + body, hashlib.sha512).hexdigest()
        self.assertEqual(self.client.post(reverse('members:payment_webhook'), body, content_type='application/json', HTTP_PAYSTACK_SIGNATURE=f't={timestamp},v1=whk_test:{signature}').status_code, 401)

    @override_settings(PAYSTACK_WEBHOOK_SECRET='whsec_example', PAYSTACK_SECRET_KEY='sk_test_example')
    def test_modern_secret_does_not_allow_legacy_downgrade(self):
        body = b'{"event":"ignored"}'
        signature = hmac.new(b'sk_test_example', body, hashlib.sha512).hexdigest()
        self.assertEqual(self.client.post(reverse('members:payment_webhook'), body, content_type='application/json', HTTP_X_PAYSTACK_SIGNATURE=signature).status_code, 401)
