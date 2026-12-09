from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate

from apps.hlp_core.services import member_for_user
from apps.hlp_contributions.models import Contribution, ReservedCredit
from apps.hlp_payouts.models import Payout
from .models import Ledger, StageProgress


def ledgers_for_user(user):
    member = member_for_user(user)
    if not member:
        return Ledger.objects.none()
    return Ledger.objects.filter(member=member).select_related("member", "current_stage")


def member_dashboard_data(user):
    ledgers = ledgers_for_user(user)
    payouts = Payout.objects.filter(ledger__in=ledgers)
    progress = StageProgress.objects.filter(ledger__in=ledgers, status=StageProgress.Status.ACTIVE).select_related("ledger", "stage")
    contributions = Contribution.objects.filter(Q(source_ledger__in=ledgers) | Q(beneficiary_ledger__in=ledgers)).distinct()
    credit_counts = ReservedCredit.objects.filter(ledger__in=ledgers).aggregate(
        reserved=Count("pk", filter=Q(status=ReservedCredit.Status.RESERVED)),
        pending=Count("pk", filter=Q(status=ReservedCredit.Status.PENDING)),
        allocated=Count("pk", filter=Q(status=ReservedCredit.Status.ALLOCATED)),
        cancelled=Count("pk", filter=Q(status=ReservedCredit.Status.CANCELLED)),
    )
    return {
        "ledgers": ledgers,
        "active_ledgers": ledgers.filter(status=Ledger.Status.ACTIVE).count(),
        "progress_records": progress,
        "credit_counts": credit_counts,
        "total_contribution_events": contributions.count(),
        "pending_payout": payouts.filter(status=Payout.Status.PENDING).aggregate(total=Sum("net_amount"))["total"] or 0,
        "total_payouts": payouts.filter(status=Payout.Status.PAID).aggregate(total=Sum("net_amount"))["total"] or 0,
        "recent_activity": contributions.select_related("source_ledger", "beneficiary_ledger__member", "stage")[:10],
    }


def management_analytics():
    payouts = Payout.objects.all()
    contribution_activity = list(
        Contribution.objects.annotate(date=TruncDate("created_at"))
        .values("date").annotate(total=Count("id"), value=Sum("amount")).order_by("date")
    )
    payout_trend = list(
        payouts.annotate(date=TruncDate("created_at"))
        .values("date").annotate(total=Count("id"), value=Sum("net_amount")).order_by("date")
    )
    ledger_growth = list(
        Ledger.objects.annotate(date=TruncDate("created_at"))
        .values("date").annotate(total=Count("id")).order_by("date")
    )
    return {
        "total_ledgers": Ledger.objects.count(),
        "active_ledgers": Ledger.objects.filter(status=Ledger.Status.ACTIVE).count(),
        "completed_ledgers": Ledger.objects.filter(status=Ledger.Status.COMPLETED).count(),
        "ledgers_by_stage": list(Ledger.objects.values("current_stage__name").annotate(total=Count("id")).order_by("current_stage__number")),
        "pending_payouts": payouts.filter(status=Payout.Status.PENDING).count(),
        "approved_payouts": payouts.filter(status=Payout.Status.APPROVED).count(),
        "paid_payouts": payouts.filter(status=Payout.Status.PAID).count(),
        "total_payout_value": payouts.filter(status=Payout.Status.PAID).aggregate(total=Sum("net_amount"))["total"] or 0,
        "contribution_activity": contribution_activity,
        "payout_trend": payout_trend,
        "ledger_growth": ledger_growth,
    }
