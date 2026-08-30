import json

from django.contrib.auth.decorators import login_required
from django.db import models
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from apps.hlp_contributions.models import Contribution
from apps.hlp_core.services import has_management_permission
from apps.hlp_ledgers.models import Ledger, Stage
from apps.hlp_ledgers.selectors import ledgers_for_user, management_analytics, member_dashboard_data
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.services import approve_payout, mark_payout_paid, reject_payout
from .serializers import contribution_data, ledger_data, payout_data, progress_data, stage_data


def _items(values):
    return JsonResponse({"results": list(values)})


def _owned_ledger(user, pk):
    return get_object_or_404(ledgers_for_user(user), pk=pk)


@login_required
@require_GET
def ledgers(request):
    return _items(ledger_data(item) for item in ledgers_for_user(request.user))


@login_required
@require_GET
def ledger_detail(request, pk):
    return JsonResponse(ledger_data(_owned_ledger(request.user, pk), detail=True))


@login_required
@require_GET
def ledger_progress(request, pk):
    ledger = _owned_ledger(request.user, pk)
    return _items(progress_data(item) for item in ledger.stage_progress.select_related("stage").all())


@login_required
@require_GET
def ledger_contributions(request, pk):
    ledger = _owned_ledger(request.user, pk)
    values = Contribution.objects.filter(
        models.Q(source_ledger=ledger) | models.Q(beneficiary_ledger=ledger)
    ).distinct().select_related("source_ledger", "beneficiary_ledger", "stage")
    return _items(contribution_data(item) for item in values)


@login_required
@require_GET
def payouts(request):
    values = Payout.objects.filter(ledger__in=ledgers_for_user(request.user)).select_related("ledger", "stage")
    return _items(payout_data(item) for item in values)


@login_required
@require_GET
def payout_detail(request, pk):
    item = get_object_or_404(Payout.objects.select_related("ledger", "stage"), pk=pk, ledger__in=ledgers_for_user(request.user))
    return JsonResponse(payout_data(item))


@login_required
@require_GET
def dashboard(request):
    data = member_dashboard_data(request.user)
    return JsonResponse({"active_ledgers": data["active_ledgers"], "pending_payout": str(data["pending_payout"]), "total_payouts": str(data["total_payouts"]), "total_contribution_events": data["total_contribution_events"], "ledgers": [ledger_data(item) for item in data["ledgers"]]})


@login_required
@require_GET
def stages(request):
    return _items(stage_data(item) for item in Stage.objects.filter(is_active=True))


def _management_required(request):
    if not has_management_permission(request.user, action="api_management"):
        raise PermissionError


@login_required
@require_GET
def admin_ledgers(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    return _items(ledger_data(item) for item in Ledger.objects.select_related("current_stage"))


@login_required
@require_GET
def admin_contributions(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    return _items(contribution_data(item) for item in Contribution.objects.select_related("source_ledger", "beneficiary_ledger", "stage"))


@login_required
@require_GET
def admin_payouts(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    return _items(payout_data(item) for item in Payout.objects.select_related("ledger", "stage"))


@login_required
@require_GET
def admin_dashboard(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    data = management_analytics()
    data["total_payout_value"] = str(data["total_payout_value"])
    for series in ("contribution_activity", "payout_trend"):
        for point in data[series]:
            point["date"] = point["date"].isoformat()
            if "value" in point:
                point["value"] = str(point["value"])
    for point in data["ledger_growth"]:
        point["date"] = point["date"].isoformat()
    return JsonResponse(data)


@login_required
@require_POST
def payout_action(request, pk, action):
    item = get_object_or_404(Payout, pk=pk)
    try:
        body = json.loads(request.body or b"{}")
        handlers = {"approve": approve_payout, "reject": reject_payout}
        if action == "mark-paid":
            item = mark_payout_paid(item, request.user, payment_reference=body.get("payment_reference", ""))
        elif action in handlers:
            item = handlers[action](item, request.user)
        else:
            raise Http404
    except PermissionError:
        return JsonResponse({"detail": "Forbidden"}, status=403)
    except (ValueError, json.JSONDecodeError) as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(payout_data(Payout.objects.select_related("ledger", "stage").get(pk=item.pk)))
