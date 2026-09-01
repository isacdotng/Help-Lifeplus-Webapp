from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import PaymentAccount, SavingsPlan, SavingsTransaction
from audit.models import AuditLog


class SavingsTransactionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            first_name='Test', last_name='Member', username='member',
            email='member@example.com', password='password'
        )
        account = PaymentAccount.objects.create(
            plan_type='Ordinary', account_name='Help-LifePlus',
            account_number='0123456789', bank_name='Test Bank'
        )
        self.plan = SavingsPlan.objects.create(
            user=self.user, plan_type='Ordinary', payment_account=account
        )

    def test_approval_applies_deposit_exactly_once(self):
        item = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='deposit',
            amount=Decimal('100.00'), reference_number='DEP-1'
        )
        item.status = 'approved'
        item.save()
        item.description = 'Reviewed'
        item.save()

        self.plan.refresh_from_db()
        self.assertEqual(self.plan.amount, Decimal('100.00'))

    def test_rejects_withdrawal_above_current_balance(self):
        item = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='withdrawal',
            amount=Decimal('1.00'), reference_number='WDR-1'
        )
        item.status = 'approved'

        with self.assertRaisesRegex(ValueError, 'exceeds savings balance'):
            item.save()

        item.refresh_from_db()
        self.assertEqual(item.status, 'pending')

    def test_calculate_interest_uses_the_plans_actual_rate(self):
        """Bug: calculate_interest() gated on plan_type == 'investment', a
        value that doesn't exist in PLAN_CHOICES ('Ordinary'/'Special') --
        interest always displayed as 0 regardless of the plan's real rate."""
        item = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='deposit',
            amount=Decimal('1000.00'), reference_number='DEP-INT-1'
        )
        item.status = 'approved'
        item.save()

        self.plan.refresh_from_db()
        self.assertEqual(self.plan.interest_rate, Decimal('10.00'))
        self.assertEqual(self.plan.calculate_interest(), Decimal('100.00'))


