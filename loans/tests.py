from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import Guarantor, Loan, LoanApplication, LoanPlan, LoanTenure, LoanTransaction
from audit.models import AuditLog

User = get_user_model()


def make_file(name='doc.png'):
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


def form_post_data(instance, fields=None):
    """model_to_dict(), with None values dropped -- the test client can't
    encode None as multipart POST data."""
    return {k: v for k, v in model_to_dict(instance, fields=fields).items() if v is not None}


def make_tenure(**overrides):
    defaults = dict(plan_type='Personal', months=6, interest_rate=Decimal('10.00'))
    defaults.update(overrides)
    return LoanTenure.objects.create(**defaults)


def make_loan_plan(user, tenure=None, **overrides):
    tenure = tenure or make_tenure()
    defaults = dict(
        user=user,
        plan_type='Personal',
        description='desc',
        loan_tenure=tenure,
        min_amount=Decimal('10000'),
        max_amount=Decimal('100000'),
        requirements='none',
    )
    defaults.update(overrides)
    return LoanPlan.objects.create(**defaults)


def make_application(user, loan_plan=None, tenure=None, **overrides):
    tenure = tenure or (loan_plan.loan_tenure if loan_plan else make_tenure())
    loan_plan = loan_plan or make_loan_plan(user, tenure=tenure)
    defaults = dict(
        user=user,
        loan_plan=loan_plan,
        loan_amount=Decimal('20000'),
        tenure=tenure,
        purpose='business',
    )
    defaults.update(overrides)
    return LoanApplication.objects.create(**defaults)


class GuarantorCreateViewTests(TestCase):
    """Bug: form.save() (commit=True) ran before loan_application was set on
    a required FK -> guaranteed IntegrityError on every submission."""

    def setUp(self):
        self.user = make_user('borrower@example.com')
        self.application = make_application(self.user)
        self.client.force_login(self.user)

    def test_add_guarantor_succeeds_and_is_linked_to_application(self):
        url = reverse('loans:add_guarantor', args=[self.application.pk])
        response = self.client.post(url, {
            'full_name': 'Jane Guarantor',
            'email': 'jane.g@example.com',
            'phone_number': '+2348012345678',
            'relationship': 'Sister',
            'occupation': 'Trader',
            'address': '123 Street',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.application.loan_guarantors.count(), 1)
        self.assertEqual(self.application.loan_guarantors.first().full_name, 'Jane Guarantor')


class LoanApplicationCreateGuarantorFormsetTests(TestCase):
    """Bug: views.py defined its own GuarantorFormSet without min_num=1,
    diverging from forms.py's version -- a loan application could be
    submitted with zero guarantors."""

    def setUp(self):
        self.user = make_user('applicant@example.com')
        self.loan_plan = make_loan_plan(self.user)
        self.client.force_login(self.user)

    def test_application_rejected_with_zero_guarantors(self):
        url = reverse('loans:application_create', args=[self.loan_plan.pk])
        data = {
            'loan_amount': '20000',
            'purpose': 'business',
            'guarantors-TOTAL_FORMS': '2',
            'guarantors-INITIAL_FORMS': '0',
            'guarantors-MIN_NUM_FORMS': '0',
            'guarantors-MAX_NUM_FORMS': '1000',
        }
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)  # form_invalid re-render, not a redirect
        self.assertEqual(LoanApplication.objects.filter(user=self.user).count(), 0)


