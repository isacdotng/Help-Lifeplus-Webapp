from django.db import IntegrityError, transaction
from django.conf import settings

from apps.hlp_core.conf import contribution_amount, money, payment_reference as validate_payment_reference
from apps.hlp_core.exceptions import IdempotencyConflict, MemberIneligible, NoEligibleFIFOTarget
from apps.hlp_core.services import audit_event, require_eligible_member, verify_contribution
from apps.hlp_core.utils import generate_reference
from apps.hlp_ledgers.locking import lock_workflow
from apps.hlp_ledgers.models import Ledger
from ..models import Contribution
from ..selectors import eligible_fifo_queue
from .progression import increment_progress


def _check_replay(existing, source_id, amount, payment_reference, reference):
    if (existing.source_ledger_id != source_id or existing.payment_reference != payment_reference
            or (amount is not None and existing.amount != money(amount))
            or (reference is not None and existing.reference != reference)
            or existing.status != Contribution.Status.COMPLETED):
        raise IdempotencyConflict("Transaction identity was already used for a different contribution")
    return existing


@transaction.atomic
def allocate_contribution(source_ledger, *, payment_reference, idempotency_key,
                          amount=None, reference=None, actor=None):
    """Record one verified payment, then allocate it to the eligible queue head.

    With no verification adapter this is a management-only manual confirmation.
    Replays must retain the original source, amount and payment identity.
    """
    if getattr(settings, "HELP_LIFEPLUS_ENROLLMENT_REQUIRED", True):
        raise ValueError("Additional contribution payments are disabled; use reserved credits")
    payment_reference = validate_payment_reference(payment_reference)
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 100:
        raise ValueError("An idempotency key of 1–100 characters is required")
    if reference is not None and (not isinstance(reference, str) or not reference.strip() or len(reference) > 50):
        raise ValueError("Contribution reference must have 1–50 characters")
    lock_workflow()
    source_ledger = Ledger.objects.select_for_update().get(pk=source_ledger.pk)
    # A changed programme price or completed source must not prevent receipt
    # lookup on a genuine retry. Authorization still applies to replays.
    existing = Contribution.objects.filter(idempotency_key=idempotency_key).first()
    if amount is not None:
        value = money(amount)
    elif existing:
        value = existing.amount
    else:
        value = contribution_amount()
    verify_contribution(source_ledger=source_ledger, amount=value,
                        payment_reference=payment_reference, actor=actor)
    if existing:
        return _check_replay(existing, source_ledger.pk, amount, payment_reference, reference)
    if Contribution.objects.filter(payment_reference=payment_reference).exists():
        raise IdempotencyConflict("This payment already funds a contribution; retry with its original key")
    if value != contribution_amount():
        raise ValueError("Contribution amount must equal the configured contribution amount")
    if hasattr(source_ledger, "enrollment_charge"):
        raise ValueError("Funded ledgers use their reserved credits; no further payment is due")
    require_eligible_member(source_ledger.member)
    if source_ledger.status != Ledger.Status.ACTIVE:
        raise ValueError("Source ledger must be active")
    target = None
    for candidate in eligible_fifo_queue(exclude_source_member=source_ledger.member).iterator(chunk_size=100):
        try:
            require_eligible_member(candidate.ledger.member)
        except MemberIneligible:
            continue
        target = candidate
        break
    if target is None:
        raise NoEligibleFIFOTarget("The FIFO queue has no eligible stage progress")
    try:
        with transaction.atomic():
            contribution = Contribution.objects.create(
                reference=reference or generate_reference("HLP-C", 40),
                idempotency_key=idempotency_key, payment_reference=payment_reference,
                source_ledger=source_ledger, source_member=source_ledger.member, beneficiary_ledger=target.ledger,
                stage=target.stage, amount=value,
            )
    except IntegrityError:
        existing = Contribution.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return _check_replay(existing, source_ledger.pk, value, payment_reference, reference)
        raise
    increment_progress(target, actor=actor, contribution=contribution)
    audit_event(actor, "contribution_allocated", contribution,
                {"payment_reference": payment_reference, "amount": str(value)})
    return contribution
