from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from mono.models import BankStatementSnapshot, LinkedBankAccount


class Command(BaseCommand):
    help = "Purge raw statement blobs and non-latest snapshots past the retention window."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=settings.MONO_RAW_RETENTION_DAYS)
        deleted = 0
        cleared = 0
        for acc in LinkedBankAccount.objects.all():
            snaps = list(acc.snapshots.order_by("-fetched_at"))
            keep = snaps[0].pk if snaps else None
            for s in snaps:
                if s.pk != keep and s.fetched_at < cutoff:
                    s.delete()
                    deleted += 1
                elif s.raw and s.fetched_at < cutoff:
                    s.raw = {}
                    s.save(update_fields=["raw"])
                    cleared += 1
        self.stdout.write(f"Deleted {deleted} old snapshots, cleared raw on {cleared}.")
