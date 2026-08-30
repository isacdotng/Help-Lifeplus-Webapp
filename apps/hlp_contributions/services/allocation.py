from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.hlp_core.conf import get_setting
from apps.hlp_core.exceptions import NoEligibleFIFOTarget
from apps.hlp_core.services import audit_event
from apps.hlp_core.utils import generate_reference
from apps.hlp_ledgers.models import Ledger, StageProgress
from ..models import Contribution
from ..selectors import find_next_fifo_target
from .progression import increment_progress


@transaction.atomic
def allocate_contribution(source_ledger, *, amount=None, reference=None, idempotency_key=None, actor=None):
    if idempotency_key:
        existing = Contribution.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing
    target = find_next_fifo_target(lock=True, exclude_ledger=source_ledger)
    if target is None:
        raise NoEligibleFIFOTarget("The FIFO queue has no eligible stage progress")
    target = StageProgress.objects.select_for_update().get(pk=target.pk)
    if target.status != StageProgress.Status.ACTIVE or target.current_count >= target.required_count:
        raise NoEligibleFIFOTarget("FIFO target is no longer eligible; retry allocation")
    source_ledger = Ledger.objects.select_for_update().get(pk=source_ledger.pk)
    if source_ledger.status != Ledger.Status.ACTIVE:
        raise ValueError("Source ledger must be active")
    try:
        contribution_amount = Decimal(str(amount if amount is not None else get_setting("CONTRIBUTION_AMOUNT")))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Contribution amount must be a valid Decimal value") from exc
    if contribution_amount <= 0:
        raise ValueError("Contribution amount must be greater than zero")
    try:
        with transaction.atomic():
            contribution = Contribution.objects.create(
                reference=reference or generate_reference("HLP-C", 40),
                idempotency_key=idempotency_key,
                source_ledger=source_ledger,
                beneficiary_ledger=target.ledger,
                stage=target.stage,
                amount=contribution_amount,
            )
    except IntegrityError:
        if idempotency_key:
            return Contribution.objects.get(idempotency_key=idempotency_key)
        raise
    increment_progress(target, actor=actor, contribution=contribution)
    audit_event(actor, "contribution_allocated", contribution)
    return contribution