class AdminApplicationDetailGuarantorsTests(TestCase):
    """Bug: the admin application detail view read the unused M2M
    `guarantors` field instead of `loan_guarantors`, the FK actually
    populated by the real application-creation flow -- guarantors never
    showed up for admins."""

    def setUp(self):
        self.admin = make_user('admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('borrower2@example.com')
        self.application = make_application(self.user)
        Guarantor.objects.create(
            full_name='Real Guarantor', email='g@example.com', phone_number='+2348011111111',
            relationship='Brother', occupation='Engineer', address='addr',
            loan_application=self.application,
        )
        self.client.force_login(self.admin)

    def test_admin_sees_guarantor_submitted_through_real_flow(self):
        url = reverse('loans:admin_application_detail', args=[self.application.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Real Guarantor', [g.full_name for g in response.context['guarantors']])


class AdminUpdateViewAjaxTests(TestCase):
    """Bugs: request.is_ajax() removed in Django 3.1+; render_to_string used
    without being imported; AJAX responses referenced templates that don't
    exist and a contract ({html}) the frontend JS never reads."""

    def setUp(self):
        self.admin = make_user('admin2@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('borrower3@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), final_payment_date='2027-01-01',
        )
        self.transaction = LoanTransaction.objects.create(
            loan=self.loan, transaction_type='repayment', amount=Decimal('1000'),
            reference_number='REF-TEST-1',
        )
        self.client.force_login(self.admin)

    def test_loan_update_ajax(self):
        url = reverse('loans:admin_loan_edit', args=[self.loan.pk])
        data = form_post_data(self.loan, fields=['loan_plan', 'loan_amount', 'monthly_payment',
                                                  'total_payable', 'status', 'payment_status',
                                                  'next_payment_date', 'final_payment_date'])
        response = self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)

    def test_loan_update_non_ajax_redirects_without_crashing(self):
        url = reverse('loans:admin_loan_edit', args=[self.loan.pk])
        data = form_post_data(self.loan, fields=['loan_plan', 'loan_amount', 'monthly_payment',
                                                  'total_payable', 'status', 'payment_status',
                                                  'next_payment_date', 'final_payment_date'])
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)

    def test_application_update_ajax(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'under_review', 'review_notes': '',
        }
        response = self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)

    def test_application_update_non_ajax_redirects_without_crashing(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'under_review', 'review_notes': '',
        }
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)

    def test_transaction_update_ajax_updates_the_right_transaction(self):
        url = reverse('loans:admin_loan_transaction_update', args=[self.loan.pk, self.transaction.pk])
        data = {
            'transaction_type': 'repayment', 'amount': '1500', 'payment_method': 'bank_transfer',
            'reference_number': self.transaction.reference_number, 'description': 'updated', 'status': 'pending',
        }
        response = self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success'], True)
        self.transaction.refresh_from_db()
        self.assertEqual(self.transaction.amount, Decimal('1500'))

    def test_transaction_update_non_ajax_redirects_without_crashing(self):
        url = reverse('loans:admin_loan_transaction_update', args=[self.loan.pk, self.transaction.pk])
        data = {
            'transaction_type': 'repayment', 'amount': '1500', 'payment_method': 'bank_transfer',
            'reference_number': self.transaction.reference_number, 'description': 'updated', 'status': 'pending',
        }
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)


