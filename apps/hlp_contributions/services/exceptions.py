from django.db import transaction

from apps.hlp_core.services import audit_event, has_management_permission, is_member_eligible
from apps.hlp_ledgers.locking import lock_workflow
from apps.hlp_ledgers.models import Ledger

from ..models import EnrollmentCharge, ReservedCredit


@transaction.atomic
def change_charge_status(charge, *, status, actor, evidence_reference):
    if not has_management_permission(actor, action="reconcile_enrollment_charge", obj=charge):
        raise PermissionError("Charge reconciliation requires management permission")
    if not isinstance(evidence_reference, str) or not evidence_reference.strip():
        raise ValueError("A provider or case reference is required")
    if status not in (EnrollmentCharge.Status.DISPUTED, EnrollmentCharge.Status.REVERSED, EnrollmentCharge.Status.CONFIRMED):
        raise ValueError("Unsupported charge transition")
    lock_workflow()
    charge = EnrollmentCharge.objects.select_for_update().select_related("ledger__member").get(pk=charge.pk)
    if status == charge.status:
        return charge
    if charge.status == EnrollmentCharge.Status.CONFIRMED and status in (EnrollmentCharge.Status.DISPUTED, EnrollmentCharge.Status.REVERSED):
        charge.status = status
        charge.save(update_fields=("status",))
        if charge.ledger_id:
            Ledger.objects.filter(pk=charge.ledger_id, status=Ledger.Status.ACTIVE).update(status=Ledger.Status.SUSPENDED)
        if status == EnrollmentCharge.Status.REVERSED and charge.ledger_id:
            ReservedCredit.objects.filter(ledger_id=charge.ledger_id, status__in=(ReservedCredit.Status.RESERVED, ReservedCredit.Status.PENDING)).update(status=ReservedCredit.Status.CANCELLED)
    elif charge.status == EnrollmentCharge.Status.DISPUTED and status in (EnrollmentCharge.Status.CONFIRMED, EnrollmentCharge.Status.REVERSED):
        charge.status = status
        charge.save(update_fields=("status",))
        if charge.ledger_id:
            if status == EnrollmentCharge.Status.CONFIRMED:
                if is_member_eligible(charge.ledger.member):
                    Ledger.objects.filter(pk=charge.ledger_id, status=Ledger.Status.SUSPENDED).update(status=Ledger.Status.ACTIVE)
            else:
                ReservedCredit.objects.filter(ledger_id=charge.ledger_id, status__in=(ReservedCredit.Status.RESERVED, ReservedCredit.Status.PENDING)).update(status=ReservedCredit.Status.CANCELLED)
    else:
        raise ValueError("Charge status transition requires manual reconciliation")
    audit_event(actor, "enrollment_charge_status_changed", charge, {"status": status, "evidence_reference": evidence_reference})
    return charge
