from django.core.management.base import BaseCommand

from apps.hlp_contributions.services.liquidity import admin_balances, programme_balances


class Command(BaseCommand):
    help = "Show internally recorded programme cash, unused credits and unpaid payouts."

    def handle(self, *args, **options):
        for prefix, balances in (("programme", programme_balances()), ("admin", admin_balances())):
            for label, amount in balances.items():
                self.stdout.write(f"{prefix}.{label}: NGN {amount:.2f}")
