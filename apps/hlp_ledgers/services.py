from django.db import transaction
from django.utils import timezone

from apps.hlp_core.exceptions import MemberIneligible, NoActiveStage
from apps.hlp_core.services import audit_event, is_member_eligible, notify_member
from apps.hlp_core.utils import generate_reference
from .models import Ledger, Stage, StageProgress


@transaction.atomic
def create_ledger(member, actor=None, *, activate=True):
    if not is_member_eligible(member):
        raise MemberIneligible("Member is not eligible for HELP-LIFEPLUS")
    first_stage = Stage.objects.filter(is_active=True, required_contributions__gt=0).order_by("number").first()
    if not first_stage:
        raise NoActiveStage("Configure at least one active HELP-LIFEPLUS stage")
    ledger = Ledger.objects.create(member=member, ledger_number=generate_reference("HLP-L", 24), current_stage=first_stage)
    audit_event(actor, "ledger_created", ledger)
    if activate:
        ledger = activate_ledger(ledger, actor=actor)
    return ledger


@transaction.atomic
def activate_ledger(ledger, actor=None):
    ledger = Ledger.objects.select_for_update().get(pk=ledger.pk)
    if ledger.status == Ledger.Status.ACTIVE:
        return ledger
    if ledger.status != Ledger.Status.PENDING:
        raise ValueError("Only pending ledgers can be activated")
    now = timezone.now()
    ledger.status = Ledger.Status.ACTIVE
    ledger.activated_at = now
    ledger.save(update_fields=("status", "activated_at"))
    StageProgress.objects.get_or_create(
        ledger=ledger,
        stage=ledger.current_stage,
        defaults={"required_count": ledger.current_stage.required_contributions, "status": StageProgress.Status.ACTIVE, "entered_at": now},
    )
    audit_event(actor, "ledger_activated", ledger)
    notify_member(ledger.member, "ledger_activated", {"ledger": ledger.ledger_number})
    return ledger
