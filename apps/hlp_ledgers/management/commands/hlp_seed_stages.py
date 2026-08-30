from django.core.management.base import BaseCommand

from apps.hlp_ledgers.models import Stage


STAGES = [
    (1, "Feeder", 0),
    (2, "Manager", 4),
    (3, "Pearl", 16),
    (4, "Sapphire", 64),
    (5, "Ruby", 256),
    (6, "Emerald", 1024),
    (7, "Diamond", 4096),
    (8, "Blue Diamond", 16384),
    (9, "White Diamond", 65536),
    (10, "Crown Diamond", 262144),
]


class Command(BaseCommand):
    help = "Create missing HELP-LIFEPLUS V1 stages without overwriting configured stages."

    def handle(self, *args, **options):
        for number, name, required in STAGES:
            stage, created = Stage.objects.get_or_create(number=number, defaults={"name": name, "required_contributions": required})
            self.stdout.write(f"{'Created' if created else 'Preserved'} {stage}")
        self.stdout.write(self.style.SUCCESS("HELP-LIFEPLUS stages are configured."))
