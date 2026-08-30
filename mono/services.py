import logging
import re
from datetime import timedelta
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from audit.services import log_action
from .client import MonoClient, MonoAPIError
from .matching import deserialize_lines, find_matches, normalise_statement
from .models import BankStatementSnapshot, LinkedBankAccount, TransactionBankCheck

logger = logging.getLogger(__name__)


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

    try:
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
    except Exception as exc:
        # The Mono statement contract is unverified (ledger R1): a payload that
        # deviates from it can make normalise_statement raise. Fail the snapshot
        # cleanly instead of 500ing. Do NOT persist the malformed raw, and keep
        # the error to the exception class name only (no body, no amounts).
        logger.warning("mono statement parse failed: %s", exc.__class__.__name__)
        return BankStatementSnapshot.objects.create(
            linked_account=account, transactions=[], raw={}, status="failed",
            error=f"could not parse statement: {exc.__class__.__name__}"[:500],
        )
    account.last_refreshed_at = timezone.now()
    account.token_status = "ok"
    account.save(update_fields=["last_refreshed_at", "token_status"])
    if actor:
        log_action(actor, "bank_statement_refreshed", account)
    return snap


_PURPOSE_BY_FLOW = {
    ("savings", "deposit"): ("savings_deposit", "credit"),
    ("savings", "withdrawal"): ("savings_withdrawal", "debit"),
    ("loan", "disbursement"): ("loan_disbursement", "debit"),
    ("loan", "repayment"): ("loan_repayment", "credit"),
}


def _member_of(transaction):
    if hasattr(transaction, "savings_plan"):
        return transaction.savings_plan.user
    return transaction.loan.user


def _flow(transaction):
    if transaction.__class__.__name__ == "SavingsTransaction":
        return "savings", transaction.transaction_type
    return "loan", transaction.transaction_type


def _narration_terms(transaction, member):
    terms = [getattr(transaction, "reference_number", "") or "",
             member.first_name or "", member.last_name or ""]
    profile = getattr(member, "userprofile", None)
    phone = re.sub(r"\D", "", getattr(profile, "phone_number", "") or "")
    if len(phone) >= 7:
        terms.append(phone)
    return [t for t in terms if t]


def _record(transaction, actor, *, result, snapshot=None, lines=None):
    ct = ContentType.objects.get_for_model(transaction.__class__)
    chk = TransactionBankCheck.objects.create(
        content_type=ct, object_id=transaction.pk, snapshot=snapshot,
        result=result, matched_lines=lines or [], run_by=actor,
    )
    log_action(actor, "transaction_bank_checked", transaction,
               description=f"{result}")
    return chk


def run_bank_check(transaction, *, actor):
    if not settings.MONO_RECONCILIATION_ENABLED:
        return _record(transaction, actor, result="unavailable")

    system, ttype = _flow(transaction)
    mapping = _PURPOSE_BY_FLOW.get((system, ttype))
    if not mapping:
        return _record(transaction, actor, result="unavailable")
    purpose, direction = mapping

    account = LinkedBankAccount.objects.filter(purpose=purpose, is_active=True).first()
    if not account:
        return _record(transaction, actor, result="unavailable")

    snapshot = refresh_snapshot(account, actor=actor)
    if snapshot.status != "ready":
        return _record(transaction, actor, result="unavailable", snapshot=snapshot)

    member = _member_of(transaction)
    txn_dt = getattr(transaction, "transaction_date", None) or transaction.payment_date
    txn_date = timezone.localtime(txn_dt).date()
    matches = find_matches(
        deserialize_lines(snapshot),
        direction=direction,
        amount=transaction.amount,
        on_or_after=txn_date - timedelta(days=settings.MONO_MATCH_LOOKBACK_DAYS),
        on_or_before=txn_date + timedelta(days=settings.MONO_MATCH_LOOKAHEAD_DAYS),
        narration_terms=_narration_terms(transaction, member),
        amount_tolerance=settings.MONO_MATCH_AMOUNT_TOLERANCE,
    )
    lines = [
        {**m["line"], "date": m["line"]["date"].isoformat(),
         "amount": str(m["line"]["amount"]), "balance": str(m["line"]["balance"]),
         "strength": m["strength"]}
        for m in matches
    ]
    return _record(transaction, actor,
                   result="matched" if lines else "no_match",
                   snapshot=snapshot, lines=lines)
