from apps.hlp_contributions.models import Contribution
from django.db.models import Prefetch

from apps.hlp_ledgers.models import Ledger, StageProgress
from apps.hlp_payouts.models import Payout


def _apply(queryset, params, fields):
    for key, lookup in fields.items():
        value = params.get(key)
        if value:
            queryset = queryset.filter(**{lookup: value})
    if params.get("date_from"):
        queryset = queryset.filter(created_at__date__gte=params["date_from"])
    if params.get("date_to"):
        queryset = queryset.filter(created_at__date__lte=params["date_to"])
    return queryset


def ledger_report(params):
    queryset = Ledger.objects.select_related("member", "current_stage").prefetch_related(
        Prefetch(
            "stage_progress",
            queryset=StageProgress.objects.select_related("stage"),
            to_attr="report_stage_progress",
        )
    )
    return _apply(queryset, params, {"member": "member_id", "stage": "current_stage_id", "status": "status", "ledger": "ledger_number"})


def contribution_report(params):
    return _apply(Contribution.objects.select_related("source_ledger", "beneficiary_ledger", "stage"), params, {"stage": "stage_id", "status": "status", "ledger": "beneficiary_ledger__ledger_number", "member": "beneficiary_ledger__member_id"})


def payout_report(params):
    return _apply(Payout.objects.select_related("ledger__member", "stage"), params, {"stage": "stage_id", "status": "status", "ledger": "ledger__ledger_number", "member": "ledger__member_id"})
