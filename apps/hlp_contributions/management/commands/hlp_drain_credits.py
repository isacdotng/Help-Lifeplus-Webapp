from django.core.management.base import BaseCommand

from apps.hlp_contributions.services.funding import drain_pending_credits


class Command(BaseCommand):
    help = "Allocate released HELP-LIFEPLUS credits to eligible global FIFO recipients."

    def handle(self, *args, **options):
        count = drain_pending_credits(limit=None)
        self.stdout.write(f"Allocated {count} pending credits.")
