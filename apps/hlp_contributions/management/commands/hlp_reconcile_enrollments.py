import logging
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F
from django.utils import timezone

from apps.hlp_contributions.models import EnrollmentCharge
from members.enrollment import reconcile_enrollment

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Recover successful enrollment payments when the browser callback or webhook was missed.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, *args, **options):
        if options['limit'] < 1:
            raise CommandError('--limit must be positive')
        references = list(
            EnrollmentCharge.objects.filter(
                status=EnrollmentCharge.Status.INITIATED,
                created_at__lte=timezone.now() - timedelta(minutes=5),
                created_at__gte=timezone.now() - timedelta(days=7),
            ).order_by(F('last_checked_at').asc(nulls_first=True), 'created_at', 'pk').values_list('reference', flat=True)[:options['limit']]
        )
        confirmed = 0
        failed = 0
        for reference in references:
            EnrollmentCharge.objects.filter(reference=reference, status=EnrollmentCharge.Status.INITIATED).update(last_checked_at=timezone.now())
            try:
                if reconcile_enrollment(reference, drain=False) == 'confirmed':
                    confirmed += 1
            except Exception:
                failed += 1
                logger.exception('Could not reconcile enrollment charge %s', reference)
        self.stdout.write(f'Checked {len(references)} initiated charges; confirmed {confirmed}; errors {failed}.')
        if failed:
            raise CommandError(f'{failed} enrollment charges need investigation')
