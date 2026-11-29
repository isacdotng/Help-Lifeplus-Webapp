import json
from functools import wraps

from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db import models
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from apps.hlp_contributions.models import Contribution
from apps.hlp_core.services import has_management_permission
from apps.hlp_core.exceptions import ConfigurationError, IdempotencyConflict, MemberIneligible, NoActiveStage, NoEligibleFIFOTarget
from apps.hlp_ledgers.models import Ledger, Stage
from apps.hlp_ledgers.selectors import ledgers_for_user, management_analytics, member_dashboard_data
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.services import approve_payout, mark_payout_paid, reject_payout
from .serializers import contribution_data, ledger_data, payout_data, progress_data, stage_data


def api_login_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"detail": "Authentication required"}, status=401)
        return view(request, *args, **kwargs)
    return wrapped


def _items(request, queryset, serializer):
    try:
        page_size = min(max(int(request.GET.get("page_size", 50)), 1), 100)
    except (TypeError, ValueError):
        page_size = 50
    paginator = Paginator(queryset, page_size)
    try:
        page = paginator.page(request.GET.get("page", 1))
    except (EmptyPage, PageNotAnInteger):
        return JsonResponse({"detail": "Invalid page"}, status=400)
    return JsonResponse({
        "count": paginator.count,
        "page": page.number,
        "pages": paginator.num_pages,
        "results": [serializer(item) for item in page.object_list],
    })


def _owned_ledger(user, pk):
    return get_object_or_404(ledgers_for_user(user), pk=pk)


@api_login_required
@require_GET
def ledgers(request):
    return _items(request, ledgers_for_user(request.user), ledger_data)


@api_login_required
@require_GET
def ledger_detail(request, pk):
    return JsonResponse(ledger_data(_owned_ledger(request.user, pk), detail=True))


@api_login_required
@require_GET
def ledger_progress(request, pk):
    ledger = _owned_ledger(request.user, pk)
    return _items(request, ledger.stage_progress.select_related("stage").all(), progress_data)


@api_login_required
@require_GET
def ledger_contributions(request, pk):
    ledger = _owned_ledger(request.user, pk)
    values = Contribution.objects.filter(
        models.Q(source_ledger=ledger) | models.Q(beneficiary_ledger=ledger)
    ).distinct().select_related("source_ledger", "beneficiary_ledger", "stage")
    return _items(request, values, contribution_data)


@api_login_required
@require_GET
def payouts(request):
    values = Payout.objects.filter(ledger__in=ledgers_for_user(request.user)).select_related("ledger", "stage")
    return _items(request, values, payout_data)


@api_login_required
@require_GET
def payout_detail(request, pk):
    item = get_object_or_404(Payout.objects.select_related("ledger", "stage"), pk=pk, ledger__in=ledgers_for_user(request.user))
    return JsonResponse(payout_data(item))


@api_login_required
@require_GET
def dashboard(request):
    data = member_dashboard_data(request.user)
    return JsonResponse({"active_ledgers": data["active_ledgers"], "pending_payout": str(data["pending_payout"]), "total_payouts": str(data["total_payouts"]), "total_contribution_events": data["total_contribution_events"], "ledgers": [ledger_data(item) for item in data["ledgers"]]})


@api_login_required
@require_GET
def stages(request):
    return _items(request, Stage.objects.filter(is_active=True), stage_data)


def _management_required(request):
    if not has_management_permission(request.user, action="api_management"):
        raise PermissionError


@api_login_required
@require_GET
def admin_ledgers(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    return _items(request, Ledger.objects.select_related("current_stage"), ledger_data)


@api_login_required
@require_GET
def admin_contributions(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    return _items(request, Contribution.objects.select_related("source_ledger", "beneficiary_ledger", "stage"), contribution_data)


@api_login_required
@require_GET
def admin_payouts(request):
    try: _management_required(request)
    except PermissionError: return JsonResponse({"detail": "Forbidden"}, status=403)
    return _items(request, Payout.objects.select_related("ledger", "stage"), payout_data)


@api_login_required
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


@api_login_required
@require_POST
def payout_action(request, pk, action):
    try:
        _management_required(request)
    except PermissionError:
        return JsonResponse({"detail": "Forbidden"}, status=403)
    item = get_object_or_404(Payout, pk=pk)
    try:
        body = json.loads(request.body or b"{}")
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object")
        handlers = {"approve": approve_payout, "reject": reject_payout}
        if action == "mark-paid":
            item = mark_payout_paid(item, request.user, payment_reference=body.get("payment_reference", ""))
        elif action in handlers:
            item = handlers[action](item, request.user)
        else:
            raise Http404
    except PermissionError:
        return JsonResponse({"detail": "Forbidden"}, status=403)
    except (ValueError, json.JSONDecodeError):
        return JsonResponse({"detail": "Invalid payout action request"}, status=400)
    return JsonResponse(payout_data(Payout.objects.select_related("ledger", "stage").get(pk=item.pk)))


def _object_body(request):
    body = json.loads(request.body or b'{}')
    if not isinstance(body, dict):
        raise ValueError('Expected a JSON object')
    return body


@api_login_required
@require_POST
def admin_create_ledger(request):
    from apps.hlp_core.services import get_member_model
    from apps.hlp_ledgers.services import create_ledger

    try:
        _management_required(request)
        body = _object_body(request)
        member = get_object_or_404(get_member_model(), pk=int(body['member_id']))
        ledger = create_ledger(member, actor=request.user)
    except PermissionError:
        return JsonResponse({'detail': 'Forbidden'}, status=403)
    except (KeyError, TypeError, ValueError, ConfigurationError, MemberIneligible, NoActiveStage):
        return JsonResponse({'detail': 'Invalid ledger request or programme configuration'}, status=400)
    return JsonResponse(ledger_data(ledger), status=201)


@api_login_required
@require_POST
def admin_record_contribution(request):
    from apps.hlp_contributions.services import allocate_contribution

    try:
        _management_required(request)
        body = _object_body(request)
        ledger = get_object_or_404(Ledger, pk=int(body['source_ledger_id']))
        item = allocate_contribution(
            ledger, payment_reference=body['payment_reference'],
            idempotency_key=body['idempotency_key'], amount=body.get('amount'), actor=request.user,
        )
    except PermissionError:
        return JsonResponse({'detail': 'Forbidden'}, status=403)
    except IdempotencyConflict:
        return JsonResponse({'detail': 'Conflicting transaction identity'}, status=409)
    except NoEligibleFIFOTarget:
        return JsonResponse({'detail': 'No eligible FIFO target'}, status=409)
    except (KeyError, TypeError, ValueError, ConfigurationError, MemberIneligible):
        return JsonResponse({'detail': 'Invalid or unconfirmed contribution'}, status=400)
    return JsonResponse(contribution_data(item))
