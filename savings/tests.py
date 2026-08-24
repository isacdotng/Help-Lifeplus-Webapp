from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import PaymentAccount, SavingsPlan, SavingsTransaction


class SavingsTransactionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            first_name='Test', last_name='Member', username='member',
            email='member@example.com', password='password'
        )
        account = PaymentAccount.objects.create(
            plan_type='Ordinary', account_name='Prudent',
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
