from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.hlp_core.conf import contribution_amount
from apps.hlp_core.services import audit_event, is_member_eligible, require_eligible_member
from apps.hlp_core.utils import generate_reference
from apps.hlp_ledgers.locking import lock_workflow
from apps.hlp_ledgers.models import Ledger, Stage

from ..models import Contribution, EnrollmentCharge, ReservedCredit
from ..selectors import eligible_fifo_queue
from .progression import increment_progress


ADMIN_SHARE = Decimal("1000.00")
PROGRAMME_SHARE = Decimal("1800.00")
ENROLLMENT_FEE = ADMIN_SHARE + PROGRAMME_SHARE


def validate_programme_policy():
    amount = contribution_amount()
    stages = list(Stage.objects.filter(is_active=True, required_contributions__gt=0).order_by("number"))
    if Decimal(str(settings.MEMBERSHIP_FEE)) != ENROLLMENT_FEE or amount != Decimal("200.00") or len(stages) != 9:
        raise ValueError("The approved one-payment, nine-credit programme policy is not configured")
    if [stage.number for stage in stages] != list(range(2, 11)):
        raise ValueError("The nine approved contributory stages must be active")
    required_counts = (4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144)
    approved_deductions = (0, 0, 11200, 19600, 42000, 140000, 336000, 1008000, 1400000)
    for stage, required, deduction in zip(stages, required_counts, approved_deductions):
        if (stage.required_contributions != required or stage.programme_deduction != deduction
                or stage.gross_amount != required * amount
                or stage.net_payout != stage.gross_amount - stage.programme_deduction):
            raise ValueError(f"Configure and review the approved payout policy for {stage.name}")
    return stages


def create_reserved_credits(ledger, charge):
    if charge.status != EnrollmentCharge.Status.CONFIRMED or charge.ledger_id != ledger.pk:
        raise ValueError("A confirmed enrollment charge must fund this ledger")
    stages = validate_programme_policy()
    if ReservedCredit.objects.filter(ledger=ledger).exists():
        return
    ReservedCredit.objects.bulk_create([
        ReservedCredit(ledger=ledger, stage=stage, ordinal=ordinal, amount=contribution_amount())
        for ordinal, stage in enumerate(stages, 1)
    ])
    release_credit_for_stage(ledger, stages[0])


def release_credit_for_stage(ledger, stage):
    credit = ReservedCredit.objects.select_for_update().get(ledger=ledger, stage=stage)
    if credit.status == ReservedCredit.Status.RESERVED:
        credit.status = ReservedCredit.Status.PENDING
        credit.released_at = timezone.now()
        credit.save(update_fields=("status", "released_at"))
        audit_event(None, "reserved_credit_released", credit, {"stage": stage.name})
    return credit


@transaction.atomic
def drain_pending_credits(*, limit=100):
    lock_workflow()
    allocated = 0
    while limit is None or allocated < limit:
        progressed = False
        pending = ReservedCredit.objects.filter(status=ReservedCredit.Status.PENDING).select_related("ledger__member", "stage").order_by("released_at", "id")
        for credit in pending.iterator(chunk_size=100):
            source = credit.ledger
            if source.status != Ledger.Status.ACTIVE or not is_member_eligible(source.member):
                continue
            target = None
            for candidate in eligible_fifo_queue(exclude_source_member=source.member).iterator(chunk_size=100):
                if is_member_eligible(candidate.ledger.member):
                    target = candidate
                    break
            if target is None:
                continue
            require_eligible_member(source.member)
            contribution = Contribution.objects.create(
                reference=generate_reference("HLP-C", 40),
                idempotency_key=f"reserved-credit:{credit.pk}",
                source_ledger=source,
                source_member=source.member,
                beneficiary_ledger=target.ledger,
                stage=target.stage,
                amount=credit.amount,
            )
            credit.status = ReservedCredit.Status.ALLOCATED
            credit.contribution = contribution
            credit.save(update_fields=("status", "contribution"))
            increment_progress(target, contribution=contribution)
            audit_event(None, "reserved_credit_allocated", credit, {"contribution": contribution.reference})
            allocated += 1
            progressed = True
            break
        if not progressed:
            break
    return allocated
