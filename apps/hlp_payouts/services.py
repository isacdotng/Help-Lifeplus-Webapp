from django.db import transaction
from django.utils import timezone

from apps.hlp_core.services import audit_event, has_management_permission, notify_member, record_external_payment
from apps.hlp_core.utils import generate_reference
from apps.hlp_core.conf import get_setting, payment_reference as validate_payment_reference
from apps.hlp_ledgers.locking import lock_workflow
from members.models import MembershipApplication
from .models import Payout


@transaction.atomic
def create_stage_payout(ledger, stage, actor=None):
    payout, created = Payout.objects.get_or_create(
        ledger=ledger,
        stage=stage,
        defaults={
            "reference": generate_reference("HLP-P", 40),
            "gross_amount": stage.gross_amount,
            "programme_deduction": stage.programme_deduction,
            "net_amount": stage.net_payout,
        },
    )
    if created:
        audit_event(actor, "payout_created", payout)
        notify_member(ledger.member, "payout_created", {"reference": payout.reference, "net_amount": str(payout.net_amount)})
    return payout


def _authorize(actor, action, payout):
    if not has_management_permission(actor, action=action, obj=payout):
        raise PermissionError(f"Not permitted to {action} payout")


def _require_bank_review_cleared(payout):
    application = payout.ledger.member.application
    if application and application.bank_verification_status == MembershipApplication.BankVerificationStatus.REVIEW_REQUIRED:
        raise ValueError('Payout is on hold pending bank-name review')


@transaction.atomic
def approve_payout(payout, actor):
    lock_workflow()
    payout = Payout.objects.select_for_update().get(pk=payout.pk)
    _authorize(actor, "approve", payout)
    _require_bank_review_cleared(payout)
    if payout.status == Payout.Status.APPROVED:
        return payout
    if payout.status != Payout.Status.PENDING:
        raise ValueError("Only pending payouts can be approved")
    from apps.hlp_contributions.services.liquidity import require_payout_liquidity
    require_payout_liquidity(payout)
    payout.status = Payout.Status.APPROVED
    payout.approved_by = actor
    payout.approved_at = timezone.now()
    payout.save(update_fields=("status", "approved_by", "approved_at"))
    audit_event(actor, "payout_approved", payout)
    notify_member(payout.ledger.member, "payout_approved", {"reference": payout.reference})
    return payout


@transaction.atomic
def reject_payout(payout, actor):
    payout = Payout.objects.select_for_update().get(pk=payout.pk)
    _authorize(actor, "reject", payout)
    if payout.status == Payout.Status.REJECTED:
        return payout
    if payout.status not in (Payout.Status.PENDING, Payout.Status.APPROVED):
        raise ValueError("Paid payouts cannot be rejected")
    payout.status = Payout.Status.REJECTED
    payout.save(update_fields=("status",))
    audit_event(actor, "payout_rejected", payout)
    return payout


@transaction.atomic
def mark_payout_paid(payout, actor, *, payment_reference=""):
    if not isinstance(payment_reference, str):
        raise ValueError("Payment reference must be text")
    lock_workflow()
    payout = Payout.objects.select_for_update(of=("self",)).select_related("ledger__member").get(pk=payout.pk)
    _authorize(actor, "mark_paid", payout)
    if payout.status == Payout.Status.PAID:
        if payment_reference and payment_reference != payout.payment_reference:
            raise ValueError("Paid payout already has a different payment reference")
        return payout
    if payout.status != Payout.Status.APPROVED:
        raise ValueError("Only approved payouts can be marked paid")
    _require_bank_review_cleared(payout)
    from apps.hlp_contributions.services.liquidity import require_payout_liquidity
    require_payout_liquidity(payout)
    if payment_reference:
        payment_reference = validate_payment_reference(payment_reference)
    if get_setting("PAYMENT_HANDLER"):
        # The adapter must deduplicate by payout reference: a provider action
        # cannot be undone if this DB transaction subsequently rolls back.
        external = record_external_payment(payout=payout, actor=actor,
                                           payment_reference=payment_reference,
                                           idempotency_key=payout.reference)
        if external is None or external is False:
            raise ValueError("Payment handler did not confirm payment")
        confirmed_reference = validate_payment_reference(getattr(external, "reference", external))
        if payment_reference and payment_reference != confirmed_reference:
            raise ValueError("Payment handler returned a different payment reference")
        payment_reference = confirmed_reference
    else:
        payment_reference = validate_payment_reference(payment_reference)
    payout.status = Payout.Status.PAID
    payout.paid_at = timezone.now()
    payout.payment_reference = payment_reference
    payout.save(update_fields=("status", "paid_at", "payment_reference"))
    audit_event(actor, "payout_marked_paid", payout)
    notify_member(payout.ledger.member, "payout_paid", {"reference": payout.reference})
    return payout
