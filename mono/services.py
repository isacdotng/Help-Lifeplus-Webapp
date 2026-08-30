from datetime import timedelta
from django.conf import settings
from django.utils import timezone

from audit.services import log_action
from .client import MonoClient, MonoAPIError
from .matching import normalise_statement
from .models import BankStatementSnapshot


def latest_ready_snapshot(account):
    return account.snapshots.filter(status="ready").order_by("-fetched_at").first()


def _is_fresh(snapshot):
    if not snapshot:
        return False
    age = timezone.now() - snapshot.fetched_at
    return age <= timedelta(minutes=settings.MONO_SNAPSHOT_MAX_AGE_MINUTES)


def refresh_snapshot(account, *, force=False, actor=None):
    current = latest_ready_snapshot(account)
    if current and _is_fresh(current) and not force:
        return current

    client = MonoClient()
    try:
        raw = client.get_statement(account.mono_account_id, settings.MONO_STATEMENT_PERIOD)
    except MonoAPIError as exc:
        snap = BankStatementSnapshot.objects.create(
            linked_account=account, transactions=[], raw={}, status="failed",
            error=exc.message[:500],
        )
        if exc.status in (401, 403):
            account.token_status = "reauth_required"
            account.save(update_fields=["token_status"])
        return snap

    lines = normalise_statement(raw)
    dates = [l["date"] for l in lines]
    snap = BankStatementSnapshot.objects.create(
        linked_account=account,
        transactions=[
            {**l, "date": l["date"].isoformat(),
             "amount": str(l["amount"]), "balance": str(l["balance"])}
            for l in lines
        ],
        raw=raw,
        status="ready",
        from_date=min(dates) if dates else None,
        to_date=max(dates) if dates else None,
    )
    account.last_refreshed_at = timezone.now()
    account.token_status = "ok"
    account.save(update_fields=["last_refreshed_at", "token_status"])
    if actor:
        log_action(actor, "bank_statement_refreshed", account)
    return snap
