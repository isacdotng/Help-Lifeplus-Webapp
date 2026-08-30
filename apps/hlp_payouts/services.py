from django.db import transaction
from django.utils import timezone

from apps.hlp_core.services import audit_event, has_management_permission, notify_member, record_external_payment
from apps.hlp_core.utils import generate_reference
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


@transaction.atomic
def approve_payout(payout, actor):
    payout = Payout.objects.select_for_update().get(pk=payout.pk)
    _authorize(actor, "approve", payout)
    if payout.status == Payout.Status.APPROVED:
        return payout
    if payout.status != Payout.Status.PENDING:
        raise ValueError("Only pending payouts can be approved")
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
    payout = Payout.objects.select_for_update().select_related("ledger__member").get(pk=payout.pk)
    _authorize(actor, "mark_paid", payout)
    if payout.status == Payout.Status.PAID:
        return payout
    if payout.status != Payout.Status.APPROVED:
        raise ValueError("Only approved payouts can be marked paid")
    external = record_external_payment(payout=payout, actor=actor, payment_reference=payment_reference)
    if external and not payment_reference:
        payment_reference = str(getattr(external, "reference", external))
    payout.status = Payout.Status.PAID
    payout.paid_at = timezone.now()
    payout.payment_reference = payment_reference
    payout.save(update_fields=("status", "paid_at", "payment_reference"))
    audit_event(actor, "payout_marked_paid", payout)
    notify_member(payout.ledger.member, "payout_paid", {"reference": payout.reference})
    return payout
