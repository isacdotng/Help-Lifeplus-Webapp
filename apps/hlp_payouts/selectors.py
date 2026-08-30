from .models import Payout


def payouts_for_member(member):
    return Payout.objects.filter(ledger__member=member).select_related("ledger", "stage")