class PaystackCallbackViewTests(TestCase):
    """Covers the shared Paystack client refactor -- verifies the savings
    deposit callback still creates an approved transaction on success."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            first_name='Test', last_name='Member', username='depositor',
            email='depositor@example.com', password='password'
        )
        self.user.is_active = True
        self.user.save()
        account = PaymentAccount.objects.create(
            plan_type='Ordinary', account_name='Test Account',
            account_number='0123456789', bank_name='Test Bank'
        )
        self.plan = SavingsPlan.objects.create(
            user=self.user, plan_type='Ordinary', payment_account=account
        )
        self.client.force_login(self.user)

    @patch('savings.views.verify_transaction')
    def test_successful_deposit_creates_approved_transaction(self, mock_verify):
        mock_verify.return_value = {'status': 'success', 'amount': '150000'}

        url = reverse('savings:paystack_callback')
        response = self.client.get(url, {'reference': f'DEP-{self.plan.id}-20260101000000'})
        self.assertEqual(response.status_code, 302)
        txn = SavingsTransaction.objects.get(savings_plan=self.plan)
        self.assertEqual(txn.status, 'approved')
        self.assertEqual(txn.amount, Decimal('1500.00'))
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.amount, Decimal('1500.00'))


class AdminTransactionUpdateAuditLogTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            first_name='Admin', last_name='User', username='savings_audit_admin',
            email='savings_audit_admin@example.com', password='pw12345',
        )
        self.admin.is_active = True
        self.admin.is_staff = True
        self.admin.save()
        self.member = get_user_model().objects.create_user(
            first_name='Test', last_name='Member', username='savings_audit_member',
            email='savings_audit_member@example.com', password='password',
        )
        self.member.is_active = True
        self.member.save()
        account = PaymentAccount.objects.create(
            plan_type='Special', account_name='Help-LifePlus',
            account_number='0123456780', bank_name='Test Bank'
        )
        self.plan = SavingsPlan.objects.create(
            user=self.member, plan_type='Special', payment_account=account
        )
        self.transaction = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='deposit',
            amount=Decimal('100.00'), reference_number='AUDIT-DEP-1',
        )
        self.client.force_login(self.admin)

    def test_approving_a_transaction_logs_an_audit_entry(self):
        url = reverse('savings:admin_transaction_update', args=[self.transaction.pk])
        self.client.post(url, {'status': 'approved', 'description': 'ok'})

        entry = AuditLog.objects.get(action='savings_transaction_approved')
        self.assertIn('AUDIT-DEP-1', entry.target_repr)

    def test_rejecting_a_transaction_logs_an_audit_entry(self):
        url = reverse('savings:admin_transaction_update', args=[self.transaction.pk])
        self.client.post(url, {'status': 'rejected', 'description': 'no'})

        self.assertTrue(AuditLog.objects.filter(action='savings_transaction_rejected').exists())

    def test_editing_description_without_changing_status_does_not_log(self):
        url = reverse('savings:admin_transaction_update', args=[self.transaction.pk])
        self.client.post(url, {'status': 'pending', 'description': 'still pending'})

        self.assertFalse(AuditLog.objects.exists())


class AdminTransactionListViewContextTests(TestCase):
    """Bug: the Member column and Total Deposits/Withdrawals summary cards
    were always blank -- the template read transaction.user (no such field;
    only transaction.savings_plan.user exists), and the view never computed
    total_deposits/total_withdrawals into context at all."""

    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            first_name='Admin', last_name='User', username='list_ctx_admin',
            email='list_ctx_admin@example.com', password='pw12345',
        )
        self.admin.is_active = True
        self.admin.is_staff = True
        self.admin.save()
        self.member = get_user_model().objects.create_user(
            first_name='Amaka', last_name='Bello', username='list_ctx_member',
            email='list_ctx_member@example.com', password='password',
        )
        account = PaymentAccount.objects.create(
            plan_type='Ordinary', account_name='Help-LifePlus',
            account_number='0111111111', bank_name='Test Bank'
        )
        self.plan = SavingsPlan.objects.create(
            user=self.member, plan_type='Ordinary', payment_account=account
        )
        self.deposit = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='deposit',
            amount=Decimal('100.00'), reference_number='LIST-DEP-1', status='approved',
        )
        self.withdrawal = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='withdrawal',
            amount=Decimal('40.00'), reference_number='LIST-WDR-1', status='approved',
        )
        self.client.force_login(self.admin)

    def test_context_includes_correct_totals_and_member_details(self):
        response = self.client.get(reverse('savings:admin_transaction_list'))

        self.assertEqual(response.context['total_deposits'], Decimal('100.00'))
        self.assertEqual(response.context['total_withdrawals'], Decimal('40.00'))
        self.assertContains(response, 'Amaka Bello')
        self.assertContains(response, 'list_ctx_member@example.com')

    def test_type_filter_is_applied(self):
        response = self.client.get(reverse('savings:admin_transaction_list'), {'type': 'withdrawal'})

        transactions = list(response.context['transactions'])
        self.assertEqual(transactions, [self.withdrawal])


class AdminTransactionExportViewTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            first_name='Admin', last_name='User', username='export_admin',
            email='export_admin@example.com', password='pw12345',
        )
        self.admin.is_active = True
        self.admin.is_staff = True
        self.admin.save()

        self.member = get_user_model().objects.create_user(
            first_name='Amaka', last_name='Bello', username='export_member',
            email='export_member@example.com', password='password',
        )
        account = PaymentAccount.objects.create(
            plan_type='Ordinary', account_name='Help-LifePlus',
            account_number='0122222222', bank_name='Test Bank'
        )
        self.plan = SavingsPlan.objects.create(
            user=self.member, plan_type='Ordinary', payment_account=account
        )
        self.deposit = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='deposit',
            amount=Decimal('100.00'), reference_number='EXP-DEP-1', status='approved',
        )
        self.withdrawal = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='withdrawal',
            amount=Decimal('40.00'), reference_number='EXP-WDR-1', status='pending',
        )

        self.client.force_login(self.admin)

    def test_non_staff_cannot_export(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('savings:admin_transaction_export'), secure=True)
        self.assertNotEqual(response.status_code, 200)

    def test_export_returns_csv_with_all_transactions(self):
        response = self.client.get(reverse('savings:admin_transaction_export'), secure=True)
        self.assertEqual(response['Content-Type'], 'text/csv')
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(rows[0], 'Reference Number,Member,Type,Amount,Status,Date,Approved By')
        self.assertEqual(len(rows), 3)

    def test_export_respects_status_filter(self):
        response = self.client.get(
            reverse('savings:admin_transaction_export'), {'status': 'pending'}, secure=True
        )
        rows = response.content.decode().strip().split('\r\n')
        self.assertEqual(len(rows), 2)
        self.assertIn('EXP-WDR-1', rows[1])
