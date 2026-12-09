import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Recover enrollment payments, allocate pending credits, and deliver notifications.'

    def handle(self, *args, **options):
        failures = []
        for command in ('hlp_reconcile_enrollments', 'hlp_drain_credits', 'hlp_deliver_notifications'):
            try:
                call_command(command)
            except Exception:
                failures.append(command)
                logger.exception('HELP-LIFEPLUS maintenance command failed: %s', command)
        if failures:
            raise CommandError(f'Maintenance failed: {", ".join(failures)}')
