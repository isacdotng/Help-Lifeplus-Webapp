from decimal import Decimal

from django.db.models import Sum

from apps.hlp_payouts.models import Payout

from ..models import Contribution, EnrollmentCharge, ReservedCredit


ZERO = Decimal("0.00")


def _total(queryset, field):
    return queryset.aggregate(value=Sum(field))["value"] or ZERO


def programme_balances():
    funded = Payout.objects.filter(ledger__enrollment_charge__isnull=False)
    cash = _total(EnrollmentCharge.objects.filter(status=EnrollmentCharge.Status.CONFIRMED), "programme_amount") - _total(funded.filter(status=Payout.Status.PAID), "net_amount")
    unused = _total(ReservedCredit.objects.filter(status__in=(ReservedCredit.Status.RESERVED, ReservedCredit.Status.PENDING)), "amount")
    liabilities = _total(funded.filter(status__in=(Payout.Status.PENDING, Payout.Status.APPROVED)), "net_amount")
    return {"cash": cash, "unused_credits": unused, "unpaid_payouts": liabilities, "surplus": cash - unused - liabilities}


def admin_balances():
    charges = EnrollmentCharge.objects.filter(status=EnrollmentCharge.Status.CONFIRMED)
    gross = _total(charges, "admin_amount")
    fees = _total(charges, "provider_fee")
    return {"gross": gross, "provider_fees": fees, "net_before_other_costs": gross - fees}


def require_payout_liquidity(payout):
    if not hasattr(payout.ledger, "enrollment_charge"):
        return
    charge = payout.ledger.enrollment_charge
    if charge.status != EnrollmentCharge.Status.CONFIRMED or not payout.ledger.member.is_active or payout.ledger.member.blacklisted or payout.ledger.status == "suspended":
        raise ValueError("Member payment or ledger is not eligible for payout")
    backed = _total(
        Contribution.objects.filter(
            beneficiary_ledger=payout.ledger,
            stage=payout.stage,
            status=Contribution.Status.COMPLETED,
            reserved_credit__status=ReservedCredit.Status.ALLOCATED,
            reserved_credit__ledger__enrollment_charge__status=EnrollmentCharge.Status.CONFIRMED,
        ), "amount"
    )
    if backed != payout.gross_amount:
        raise ValueError("Payout is not fully backed by confirmed reserved credits")
    balances = programme_balances()
    if balances["surplus"] < 0:
        raise ValueError("Programme funds do not cover unused credits and unpaid payouts")
