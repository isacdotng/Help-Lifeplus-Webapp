from django.db import transaction
from django.utils import timezone

from apps.hlp_core.exceptions import NoActiveStage
from apps.hlp_core.conf import contribution_amount
from apps.hlp_core.services import audit_event, require_eligible_member, notify_member
from apps.hlp_core.utils import generate_reference
from .models import Ledger, Stage, StageProgress
from .locking import lock_workflow


@transaction.atomic
def create_ledger(member, actor=None, *, activate=True):
    lock_workflow()
    member = require_eligible_member(member)
    contribution_amount()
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
    lock_workflow()
    ledger = Ledger.objects.select_for_update().get(pk=ledger.pk)
    require_eligible_member(ledger.member)
    contribution_amount()
    if ledger.status == Ledger.Status.ACTIVE:
        return ledger
    if ledger.status != Ledger.Status.PENDING:
        raise ValueError("Only pending ledgers can be activated")
    if not ledger.current_stage or not ledger.current_stage.is_active or ledger.current_stage.required_contributions <= 0:
        raise NoActiveStage("Ledger must have an active contributory stage")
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
