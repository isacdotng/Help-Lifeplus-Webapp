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
            # Keep the newest *ready* snapshot, not just the newest row: if the
            # newest is `failed` (a Mono outage) we must not delete the last
            # good statement. Fall back to the newest of any status so a pile
            # of old failed rows still gets trimmed down to one.
            keep = next((s.pk for s in snaps if s.status == "ready"), None)
            if keep is None and snaps:
                keep = snaps[0].pk
            for s in snaps:
                if s.pk != keep and s.fetched_at < cutoff:
                    s.delete()
                    deleted += 1
                elif s.raw and s.fetched_at < cutoff:
                    s.raw = {}
                    s.save(update_fields=["raw"])
                    cleared += 1
        self.stdout.write(f"Deleted {deleted} old snapshots, cleared raw on {cleared}.")
