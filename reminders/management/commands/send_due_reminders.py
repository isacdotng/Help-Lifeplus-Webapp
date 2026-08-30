import logging
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from loans.models import Loan
from savings.models import SavingsPlan

from reminders.models import ReminderDelivery
from reminders.notifications import LoanRepaymentReminder, SavingsMaturityReminder

logger = logging.getLogger(__name__)


def deliver_once(notification_class, obj, target_date):
    """Send one reminder unless it has already gone out for this object/date.

    Dedup and the concurrency guard both come from ReminderDelivery's unique
    constraint: get_or_create returns created=False for a row another run (or
    an earlier pass) already inserted. If the send fails we drop the marker so
    a later run retries.
    """
    delivery, created = ReminderDelivery.objects.get_or_create(
        notification_class=notification_class.get_class_path(),
        object_id=obj.pk,
        target_date=target_date,
    )
    if not created:
        return False

    try:
        sent = notification_class(obj).send()
    except Exception:
        ReminderDelivery.objects.filter(pk=delivery.pk).delete()
        logger.exception(
            "Failed to send %s for %s", notification_class.__name__, obj.pk
        )
        return False

    if not sent:
        ReminderDelivery.objects.filter(pk=delivery.pk).delete()
        return False

    return True


class Command(BaseCommand):
    help = (
        "Email members whose loan repayment is due, or whose savings plan "
        "matures, in REMINDER_LEAD_DAYS days."
    )

    def handle(self, *args, **options):
        target_date = timezone.now().date() + timedelta(days=settings.REMINDER_LEAD_DAYS)
        sent_count = 0

        for loan in Loan.objects.filter(status='active', next_payment_date=target_date):
            if deliver_once(LoanRepaymentReminder, loan, target_date):
                sent_count += 1

        for plan in SavingsPlan.objects.filter(status='active', maturity_date=target_date):
            if deliver_once(SavingsMaturityReminder, plan, target_date):
                sent_count += 1

        self.stdout.write(f"Sent {sent_count} reminder(s) for {target_date}.")
