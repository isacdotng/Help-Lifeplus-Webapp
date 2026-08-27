import logging
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from herald.models import SentNotification
from loans.models import Loan
from savings.models import SavingsPlan

from reminders.notifications import LoanRepaymentReminder, SavingsMaturityReminder

logger = logging.getLogger(__name__)


def already_sent_today(notification_class, email):
    return SentNotification.objects.filter(
        notification_class=notification_class.get_class_path(),
        recipients=email,
        status=SentNotification.STATUS_SUCCESS,
        date_sent__date=timezone.now().date(),
    ).exists()


class Command(BaseCommand):
    help = (
        "Email members whose loan repayment is due, or whose savings plan "
        "matures, in REMINDER_LEAD_DAYS days."
    )

    def handle(self, *args, **options):
        target_date = timezone.now().date() + timedelta(days=settings.REMINDER_LEAD_DAYS)
        sent_count = 0

        for loan in Loan.objects.filter(status='active', next_payment_date=target_date):
            if already_sent_today(LoanRepaymentReminder, loan.user.email):
                continue
            try:
                if LoanRepaymentReminder(loan).send():
                    sent_count += 1
            except Exception:
                logger.exception(
                    "Failed to send loan repayment reminder for loan %s", loan.pk
                )

        for plan in SavingsPlan.objects.filter(status='active', maturity_date=target_date):
            if already_sent_today(SavingsMaturityReminder, plan.user.email):
                continue
            try:
                if SavingsMaturityReminder(plan).send():
                    sent_count += 1
            except Exception:
                logger.exception(
                    "Failed to send savings maturity reminder for plan %s", plan.pk
                )

        self.stdout.write(f"Sent {sent_count} reminder(s) for {target_date}.")