class LoanPlansListPendingCountTests(TestCase):
    """Bug: LoanApplication has no 'pending' status (choices are
    under_review/approved/rejected/disbursed) -- the pending-applications
    count on the plans list was always 0."""

    def setUp(self):
        self.user = make_user('countuser@example.com')
        self.loan_plan = make_loan_plan(self.user)
        make_application(self.user, loan_plan=self.loan_plan, tenure=self.loan_plan.loan_tenure)
        self.client.force_login(self.user)

    def test_pending_applications_counts_under_review_applications(self):
        response = self.client.get(reverse('loans:plans_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['pending_applications'], 1)


class PaystackOnlineLoanCallbackViewTests(TestCase):
    """Covers the shared Paystack client refactor and two bugs fixed
    alongside it: an unrecognized payment_type used to fall through
    without returning a response (Django would raise ValueError), and the
    error paths redirected to a URL name ('loans:dashboard') that doesn't
    exist."""

    def setUp(self):
        self.user = make_user('loanpayer@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), loan_balance=Decimal('20000'),
            final_payment_date='2027-01-01',
        )
        self.client.force_login(self.user)

    @patch('loans.views.verify_transaction')
    def test_application_fee_payment_marks_application_paid(self, mock_verify):
        mock_verify.return_value = {
            'status': 'success',
            'metadata': {'payment_type': 'application_fee', 'application_id': self.application.id},
        }
        url = reverse('loans:paystack_callback')
        response = self.client.get(url, {'reference': f'APP-{self.application.id}-20260101000000'})

        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertTrue(self.application.has_paid)

    @patch('loans.views.verify_transaction')
    def test_loan_repayment_creates_transaction(self, mock_verify):
        mock_verify.return_value = {
            'status': 'success', 'amount': '150000',
            'metadata': {'payment_type': 'loan_repayment'},
        }
        url = reverse('loans:paystack_callback')
        response = self.client.get(url, {'reference': f'REP-{self.loan.id}-20260101000000'})

        self.assertEqual(response.status_code, 302)
        txn = LoanTransaction.objects.get(loan=self.loan)
        self.assertEqual(txn.amount, Decimal('1500.00'))
        self.assertEqual(txn.status, 'approved')

    @patch('loans.views.verify_transaction')
    def test_unknown_payment_type_does_not_crash(self, mock_verify):
        mock_verify.return_value = {
            'status': 'success',
            'metadata': {'payment_type': 'something_unexpected'},
        }
        url = reverse('loans:paystack_callback')
        response = self.client.get(url, {'reference': 'XYZ-1-20260101000000'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('loans:plans_list'))

    @patch('loans.views.verify_transaction')
    def test_failed_verification_redirects_to_a_real_url(self, mock_verify):
        mock_verify.return_value = {'status': 'failed'}
        url = reverse('loans:paystack_callback')
        response = self.client.get(url, {'reference': 'ABC-1-20260101000000'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('loans:plans_list'))


class VerifyGuarantorViewTests(TestCase):
    """New: admin action to verify a guarantor from the loan application
    detail page (previously only possible via raw Django admin)."""

    def setUp(self):
        self.admin = make_user('guarantor_admin@example.com', role=User.ADMIN, is_staff=True)
        self.borrower = make_user('guarantor_borrower@example.com')
        self.application = make_application(self.borrower)
        self.guarantor = Guarantor.objects.create(
            full_name='Jane Guarantor', email='jane.g@example.com', phone_number='+2348011111111',
            relationship='Sister', occupation='Trader', address='addr',
            loan_application=self.application,
        )

    def test_admin_can_verify_a_guarantor(self):
        self.client.force_login(self.admin)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        self.guarantor.refresh_from_db()
        self.assertTrue(self.guarantor.has_verified)
        self.assertIsNotNone(self.guarantor.verification_date)
        self.assertEqual(self.guarantor.verified_by, self.admin)

    def test_non_admin_cannot_verify_a_guarantor(self):
        self.client.force_login(self.borrower)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        response = self.client.post(url)

        self.assertNotEqual(response.status_code, 200)
        self.guarantor.refresh_from_db()
        self.assertFalse(self.guarantor.has_verified)

    def test_reverifying_an_already_verified_guarantor_is_a_noop(self):
        self.guarantor.has_verified = True
        self.guarantor.verification_date = timezone.now()
        self.guarantor.verified_by = self.admin
        self.guarantor.save()

        other_admin = make_user('other_admin@example.com', role=User.ADMIN, is_staff=True)
        self.client.force_login(other_admin)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        self.client.post(url)

        self.guarantor.refresh_from_db()
        self.assertEqual(self.guarantor.verified_by, self.admin)  # unchanged


class AdminLoanApplicationDetailPageTests(TestCase):
    """Bugs: this page referenced several fields/relations that don't
    exist on the actual models (application.created_at, loan_plan.name,
    tenure.duration, application.documents, user.mono_account with
    bank_name/account_type fields that MonoAccount doesn't have,
    application.status == 'pending') -- all silently rendered blank
    rather than crashing, but the page never showed real data."""

    def setUp(self):
        from mono.models import MonoAccount

        self.admin = make_user('detailpage_admin@example.com', role=User.ADMIN, is_staff=True)
        self.borrower = make_user('detailpage_borrower@example.com', first_name='Ada', last_name='Lovelace')
        self.tenure = make_tenure(months=12)
        self.loan_plan = make_loan_plan(self.borrower, tenure=self.tenure)
        self.application = make_application(
            self.borrower, loan_plan=self.loan_plan, tenure=self.tenure, status='under_review'
        )
        Guarantor.objects.create(
            full_name='Real Guarantor', email='g@example.com', phone_number='+2348011111111',
            relationship='Brother', occupation='Engineer', address='addr',
            loan_application=self.application,
        )
        MonoAccount.objects.create(user=self.borrower, account_id='mono-acct-123')
        self.client.force_login(self.admin)

    def test_page_renders_with_correct_field_values(self):
        url = reverse('loans:admin_application_detail', args=[self.application.pk])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Ada Lovelace', content)  # get_full_name() now works
        self.assertIn('Personal Loan', content)  # loan_plan.get_plan_type_display
        self.assertIn('12 months', content)  # tenure.months
        self.assertIn('Review Application', content)  # status == under_review shows the button
        self.assertIn('mono-acct-123', content)  # monoaccount (correct related name)


class VerifyGuarantorAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('guarantor_audit_admin@example.com', role=User.ADMIN, is_staff=True)
        self.borrower = make_user('guarantor_audit_borrower@example.com')
        self.application = make_application(self.borrower)
        self.guarantor = Guarantor.objects.create(
            full_name='Audit Guarantor', email='audit.g@example.com', phone_number='+2348011111112',
            relationship='Sister', occupation='Trader', address='addr',
            loan_application=self.application,
        )

    def test_verifying_a_guarantor_creates_an_audit_log_entry(self):
        self.client.force_login(self.admin)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        self.client.post(url)

        entry = AuditLog.objects.get(action='guarantor_verified')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn('Audit Guarantor', entry.target_repr)

    def test_reverifying_does_not_create_a_second_entry(self):
        self.client.force_login(self.admin)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        self.client.post(url)
        self.client.post(url)

        self.assertEqual(AuditLog.objects.filter(action='guarantor_verified').count(), 1)


class AdminLoanTransactionUpdateAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('loantx_audit_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('loantx_audit_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), final_payment_date='2027-01-01',
        )
        self.transaction = LoanTransaction.objects.create(
            loan=self.loan, transaction_type='repayment', amount=Decimal('1000'),
            reference_number='AUDIT-REPAY-1',
        )
        self.client.force_login(self.admin)

    def test_approving_a_loan_transaction_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_transaction_update', args=[self.loan.pk, self.transaction.pk])
        data = {
            'transaction_type': 'repayment', 'amount': '1000', 'payment_method': 'bank_transfer',
            'reference_number': self.transaction.reference_number, 'description': '', 'status': 'approved',
        }
        self.client.post(url, data)

        entry = AuditLog.objects.get(action='loan_transaction_approved')
        self.assertIn('AUDIT-REPAY-1', entry.target_repr)

    def test_rejecting_a_loan_transaction_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_transaction_update', args=[self.loan.pk, self.transaction.pk])
        data = {
            'transaction_type': 'repayment', 'amount': '1000', 'payment_method': 'bank_transfer',
            'reference_number': self.transaction.reference_number, 'description': '', 'status': 'rejected',
        }
        self.client.post(url, data)

        self.assertTrue(AuditLog.objects.filter(action='loan_transaction_rejected').exists())


class AdminLoanApplicationUpdateAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('loanapp_audit_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('loanapp_audit_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.client.force_login(self.admin)

    def test_approving_a_loan_application_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'approved', 'review_notes': '',
        }
        self.client.post(url, data)

        entry = AuditLog.objects.get(action='loan_application_approved')
        self.assertEqual(entry.actor, self.admin)

    def test_rejecting_a_loan_application_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'rejected', 'review_notes': 'insufficient collateral',
        }
        self.client.post(url, data)

        self.assertTrue(AuditLog.objects.filter(action='loan_application_rejected').exists())

    def test_disbursing_a_loan_application_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'disbursed', 'review_notes': '',
        }
        self.client.post(url, data)

        self.assertTrue(AuditLog.objects.filter(action='loan_disbursed').exists())


class AdminLoanApplicationListPageTests(TestCase):
    """Bug: the list page referenced application.loan_plan.name and
    tenure.duration, fields that don't exist on those models (LoanPlan has
    no 'name', LoanTenure's field is 'months') -- Loan Plan and Tenure
    columns silently rendered blank/incomplete on every row."""

    def setUp(self):
        self.admin = make_user('applist_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('applist_borrower@example.com')
        self.tenure = make_tenure(months=9)
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.client.force_login(self.admin)

    def test_loan_plan_and_tenure_render_with_real_values(self):
        url = reverse('loans:admin_loan_application_list')
        response = self.client.get(url)

        self.assertContains(response, self.loan_plan.get_plan_type_display())
        self.assertContains(response, '9 months')


class AdminLoanListPageTests(TestCase):
    """Smoke test for the loans list page after its visual consistency
    pass (breadcrumb + soft-badge styling) -- confirms the template still
    renders real loan data without errors."""

    def setUp(self):
        self.admin = make_user('loanlist_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('loanlist_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), final_payment_date='2027-01-01', status='active',
        )
        self.client.force_login(self.admin)

    def test_loan_list_renders_with_status_badge(self):
        url = reverse('loans:admin_loan_list')
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.user.get_full_name())
        self.assertContains(response, 'bg-success-soft')


