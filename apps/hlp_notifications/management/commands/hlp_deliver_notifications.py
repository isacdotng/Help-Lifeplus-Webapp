from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.hlp_core.conf import get_setting
from apps.hlp_notifications.delivery import deliver_notification
from apps.hlp_notifications.models import NotificationDelivery


class Command(BaseCommand):
    help = 'Retry pending HELP-LIFEPLUS notifications (handlers must deduplicate delivery keys).'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, *args, **options):
        if not get_setting('NOTIFICATION_HANDLER'):
            raise CommandError('Configure HELP_LIFEPLUS NOTIFICATION_HANDLER first')
        if options['limit'] < 1:
            raise CommandError('--limit must be positive')
        ids = list(NotificationDelivery.objects.filter(sent_at__isnull=True, next_attempt_at__lte=timezone.now())
                   .order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:options['limit']])
        sent = sum(deliver_notification(pk) for pk in ids)
        self.stdout.write(f'Delivered {sent} of {len(ids)} due notifications.')
        failed = NotificationDelivery.objects.filter(pk__in=ids, sent_at__isnull=True, attempts__gt=0).count()
        if failed:
            raise CommandError(f'{failed} notifications await retry')
