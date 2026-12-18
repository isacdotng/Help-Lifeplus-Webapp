import calendar
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms.models import model_to_dict
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .forms import MembershipApplicationForm
from .models import Member, MembershipApplication, PaymentVerification
from apps.hlp_contributions.models import EnrollmentCharge, ReservedCredit
from apps.hlp_ledgers.models import Ledger
from apps.hlp_core.checks import check_configuration
from help_lifeplus.paystack import PaystackError, PaystackRejection, initialize_transaction
from django.core.management import call_command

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
        bank_code='044',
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


class MemberProfileViewTests(TestCase):
    def test_member_without_application_sees_membership_details(self):
        user = make_user('member-no-application@example.com')
        member = Member.objects.create(user=user)
        self.client.force_login(user)

        response = self.client.get(reverse('members:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, member.membership_number)
        self.assertContains(response, 'No membership application is linked')
        self.assertNotContains(response, 'Submit Application')

    def test_member_with_application_sees_application_details(self):
        user = make_user('member-with-application@example.com')
        application = make_application(user)
        Member.objects.create(user=user, application=application)
        self.client.force_login(user)

        response = self.client.get(reverse('members:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, application.application_number)
        self.assertNotContains(response, 'No membership application is linked')
        self.assertContains(response, 'These details are read-only')

    def test_user_without_member_or_application_is_sent_to_apply(self):
        user = make_user('applicant-without-application@example.com')
        self.client.force_login(user)

        response = self.client.get(reverse('members:profile'))

        self.assertRedirects(response, reverse('members:apply_membership'), fetch_redirect_response=False)


class MembershipApplicationSubmissionTests(TestCase):
    def setUp(self):
        self.user = make_user('application-upload@example.test')
        self.client.force_login(self.user)

    def application_data(self):
        return {
            'full_name': 'Test User',
            'date_of_birth': '1990-01-01',
            'state_of_origin': 'Lagos',
            'state_of_residence': 'Lagos',
            'profession': 'Trader',
            'phone_number': '+2348012345678',
            'email': self.user.email,
            'profile_picture': make_image(),
            'bank_code': '044',
            'account_number': '1234567890',
            'savings_type': 'MONTHLY',
            'next_of_kin_name': 'Kin',
            'next_of_kin_relationship': 'Sister',
            'next_of_kin_phone': '+2348012345678',
            'how_did_you_hear': 'Friend',
        }

    def application_form(self, **overrides):
        data = self.application_data()
        image = data.pop('profile_picture')
        data.update(overrides)
        return MembershipApplicationForm(
            data=data, files={'profile_picture': image}, user=self.user,
        )

    def test_form_shows_registered_identity_and_current_fee(self):
        response = self.client.get(reverse('members:apply_membership'))

        self.assertContains(response, 'Membership application')
        self.assertContains(response, '₦2,800.00')
        self.assertContains(response, 'id="id_full_name"')
        self.assertContains(response, 'id="id_email"')
        self.assertContains(response, 'id="id_referrer_name"')
        self.assertTrue(response.context['form'].fields['full_name'].disabled)
        self.assertTrue(response.context['form'].fields['email'].disabled)

    def test_form_accepts_eighteenth_birthday_but_rejects_younger_applicant(self):
        today = timezone.localdate()
        birthday = date(
            today.year - 18, today.month,
            min(today.day, calendar.monthrange(today.year - 18, today.month)[1]),
        )

        adult_form = self.application_form(date_of_birth=birthday.isoformat())
        underage_form = self.application_form(date_of_birth=(birthday + timedelta(days=1)).isoformat())

        self.assertTrue(adult_form.is_valid(), adult_form.errors)
        self.assertFalse(underage_form.is_valid())
        self.assertIn('date_of_birth', underage_form.errors)

    def test_form_validates_contacts_bank_and_member_referral(self):
        for changes, field in (
            ({'phone_number': 'not-a-phone'}, 'phone_number'),
            ({'phone_number': '-------'}, 'phone_number'),
            ({'next_of_kin_phone': 'not-a-phone'}, 'next_of_kin_phone'),
            ({'next_of_kin_phone': '-------'}, 'next_of_kin_phone'),
            ({'bank_code': ''}, 'bank_code'),
            ({'account_number': '123456789'}, 'account_number'),
            ({'account_number': '٠١٢٣٤٥٦٧٨٩'}, 'account_number'),
            ({'referrer_is_member': 'on'}, 'referrer_name'),
        ):
            with self.subTest(field=field, changes=changes):
                form = self.application_form(**changes)
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_form_uses_registered_identity_even_if_post_data_omits_it(self):
        data = self.application_data()
        data.pop('full_name')
        data.pop('email')
        image = data.pop('profile_picture')
        form = MembershipApplicationForm(
            data=data, files={'profile_picture': image}, user=self.user,
        )

        self.assertTrue(form.is_valid(), form.errors)
        application = form.save(commit=False)
        self.assertEqual(application.full_name, self.user.get_full_name())
        self.assertEqual(application.email, self.user.email)

    @override_settings(STORAGES={
        'default': {'BACKEND': 'help_lifeplus.cloudinary_storage.CloudinaryMediaStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    })
    @patch('members.views.bank_for_code', return_value={'code': '044', 'name': 'Access Bank'})
    @patch('members.views.verified_account_name', return_value='Test User')
    @patch('help_lifeplus.cloudinary_storage.cloudinary.uploader.upload')
    def test_application_upload_saves_and_advances_to_payment(self, upload, resolve, bank):
        upload.return_value = {
            'resource_type': 'image', 'type': 'authenticated',
            'public_id': 'help-lifeplus/member_pictures/test', 'format': 'png',
        }

        data = self.application_data()
        data['full_name'] = 'Different Name'
        data['email'] = 'different@example.test'
        data['bank_name'] = 'Forged Bank'
        data['account_name'] = 'Forged Account Name'
        response = self.client.post(reverse('members:apply_membership'), data)

        self.assertRedirects(response, reverse('members:payment_initiate'), fetch_redirect_response=False)
        application = MembershipApplication.objects.get(user=self.user)
        self.assertEqual(application.full_name, self.user.get_full_name())
        self.assertEqual(application.email, self.user.email)
        self.assertEqual(application.bank_name, 'Access Bank')
        self.assertEqual(application.account_name, 'Test User')
        self.assertEqual(application.bank_verification_status, MembershipApplication.BankVerificationStatus.VERIFIED)
        self.assertEqual(application.profile_picture.name, 'authenticated/image/help-lifeplus/member_pictures/test.png')
        upload.assert_called_once()

    @override_settings(STORAGES={
        'default': {'BACKEND': 'help_lifeplus.cloudinary_storage.CloudinaryMediaStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    })
    @patch('members.views.bank_for_code', return_value={'code': '044', 'name': 'Access Bank'})
    @patch('members.views.verified_account_name', return_value='Test User')
    @patch('help_lifeplus.cloudinary_storage.cloudinary.uploader.upload', side_effect=RuntimeError('upload failed'))
    def test_application_upload_failure_is_logged_without_saving(self, upload, resolve, bank):
        with self.assertLogs('members.views', level='ERROR') as logs:
            response = self.client.post(reverse('members:apply_membership'), self.application_data())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error saving application. Please try again.')
        self.assertIn('upload failed', logs.output[0])
        self.assertFalse(MembershipApplication.objects.filter(user=self.user).exists())


class SingleEnrollmentPaymentPageTests(TestCase):
    def test_checkout_and_status_show_one_fee_without_legacy_payment_types(self):
        user = make_user('single-fee@example.com')
        make_application(user)
        self.client.force_login(user)

        checkout = self.client.get(reverse('members:payment_initiate'))
        status = self.client.get(reverse('members:application_status'))

        self.assertContains(checkout, 'One payment: ₦2800.00')
        self.assertContains(checkout, 'nine internal ₦200 credits')
        self.assertContains(checkout, 'window.location.assign(data.authorization_url)')
        self.assertIn('csrftoken', self.client.cookies)
        self.assertContains(status, 'One-time fee: ₦2,800.00')
        self.assertNotContains(status, 'Registration Fee')
        self.assertNotContains(status, 'Welfare Fee')


@override_settings(HELP_LIFEPLUS_CONTRIBUTION_AMOUNT='200.00')
class PaymentInitializationFailureTests(TestCase):
    def setUp(self):
        self.user = make_user('payment-init@example.test')
        make_application(self.user)
        call_command('hlp_seed_stages', verbosity=0)
        self.client.force_login(self.user)

    @patch('members.views.initialize_transaction', side_effect=PaystackRejection('Invalid key'))
    def test_provider_rejection_does_not_leave_a_recovery_candidate(self, initialize):
        response = self.client.post(reverse('members:payment_initiate'))

        self.assertEqual(response.status_code, 400)
        charge = EnrollmentCharge.objects.get(user=self.user)
        self.assertEqual(charge.status, EnrollmentCharge.Status.FAILED)
        self.assertEqual(charge.amount, Decimal('2800.00'))
        with patch('members.enrollment.verify_transaction') as verify:
            call_command('hlp_reconcile_enrollments', verbosity=0)
            verify.assert_not_called()

    @patch('members.views.initialize_transaction', side_effect=TimeoutError('Connection timed out'))
    def test_uncertain_transport_failure_remains_reconcilable(self, initialize):
        response = self.client.post(reverse('members:payment_initiate'))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(EnrollmentCharge.objects.get(user=self.user).status, EnrollmentCharge.Status.INITIATED)

    @patch('members.views.initialize_transaction', side_effect=PaystackError('Provider unavailable'))
    def test_provider_server_failure_remains_reconcilable(self, initialize):
        response = self.client.post(reverse('members:payment_initiate'))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(EnrollmentCharge.objects.get(user=self.user).status, EnrollmentCharge.Status.INITIATED)


class TestPaymentSafetyTests(SimpleTestCase):
    @override_settings(HELP_LIFEPLUS_TEST_PAYMENTS_ONLY=True, PAYSTACK_PUBLIC_KEY='pk_live_invalid', PAYSTACK_SECRET_KEY='sk_live_invalid')
    def test_test_deployment_rejects_live_keys_before_payment_api_call(self):
        self.assertIn('hlp.E004', [issue.id for issue in check_configuration(None)])
        with patch('help_lifeplus.paystack.requests.post') as post:
            with self.assertRaises(PaystackError):
                initialize_transaction(email='test@example.test', amount_naira=Decimal('2800.00'), callback_url='https://example.test/callback', reference='TEST-1')
            post.assert_not_called()

    @override_settings(HELP_LIFEPLUS_TEST_PAYMENTS_ONLY=True, PAYSTACK_PUBLIC_KEY='pk_test_example', PAYSTACK_SECRET_KEY='sk_test_example')
    def test_test_deployment_accepts_test_keys_and_single_fee_amount(self):
        self.assertNotIn('hlp.E004', [issue.id for issue in check_configuration(None)])
        with patch('help_lifeplus.paystack.requests.post') as post:
            post.return_value.ok = True
            post.return_value.json.return_value = {'status': True, 'data': {'authorization_url': 'https://checkout.example.test'}}
            url = initialize_transaction(email='test@example.test', amount_naira=Decimal('2800.00'), callback_url='https://example.test/callback', reference='TEST-2')
            self.assertEqual(url, 'https://checkout.example.test')
            self.assertEqual(post.call_args.kwargs['json']['amount'], 280000)

    @override_settings(HELP_LIFEPLUS_TEST_PAYMENTS_ONLY=True, PAYSTACK_PUBLIC_KEY='pk_test_example', PAYSTACK_SECRET_KEY='sk_test_example')
    def test_provider_rejection_is_distinct_from_server_failure(self):
        with patch('help_lifeplus.paystack.requests.post') as post:
            post.return_value.ok = False
            post.return_value.json.return_value = {'status': False, 'message': 'Invalid key'}
            post.return_value.status_code = 401
            with self.assertRaises(PaystackRejection):
                initialize_transaction(email='test@example.test', amount_naira=2800, callback_url='https://example.test/callback', reference='TEST-3')

            post.return_value.status_code = 503
            with self.assertRaises(PaystackError) as error:
                initialize_transaction(email='test@example.test', amount_naira=2800, callback_url='https://example.test/callback', reference='TEST-4')
            self.assertNotIsInstance(error.exception, PaystackRejection)


class PaymentVerificationSignalTests(TestCase):
    """Bug: signals.py referenced registration_fee_paid/welfare_fee_paid,
    fields that don't exist on MembershipApplication -> AttributeError on
    every PaymentVerification save."""

    def setUp(self):
        self.user = make_user('jane@example.com')
        self.application = make_application(self.user)

    def test_verified_legacy_proofs_cannot_complete_programme_payment(self):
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
        self.assertFalse(self.application.payment_completed)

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

    def test_approve_does_not_verify_pending_proofs_or_create_member(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])

        response = self.client.post(url, {'action': 'approve'})

        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'PENDING')
        self.assertFalse(self.application.payment_completed)
        self.assertEqual(PaymentVerification.objects.filter(application=self.application, verified=False).count(), 2)
        self.assertFalse(Member.objects.filter(user=self.applicant).exists())

    def test_approve_with_confirmed_charge_without_ledger_is_blocked(self):
        PaymentVerification.objects.filter(application=self.application).delete()
        EnrollmentCharge.objects.create(user=self.applicant, application_key=self.application.application_number, reference='MEM-MANUAL-1', amount=2800, admin_amount=1000, programme_amount=1800, status=EnrollmentCharge.Status.CONFIRMED)
        self.application.payment_completed = True
        self.application.save()

        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        response = self.client.post(url, {'action': 'approve'})

        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'PENDING')
        self.assertFalse(Member.objects.filter(user=self.applicant).exists())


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

    def test_application_notes_cannot_override_payment_or_approval(self):
        url = reverse('members:admin_application_update', args=[self.application.pk])
        response = self.client.post(url, {
            'admin_notes': 'Check the supplied bank details',
            'status': 'APPROVED',
            'payment_completed': 'on',
            'payment_reference': 'FORGED-REF',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.application.refresh_from_db()
        self.assertEqual(self.application.admin_notes, 'Check the supplied bank details')
        self.assertEqual(self.application.status, 'PENDING')
        self.assertFalse(self.application.payment_completed)
        self.assertFalse(self.application.payment_reference)

    def test_application_note_form_script_is_rendered(self):
        response = self.client.get(reverse('members:admin_application_list'))
        self.assertContains(response, "$('.edit-application').on('click'")
        self.assertContains(response, 'id="editApplicationFields"')
        form_response = self.client.get(reverse('members:admin_application_update', args=[self.application.pk]))
        self.assertContains(form_response, 'Internal notes')
        self.assertNotContains(form_response, 'id_payment_completed')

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
        self.assertEqual(response.content.decode().count('id="sidebarMenu"'), 1)

    def test_application_list_search(self):
        url = reverse('members:admin_application_list')
        response = self.client.get(url, {'search': 'Test'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().count('id="sidebarMenu"'), 1)


class PaystackCallbackApprovalTests(TestCase):
    """Bug: on successful payment, the view created a Member directly AND
    left status='PENDING' with approval_date set -- inconsistent state, and
    (once status is corrected to APPROVED) a duplicate/conflicting Member
    creation racing the post_save signal."""

    def setUp(self):
        self.user = make_user('payer@example.com')
        self.application = make_application(self.user)
        call_command('hlp_seed_stages', verbosity=0)

    @patch('members.views.initialize_transaction', return_value='https://checkout.example.test/authorized')
    @patch('members.enrollment.verify_transaction')
    def test_successful_payment_approves_application_and_creates_single_member(self, mock_verify, mock_initialize):
        self.client.force_login(self.user)
        initiated = self.client.post(reverse('members:payment_initiate')).json()
        reference = initiated['reference']
        mock_verify.return_value = {
            'status': 'success',
            'reference': reference, 'amount': 280000, 'currency': 'NGN', 'fees': 14200,
            'metadata': {'application_id': str(self.application.id), 'user_id': str(self.user.pk)},
        }

        url = reverse('members:payment_callback')
        response = self.client.get(url, {'reference': reference})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(mock_initialize.call_args.kwargs['amount_naira'], Decimal('2800.00'))
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'APPROVED')
        self.assertTrue(self.application.payment_completed)
        self.assertEqual(EnrollmentCharge.objects.filter(user=self.user, status=EnrollmentCharge.Status.CONFIRMED).count(), 1)
        self.assertEqual(Member.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Ledger.objects.filter(member__user=self.user).count(), 1)
        self.assertEqual(ReservedCredit.objects.filter(ledger__member__user=self.user).count(), 9)
        self.assertEqual(ReservedCredit.objects.filter(ledger__member__user=self.user, status=ReservedCredit.Status.PENDING).count(), 1)
        self.assertEqual(EnrollmentCharge.objects.get(reference=reference).provider_fee, Decimal('142.00'))
        self.client.get(url, {'reference': reference})
        self.assertEqual(Ledger.objects.filter(member__user=self.user).count(), 1)

    @patch('members.views.initialize_transaction', return_value='https://checkout.example.test/authorized')
    @patch('members.enrollment.verify_transaction')
    def test_mismatched_amount_cannot_approve_membership(self, mock_verify, mock_initialize):
        self.client.force_login(self.user)
        reference = self.client.post(reverse('members:payment_initiate')).json()['reference']
        mock_verify.return_value = {
            'status': 'success', 'reference': reference, 'amount': 10000, 'currency': 'NGN',
            'metadata': {'application_id': str(self.application.pk), 'user_id': str(self.user.pk)},
        }
        self.client.get(reverse('members:payment_callback'), {'reference': reference})
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, 'PENDING')
        self.assertFalse(self.application.payment_completed)
        self.assertEqual(EnrollmentCharge.objects.get(reference=reference).status, EnrollmentCharge.Status.INITIATED)
        self.assertFalse(Ledger.objects.exists())

    @patch('members.views.initialize_transaction', return_value='https://checkout.example.test/authorized')
    @patch('members.enrollment.verify_transaction')
    def test_two_paid_attempts_create_one_ledger_and_flag_duplicate(self, mock_verify, mock_initialize):
        self.client.force_login(self.user)
        first = self.client.post(reverse('members:payment_initiate')).json()['reference']
        second = self.client.post(reverse('members:payment_initiate')).json()['reference']
        mock_verify.side_effect = lambda reference: {
            'status': 'success', 'reference': reference, 'amount': 280000, 'currency': 'NGN', 'fees': 14200,
            'metadata': {'application_id': str(self.application.pk), 'user_id': str(self.user.pk)},
        }
        self.client.get(reverse('members:payment_callback'), {'reference': first})
        self.client.get(reverse('members:payment_callback'), {'reference': second})
        self.assertEqual(EnrollmentCharge.objects.get(reference=first).status, EnrollmentCharge.Status.CONFIRMED)
        self.assertEqual(EnrollmentCharge.objects.get(reference=second).status, EnrollmentCharge.Status.DUPLICATE)
        self.assertEqual(Ledger.objects.filter(member__user=self.user).count(), 1)
        self.assertEqual(ReservedCredit.objects.count(), 9)


from audit.models import AuditLog


class ReviewApplicationAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('audit_review_admin@example.com', role=User.ADMIN, is_staff=True)
        self.applicant = make_user('audit_review_applicant@example.com')
        self.application = make_application(self.applicant)
        member = Member.objects.create(user=self.applicant, application=self.application)
        ledger = Ledger.objects.create(member=member, ledger_number='AUDIT-LEDGER')
        EnrollmentCharge.objects.create(user=self.applicant, application_key=self.application.application_number, reference='AUDIT-CHARGE', amount=2800, admin_amount=1000, programme_amount=1800, status=EnrollmentCharge.Status.CONFIRMED, ledger=ledger)
        self.application.payment_completed = True
        self.application.save()
        PaymentVerification.objects.create(
            application=self.application, payment_type='REGISTRATION', amount=Decimal('1000'),
            payment_proof=make_image('reg.png'), verified=False,
        )
        PaymentVerification.objects.create(
            application=self.application, payment_type='WELFARE', amount=Decimal('1000'),
            payment_proof=make_image('welfare.png'), verified=False,
        )

    def test_approving_logs_action_without_verifying_proofs(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        self.client.post(url, {'action': 'approve'})

        entry = AuditLog.objects.get(action='membership_application_approved')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn(self.application.application_number, entry.target_repr)
        self.assertEqual(PaymentVerification.objects.filter(application=self.application, verified=False).count(), 2)

    def test_rejecting_logs_action_with_reason(self):
        self.application.payment_completed = False
        self.application.save(update_fields=('payment_completed',))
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
