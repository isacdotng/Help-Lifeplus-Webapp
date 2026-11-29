import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.hlp_core.conf import get_setting
from .models import NotificationDelivery

logger = logging.getLogger('help_lifeplus')


@transaction.atomic
def deliver_notification(pk):
    delivery = NotificationDelivery.objects.select_for_update(skip_locked=True).filter(pk=pk, sent_at__isnull=True).first()
    if delivery is None:
        return False
    path = get_setting('NOTIFICATION_HANDLER')
    if not path:
        return False
    delivery.attempts += 1
    try:
        import_string(path)(member=delivery.member, event=delivery.event,
                            context=delivery.context, idempotency_key=str(delivery.delivery_key))
    except Exception as exc:
        # Persist a retry without retaining provider credentials or payloads.
        delivery.last_error = type(exc).__name__
        delivery.next_attempt_at = timezone.now() + timedelta(seconds=min(3600, 60 * 2 ** min(delivery.attempts, 6)))
        logger.warning('HLP notification %s failed (%s)', delivery.pk, delivery.last_error)
    else:
        delivery.sent_at = timezone.now()
        delivery.last_error = ''
    delivery.save(update_fields=('attempts', 'last_error', 'next_attempt_at', 'sent_at'))
    return delivery.sent_at is not None


def try_delivery(pk):
    # Failure after commit must not turn a successful financial mutation into
    # a failed request. The durable row is picked up by the retry command.
    try:
        deliver_notification(pk)
    except Exception:
        logger.warning('HLP notification %s awaits retry', pk)
