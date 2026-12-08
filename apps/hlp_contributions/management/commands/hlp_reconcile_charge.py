from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.hlp_contributions.models import EnrollmentCharge
from apps.hlp_contributions.services.exceptions import change_charge_status


class Command(BaseCommand):
    help = "Record a verified dispute, reversal or dispute resolution with an audit reference."

    def add_arguments(self, parser):
        parser.add_argument("--reference", required=True)
        parser.add_argument("--status", required=True, choices=("disputed", "reversed", "confirmed"))
        parser.add_argument("--case-reference", required=True)
        parser.add_argument("--actor", required=True)

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(username=options["actor"])
            charge = EnrollmentCharge.objects.get(reference=options["reference"])
            charge = change_charge_status(charge, status=options["status"], actor=actor, evidence_reference=options["case_reference"])
        except (get_user_model().DoesNotExist, EnrollmentCharge.DoesNotExist, PermissionError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{charge.reference}: {charge.status}")