class AdminLoanExportViewTests(TestCase):
    def setUp(self):
        self.admin = make_user('loanexport_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('loanexport_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.active_loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), final_payment_date='2027-01-01', status='active',
        )

        self.other_user = make_user('loanexport_borrower2@example.com')
        self.other_application = make_application(
            self.other_user, loan_plan=self.loan_plan, tenure=self.tenure
        )
        self.completed_loan = Loan.objects.create(
            user=self.other_user, application=self.other_application, loan_plan=self.loan_plan,
            loan_amount=Decimal('15000'), monthly_payment=Decimal('1500'),
            total_payable=Decimal('16500'), final_payment_date='2026-06-01', status='completed',
        )

        self.client.force_login(self.admin)

    def test_non_staff_cannot_export(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('loans:admin_loan_export'), secure=True)
        self.assertNotEqual(response.status_code, 200)

    def test_export_returns_csv_with_all_loans(self):
        response = self.client.get(reverse('loans:admin_loan_export'), secure=True)
        self.assertEqual(response['Content-Type'], 'text/csv')
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(
            rows[0],
            'Loan Number,Member,Plan,Amount,Status,Payment Status,Next Payment Date,Balance',
        )
        self.assertEqual(len(rows), 3)

    def test_export_respects_status_filter(self):
        response = self.client.get(
            reverse('loans:admin_loan_export'), {'status': 'completed'}, secure=True
        )
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(len(rows), 2)
        self.assertIn(f'Loan #{self.completed_loan.id}', rows[1])


