from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.hlp_contributions.models import EnrollmentCharge
from apps.hlp_contributions.services.funding import (
    ENROLLMENT_FEE, create_reserved_credits, drain_pending_credits,
    validate_programme_policy,
)
from apps.hlp_ledgers.models import Ledger
from apps.hlp_ledgers.services import create_ledger
from help_lifeplus.paystack import verify_transaction

from .models import Member, MembershipApplication


def reconcile_enrollment(reference, *, drain=True):
    verified = verify_transaction(reference)
    return _apply_enrollment(reference, verified, drain=drain)


@transaction.atomic
def _apply_enrollment(reference, verified, *, drain):
    charge = EnrollmentCharge.objects.select_for_update().get(reference=reference)
    application = MembershipApplication.objects.select_for_update().get(user=charge.user)
    if verified.get('status') != 'success':
        return 'pending'
    metadata = verified.get('metadata') or {}
    if not isinstance(metadata, dict) or (
        charge.application_key != application.application_number
        or verified.get('reference') != reference
        or verified.get('currency') != charge.currency
        or charge.currency != 'NGN'
        or charge.amount != ENROLLMENT_FEE
        or verified.get('amount') != int(ENROLLMENT_FEE * 100)
        or str(metadata.get('application_id')) != str(application.pk)
        or str(metadata.get('user_id')) != str(charge.user_id)
    ):
        raise ValueError('Payment details do not match this application')
    if charge.status == EnrollmentCharge.Status.CONFIRMED:
        return 'confirmed'
    if charge.status == EnrollmentCharge.Status.DUPLICATE:
        return 'duplicate'
    if charge.status != EnrollmentCharge.Status.INITIATED:
        raise ValueError('Payment requires manual reconciliation')
    fee_kobo = verified.get('fees')
    if isinstance(fee_kobo, bool) or not isinstance(fee_kobo, int) or fee_kobo < 0:
        raise ValueError('Provider fee requires reconciliation')
    if (EnrollmentCharge.objects.filter(user=charge.user, status=EnrollmentCharge.Status.CONFIRMED).exclude(pk=charge.pk).exists()
            or application.payment_completed or Member.objects.filter(user=charge.user).exists()):
        charge.status = EnrollmentCharge.Status.DUPLICATE
        charge.confirmed_at = timezone.now()
        charge.save(update_fields=('status', 'confirmed_at'))
        return 'duplicate'
    validate_programme_policy()
    charge.provider_fee = Decimal(fee_kobo) / 100
    charge.status = EnrollmentCharge.Status.CONFIRMED
    charge.confirmed_at = timezone.now()
    charge.save(update_fields=('provider_fee', 'status', 'confirmed_at'))
    application.payment_completed = True
    application.payment_reference = reference
    application.payment_date = timezone.now()
    application.status = 'APPROVED'
    application.approval_date = timezone.now()
    application.save()
    member = Member.objects.get(user=charge.user)
    if Ledger.objects.filter(member=member).exists():
        raise ValueError('Existing ledger requires manual reconciliation')
    ledger = create_ledger(member, funding_charge=charge)
    charge.ledger = ledger
    charge.save(update_fields=('ledger',))
    create_reserved_credits(ledger, charge)
    if drain:
        drain_pending_credits()
    return 'confirmed'
