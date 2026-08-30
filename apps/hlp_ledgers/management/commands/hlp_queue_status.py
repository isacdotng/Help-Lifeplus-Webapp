from django.core.management.base import BaseCommand

from apps.hlp_contributions.selectors import eligible_fifo_queue


class Command(BaseCommand):
    help = "Display the current HELP-LIFEPLUS FIFO queue without changing it."

    def handle(self, *args, **options):
        self.stdout.write("FIFO QUEUE\n")
        for position, progress in enumerate(eligible_fifo_queue(), 1):
            self.stdout.write(f"{position} {progress.ledger.ledger_number} {progress.stage.name} {progress.current_count}/{progress.required_count}")