class AdminLoanApplicationExportViewTests(TestCase):
    def setUp(self):
        self.admin = make_user('appexport_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('appexport_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.under_review = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)

        self.other_user = make_user('appexport_borrower2@example.com')
        self.approved = make_application(
            self.other_user, loan_plan=self.loan_plan, tenure=self.tenure, status='approved'
        )

        self.client.force_login(self.admin)

    def test_non_staff_cannot_export(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('loans:admin_loan_application_export'), secure=True)
        self.assertNotEqual(response.status_code, 200)

    def test_export_returns_csv_with_all_applications(self):
        response = self.client.get(reverse('loans:admin_loan_application_export'), secure=True)
        self.assertEqual(response['Content-Type'], 'text/csv')
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(
            rows[0],
            'Application Number,Member,Plan,Amount,Status,Applied On,Due Date',
        )
        self.assertEqual(len(rows), 3)

    def test_export_respects_status_filter(self):
        response = self.client.get(
            reverse('loans:admin_loan_application_export'), {'status': 'approved'}, secure=True
        )
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(len(rows), 2)
        self.assertIn(f'Application #{self.approved.id}', rows[1])


class AdminLoanTransactionExportViewTests(TestCase):
    def setUp(self):
        self.admin = make_user('txexport_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('txexport_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), final_payment_date='2027-01-01', status='active',
        )
        self.repayment = LoanTransaction.objects.create(
            loan=self.loan, transaction_type='repayment', amount=Decimal('1000'),
            status='approved', reference_number='TXEXP-REP-1',
        )
        self.disbursement = LoanTransaction.objects.create(
            loan=self.loan, transaction_type='disbursement', amount=Decimal('20000'),
            status='pending', reference_number='TXEXP-DIS-1',
        )

        self.client.force_login(self.admin)

    def test_non_staff_cannot_export(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('loans:admin_loan_transaction_export'), secure=True)
        self.assertNotEqual(response.status_code, 200)

    def test_export_returns_csv_with_all_transactions(self):
        response = self.client.get(reverse('loans:admin_loan_transaction_export'), secure=True)
        self.assertEqual(response['Content-Type'], 'text/csv')
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(
            rows[0],
            'Reference Number,Loan Number,Member,Type,Amount,Status,Date,Approved By',
        )
        self.assertEqual(len(rows), 3)

    def test_export_respects_status_filter(self):
        response = self.client.get(
            reverse('loans:admin_loan_transaction_export'), {'status': 'pending'}, secure=True
        )
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(len(rows), 2)
        self.assertIn('TXEXP-DIS-1', rows[1])
