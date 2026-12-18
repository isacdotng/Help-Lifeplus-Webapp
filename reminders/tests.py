from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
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
    plan_type = overrides.get('plan_type', 'Ordinary')
    account, _ = PaymentAccount.objects.get_or_create(
        plan_type=plan_type,
        defaults=dict(
            account_name='Help-LifePlus', account_number='0123456789',
            bank_name='Test Bank',
        ),
    )
    defaults = dict(
        user=user, plan_type=plan_type, payment_account=account,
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
        html, mimetype = sent.alternatives[0]
        self.assertEqual(mimetype, 'text/html')
        self.assertIn('NGN 2,000.00', html)
        self.assertIn('max-width:600px', html)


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
        html, mimetype = sent.alternatives[0]
        self.assertEqual(mimetype, 'text/html')
        self.assertIn('NGN 5,000.00', html)
        self.assertIn('max-width:600px', html)


class SendDueRemindersCommandTests(TestCase):
    def setUp(self):
        self.due_date = timezone.now().date() + timezone.timedelta(days=7)
        self.off_window_date = timezone.now().date() + timezone.timedelta(days=3)

    def test_sends_reminder_for_loan_due_in_lead_days(self):
        user = make_user('borrower1@example.com')
        make_loan(user, next_payment_date=self.due_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['borrower1@example.com'])

    def test_no_reminder_for_loan_outside_the_lead_window(self):
        user = make_user('borrower2@example.com')
        make_loan(user, next_payment_date=self.off_window_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

    def test_no_reminder_for_inactive_loan(self):
        user = make_user('borrower3@example.com')
        make_loan(user, next_payment_date=self.due_date, status='completed')

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

    def test_sends_reminder_for_savings_plan_maturing_in_lead_days(self):
        user = make_user('saver1@example.com')
        make_savings_plan(user, maturity_date=self.due_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['saver1@example.com'])

    def test_no_reminder_for_savings_plan_outside_the_lead_window(self):
        user = make_user('saver2@example.com')
        make_savings_plan(user, maturity_date=self.off_window_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

    def test_running_command_twice_same_day_sends_each_reminder_once(self):
        user = make_user('borrower4@example.com')
        make_loan(user, next_payment_date=self.due_date)

        call_command('send_due_reminders')
        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)

    def test_member_with_two_loans_due_same_day_gets_a_reminder_for_each(self):
        user = make_user('twoloans@example.com')
        make_loan(user, next_payment_date=self.due_date)
        make_loan(user, next_payment_date=self.due_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            [m.to for m in mail.outbox],
            [['twoloans@example.com'], ['twoloans@example.com']],
        )

    def test_member_with_two_plans_maturing_same_day_gets_a_reminder_for_each(self):
        user = make_user('twoplans@example.com')
        make_savings_plan(user, plan_type='Ordinary', maturity_date=self.due_date)
        make_savings_plan(user, plan_type='Special', maturity_date=self.due_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 2)

    def test_a_failed_send_is_retried_on_the_next_run(self):
        user = make_user('retry@example.com')
        make_loan(user, next_payment_date=self.due_date)

        with patch(
            'reminders.notifications.LoanRepaymentReminder.send',
            side_effect=Exception('smtp exploded'),
        ):
            call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['retry@example.com'])

    def test_a_failed_send_does_not_block_other_reminders_in_the_same_run(self):
        loan_user = make_user('borrower5@example.com')
        make_loan(loan_user, next_payment_date=self.due_date)
        saver_user = make_user('saver3@example.com')
        make_savings_plan(saver_user, maturity_date=self.due_date)

        with patch(
            'reminders.notifications.LoanRepaymentReminder.send',
            side_effect=Exception('smtp exploded'),
        ):
            call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['saver3@example.com'])

    def test_a_failing_loan_does_not_block_other_loans_in_the_same_batch(self):
        failing_user = make_user('borrower6@example.com')
        failing_loan = make_loan(failing_user, next_payment_date=self.due_date)
        ok_user = make_user('borrower7@example.com')
        ok_loan = make_loan(ok_user, next_payment_date=self.due_date)

        original_send = LoanRepaymentReminder.send

        def flaky_send(self):
            if self.loan.pk == failing_loan.pk:
                raise Exception('smtp exploded')
            return original_send(self)

        with patch(
            'reminders.notifications.LoanRepaymentReminder.send',
            flaky_send,
            create=True,
        ):
            call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['borrower7@example.com'])
