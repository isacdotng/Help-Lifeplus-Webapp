from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.hlp_ledgers.models import Stage, StageProgress
from apps.hlp_payouts.models import Payout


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

DEDUCTIONS = {4: 11200, 5: 19600, 6: 42000, 7: 140000, 8: 336000, 9: 1008000, 10: 1400000}


class Command(BaseCommand):
    help = "Create missing HELP-LIFEPLUS V1 stages without overwriting configured stages."

    def add_arguments(self, parser):
        parser.add_argument("--apply-approved-policy", action="store_true")

    def handle(self, *args, **options):
        if options["apply_approved_policy"] and (StageProgress.objects.exists() or Payout.objects.exists()):
            raise CommandError("Cannot replace stage policy after ledger progress or payouts exist")
        for number, name, required in STAGES:
            gross = required * 200
            deduction = DEDUCTIONS.get(number, 0)
            defaults = {"name": name, "required_contributions": required, "gross_amount": gross, "programme_deduction": deduction, "net_payout": gross - deduction}
            stage, created = Stage.objects.get_or_create(number=number, defaults=defaults)
            if options["apply_approved_policy"] and not created:
                for key, value in defaults.items():
                    setattr(stage, key, value)
                stage.is_active = True
                stage.save()
            self.stdout.write(f"{'Created' if created else 'Preserved'} {stage}")
        self.stdout.write(self.style.SUCCESS("HELP-LIFEPLUS stages are configured."))
