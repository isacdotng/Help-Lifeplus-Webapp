from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image
from requests import Timeout

from apps.hlp_ledgers.models import Ledger, Stage
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.services import approve_payout, mark_payout_paid
from help_lifeplus.paystack import PaystackError, PaystackRateLimit, PaystackRejection, resolve_bank_account
from members.bank_lookup import bank_name_matches, nigerian_banks
from members.models import Member, MembershipApplication, MembershipApplicationDraft


def test_image():
    buffer = BytesIO()
    Image.new('RGB', (1, 1)).save(buffer, format='PNG')
    return SimpleUploadedFile('member.png', buffer.getvalue(), content_type='image/png')


class BankLookupTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get')
    def test_bank_list_paginates_and_filters_active_nigerian_banks(self, get):
        first = Mock(ok=True)
        first.json.return_value = {'status': True, 'data': [
            {'code': '044', 'name': 'Access Bank', 'active': True, 'country': 'Nigeria', 'currency': 'NGN', 'type': 'nuban'},
            {'code': '100', 'name': 'Inactive Bank', 'active': False, 'country': 'Nigeria', 'currency': 'NGN', 'type': 'nuban'},
        ], 'meta': {'next': 'page-two'}}
        second = Mock(ok=True)
        second.json.return_value = {'status': True, 'data': [
            {'code': '001', 'name': 'Community MFB', 'active': True, 'country': 'Nigeria', 'currency': 'NGN', 'type': 'nuban'},
        ], 'meta': {'next': None}}
        get.side_effect = [first, second]

        self.assertEqual(nigerian_banks(), [
            {'code': '044', 'name': 'Access Bank'},
            {'code': '001', 'name': 'Community MFB'},
        ])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].kwargs['params']['country'], 'nigeria')
        self.assertEqual(get.call_args_list[1].kwargs['params']['next'], 'page-two')
        self.assertEqual(len(nigerian_banks()), 2)
        self.assertEqual(get.call_count, 2)

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get')
    def test_account_lookup_keeps_leading_zeroes_and_uses_bank_code(self, get):
        get.return_value = Mock(ok=True)
        get.return_value.json.return_value = {
            'status': True, 'data': {'account_number': '0012345678', 'account_name': 'USER TEST'},
        }

        self.assertEqual(resolve_bank_account(account_number='0012345678', bank_code='044'), 'USER TEST')
        self.assertEqual(get.call_args.kwargs['params'], {'account_number': '0012345678', 'bank_code': '044'})
        self.assertTrue(bank_name_matches('Test User', 'USER TEST'))
        self.assertFalse(bank_name_matches('Test User', 'Someone Else'))

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get')
    def test_account_lookup_distinguishes_invalid_details_from_provider_failure(self, get):
        get.return_value = Mock(ok=False, status_code=404)
        get.return_value.json.return_value = {'status': False, 'message': 'Not found'}
        with self.assertRaises(PaystackRejection):
            resolve_bank_account(account_number='0012345678', bank_code='044')
        get.return_value.status_code = 401
        with self.assertRaises(PaystackError) as error:
            resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertNotIsInstance(error.exception, PaystackRejection)

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get')
    def test_account_lookup_logs_only_safe_upstream_diagnostics(self, get):
        get.return_value = Mock(ok=False, status_code=401)
        get.return_value.json.return_value = {
            'status': False, 'code': 'invalid_api_key',
            'message': 'Secret sk_test_example and account 0012345678 are invalid',
        }
        with self.assertLogs('help_lifeplus.paystack', level='WARNING') as captured:
            with self.assertRaises(PaystackError):
                resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertIn('upstream_status=401 provider_code=invalid_api_key', captured.output[0])
        self.assertNotIn('0012345678', captured.output[0])
        self.assertNotIn('sk_test_example', captured.output[0])

        get.return_value.json.return_value['code'] = 'sk_test_example'
        with self.assertLogs('help_lifeplus.paystack', level='WARNING') as captured:
            with self.assertRaises(PaystackError):
                resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertIn('provider_code=unavailable', captured.output[0])
        self.assertNotIn('sk_test_example', captured.output[0])

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get', side_effect=Timeout('secret sk_test_example'))
    def test_account_lookup_logs_request_failure_without_exception_details(self, get):
        with self.assertLogs('help_lifeplus.paystack', level='WARNING') as captured:
            with self.assertRaises(PaystackError):
                resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertIn('reason=timeout upstream_status=unavailable', captured.output[0])
        self.assertNotIn('sk_test_example', captured.output[0])

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get')
    def test_account_lookup_logs_invalid_json_without_response_body(self, get):
        get.return_value = Mock(status_code=502)
        get.return_value.json.side_effect = ValueError('Secret sk_test_example in response')
        with self.assertLogs('help_lifeplus.paystack', level='WARNING') as captured:
            with self.assertRaises(PaystackError):
                resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertIn('reason=invalid_json upstream_status=502', captured.output[0])
        self.assertNotIn('sk_test_example', captured.output[0])

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_example', PAYSTACK_PUBLIC_KEY='pk_test_example')
    @patch('help_lifeplus.paystack.requests.get')
    def test_account_lookup_uses_bounded_rate_limit_reset_without_logging_header(self, get):
        get.return_value = Mock(status_code=429, headers={'x-ratelimit-reset': '37'})
        with self.assertLogs('help_lifeplus.paystack', level='WARNING') as captured:
            with self.assertRaises(PaystackRateLimit) as error:
                resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertEqual(error.exception.retry_after, 37)
        self.assertIn('upstream_status=429 retry_after=37', captured.output[0])
        get.return_value.json.assert_not_called()

        get.return_value.headers['x-ratelimit-reset'] = 'secret sk_test_example'
        with self.assertLogs('help_lifeplus.paystack', level='WARNING') as captured:
            with self.assertRaises(PaystackRateLimit) as error:
                resolve_bank_account(account_number='0012345678', bank_code='044')
        self.assertEqual(error.exception.retry_after, 60)
        self.assertNotIn('sk_test_example', captured.output[0])


class MembershipBankFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.storage = override_settings(MEDIA_ROOT=self.media.name)
        self.storage.enable()
        self.addCleanup(self.storage.disable)
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            first_name='Test', last_name='User', username='bank-member',
            email='bank-member@example.test', password='pw12345',
        )
        self.user.role = user_model.MEMBER
        self.user.is_active = True
        self.user.save()
        self.client.force_login(self.user)

    def application_data(self, *, photo=True):
        data = {
            'date_of_birth': '1990-01-01',
            'state_of_origin': 'Lagos', 'state_of_residence': 'Lagos',
            'profession': 'Trader', 'phone_number': '+2348012345678',
            'bank_code': '044', 'account_number': '0012345678',
            'savings_type': 'MONTHLY', 'next_of_kin_name': 'Kin',
            'next_of_kin_relationship': 'Sister', 'next_of_kin_phone': '+2348012345678',
            'how_did_you_hear': 'Friend',
        }
        if photo:
            data['profile_picture'] = test_image()
        return data

    @patch('members.views.nigerian_banks', return_value=[{'code': '044', 'name': 'Access Bank'}])
    def test_banks_are_listed_only_to_signed_in_members(self, banks):
        url = reverse('members:membership_banks')
        self.assertEqual(self.client.get(url).json()['banks'][0]['code'], '044')
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    @patch('members.views.nigerian_banks', side_effect=PaystackError('Unavailable'))
    def test_bank_list_outage_returns_retryable_error(self, banks):
        response = self.client.get(reverse('members:membership_banks'))
        self.assertEqual(response.status_code, 503)
        self.assertIn('Save a draft', response.json()['detail'])

    @patch('members.bank_lookup.nigerian_banks', return_value=[{'code': '044', 'name': 'Access Bank'}])
    @patch('members.bank_lookup.resolve_bank_account', return_value='TEST USER')
    def test_ajax_lookup_requires_bank_and_returns_name(self, resolve, banks):
        url = reverse('members:resolve_membership_account')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'bank_code': '044', 'account_number': '123'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'bank_code': '999', 'account_number': '0012345678'}).status_code, 400)
        response = self.client.post(url, {'bank_code': '044', 'account_number': '0012345678'})
        self.assertEqual(response.json(), {'account_name': 'TEST USER', 'name_matches': True})
        resolve.assert_called_once_with(account_number='0012345678', bank_code='044')

    @patch('members.views.verified_account_name', side_effect=PaystackRateLimit(37))
    def test_ajax_lookup_returns_rate_limit_cooldown(self, resolve):
        response = self.client.post(reverse('members:resolve_membership_account'), {
            'bank_code': '044', 'account_number': '0012345678',
        })
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '37')
        self.assertNotIn('0012345678', response.json()['detail'])

    @patch('members.views.bank_for_code', return_value={'code': '044', 'name': 'Access Bank'})
    @patch('members.views.verified_account_name', side_effect=[PaystackError('Unavailable'), 'Test User'])
    def test_provider_outage_saves_draft_and_retry_reuses_photo(self, resolve, bank):
        url = reverse('members:apply_membership')
        response = self.client.post(url, self.application_data())
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.assertFalse(MembershipApplication.objects.filter(user=self.user).exists())
        draft = MembershipApplicationDraft.objects.get(user=self.user)
        self.assertEqual(draft.data['account_number'], '0012345678')
        self.assertTrue(draft.profile_picture.name)
        self.assertContains(self.client.get(url), '0012345678')

        response = self.client.post(url, self.application_data(photo=False))
        self.assertRedirects(response, reverse('members:payment_initiate'), fetch_redirect_response=False)
        application = MembershipApplication.objects.get(user=self.user)
        self.assertEqual(application.profile_picture.name, draft.profile_picture.name)
        self.assertEqual(application.bank_verification_status, MembershipApplication.BankVerificationStatus.VERIFIED)
        self.assertFalse(MembershipApplicationDraft.objects.filter(user=self.user).exists())

    def test_save_draft_without_bank_list_does_not_open_payment(self):
        url = reverse('members:apply_membership')
        data = self.application_data(photo=False)
        data.pop('bank_code')
        data['action'] = 'save_draft'
        response = self.client.post(url, data)
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.assertEqual(MembershipApplicationDraft.objects.get(user=self.user).data['profession'], 'Trader')
        self.assertFalse(MembershipApplication.objects.filter(user=self.user).exists())
        self.assertRedirects(self.client.get(reverse('members:payment_initiate')), url, fetch_redirect_response=False)
        with patch('members.views.initialize_transaction') as initialize:
            checkout = self.client.post(reverse('members:payment_initiate'))
        self.assertEqual(checkout.status_code, 400)
        self.assertIn('Submit your membership application', checkout.json()['message'])
        initialize.assert_not_called()

    @patch('members.views.bank_for_code', return_value={'code': '044', 'name': 'Access Bank'})
    @patch('members.views.verified_account_name', return_value='Different Person')
    def test_mismatch_allows_application_but_holds_payout_until_admin_review(self, resolve, bank):
        response = self.client.post(reverse('members:apply_membership'), self.application_data())
        self.assertRedirects(response, reverse('members:payment_initiate'), fetch_redirect_response=False)
        application = MembershipApplication.objects.get(user=self.user)
        self.assertEqual(application.bank_verification_status, MembershipApplication.BankVerificationStatus.REVIEW_REQUIRED)
        self.assertEqual(self.client.get(reverse('members:payment_initiate')).status_code, 200)

        application.payment_completed = True
        application.status = 'APPROVED'
        application.save()
        member = Member.objects.get(user=self.user)
        stage = Stage.objects.create(number=2, name='Manager', required_contributions=4, gross_amount=Decimal('100'), programme_deduction=Decimal('10'), net_payout=Decimal('90'))
        ledger = Ledger.objects.create(member=member, ledger_number='BANK-REVIEW-LEDGER', current_stage=stage)
        payout = Payout.objects.create(reference='BANK-REVIEW-PAYOUT', ledger=ledger, stage=stage, gross_amount=Decimal('100'), programme_deduction=Decimal('10'), net_amount=Decimal('90'))
        admin = get_user_model().objects.create_user(first_name='Admin', last_name='User', username='bank-admin', email='bank-admin@example.test', password='pw12345')
        admin.role = get_user_model().ADMIN
        admin.is_staff = True
        admin.is_active = True
        admin.save()

        with self.assertRaisesMessage(ValueError, 'bank-name review'):
            approve_payout(payout, admin)
        payout.status = Payout.Status.APPROVED
        payout.save(update_fields=('status',))
        with self.assertRaisesMessage(ValueError, 'bank-name review'):
            mark_payout_paid(payout, admin, payment_reference='BANK-PAID-1')
        payout.status = Payout.Status.PENDING
        payout.save(update_fields=('status',))

        self.client.force_login(admin)
        review_url = reverse('members:review_application', args=[application.pk])
        self.assertContains(self.client.get(reverse('members:review_applications')), application.application_number)
        self.assertContains(self.client.get(review_url), 'Payouts are on hold')
        self.client.post(review_url, {'action': 'clear_bank_review'})
        application.refresh_from_db()
        self.assertEqual(application.bank_verification_status, MembershipApplication.BankVerificationStatus.REVIEW_REQUIRED)
        self.client.post(review_url, {'action': 'clear_bank_review', 'bank_review_note': 'Identity checked'})
        application.refresh_from_db()
        self.assertEqual(application.bank_verification_status, MembershipApplication.BankVerificationStatus.CLEARED)
        self.assertEqual(application.bank_reviewed_by, admin)
        with patch('apps.hlp_contributions.services.liquidity.require_payout_liquidity'):
            approved = approve_payout(payout, admin)
            self.assertEqual(approved.status, Payout.Status.APPROVED)
            self.assertEqual(mark_payout_paid(approved, admin, payment_reference='BANK-PAID-1').status, Payout.Status.PAID)

    @patch('members.views.bank_for_code', return_value={'code': '044', 'name': 'Access Bank'})
    @patch('members.views.verified_account_name', return_value='Different Person')
    def test_super_admin_can_clear_bank_review_hold(self, resolve, bank):
        self.client.post(reverse('members:apply_membership'), self.application_data())
        application = MembershipApplication.objects.get(user=self.user)
        admin = get_user_model().objects.create_superuser(
            first_name='Super', last_name='Admin', username='bank-super',
            email='bank-super@example.test', password='pw12345',
        )
        self.client.force_login(admin)
        response = self.client.post(reverse('members:review_application', args=[application.pk]), {
            'action': 'clear_bank_review', 'bank_review_note': 'Identity confirmed',
        })
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.bank_verification_status, MembershipApplication.BankVerificationStatus.CLEARED)
