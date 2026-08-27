from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.utils import timezone

from loans.models import Loan, LoanApplication, LoanPlan, LoanTenure
from savings.models import PaymentAccount, SavingsPlan

from .notifications import LoanRepaymentReminder, SavingsMaturityReminder

User = get_user_model()


def make_user(email, **overrides):
    defaults = dict(
        first_name='Test', last_name='Member', username=email.split('@')[0],
        email=email, password='pw12345',
    )
    defaults.update(overrides)
    return User.objects.create_user(**defaults)


def make_loan(user, **overrides):
    tenure = LoanTenure.objects.create(
        plan_type='Personal', months=6, interest_rate=Decimal('10.00')
    )
    loan_plan = LoanPlan.objects.create(
        user=user, plan_type='Personal', description='desc', loan_tenure=tenure,
        min_amount=Decimal('10000'), max_amount=Decimal('100000'), requirements='none',
    )
    application = LoanApplication.objects.create(
        user=user, loan_plan=loan_plan, loan_amount=Decimal('20000'),
        tenure=tenure, purpose='business',
    )
    defaults = dict(
        user=user, application=application, loan_plan=loan_plan,
        loan_amount=Decimal('20000'), monthly_payment=Decimal('2000'),
        total_payable=Decimal('22000'), loan_balance=Decimal('10000'),
        final_payment_date='2027-01-01', status='active',
    )
    defaults.update(overrides)
    return Loan.objects.create(**defaults)


def make_savings_plan(user, **overrides):
    account = PaymentAccount.objects.create(
        plan_type='Ordinary', account_name='Prudent',
        account_number='0123456789', bank_name='Test Bank',
    )
    defaults = dict(
        user=user, plan_type='Ordinary', payment_account=account,
        amount=Decimal('5000'), status='active',
    )
    defaults.update(overrides)
    return SavingsPlan.objects.create(**defaults)


class LoanRepaymentReminderTests(TestCase):
    def test_send_emails_the_borrower_with_due_date_details(self):
        user = make_user('borrower@example.com')
        due_date = timezone.now().date() + timezone.timedelta(days=7)
        loan = make_loan(user, next_payment_date=due_date)

        result = LoanRepaymentReminder(loan).send()

        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['borrower@example.com'])
        self.assertIn(str(loan.monthly_payment), sent.body)
        self.assertIn(str(due_date), sent.subject)


class SavingsMaturityReminderTests(TestCase):
    def test_send_emails_the_member_with_maturity_date_details(self):
        user = make_user('saver@example.com')
        maturity_date = timezone.now().date() + timezone.timedelta(days=7)
        plan = make_savings_plan(user, maturity_date=maturity_date)

        result = SavingsMaturityReminder(plan).send()

        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['saver@example.com'])
        self.assertIn(str(maturity_date), sent.subject)
