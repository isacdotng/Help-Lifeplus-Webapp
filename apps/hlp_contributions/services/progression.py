from django.db import transaction
from django.utils import timezone

from apps.hlp_core.services import audit_event, notify_member
from apps.hlp_ledgers.models import Ledger, Stage, StageProgress
from apps.hlp_ledgers.locking import lock_workflow


@transaction.atomic
def increment_progress(stage_progress, *, contribution, actor=None):
    lock_workflow()
    stage_progress = StageProgress.objects.select_for_update().get(pk=stage_progress.pk)
    if contribution.beneficiary_ledger_id != stage_progress.ledger_id or contribution.stage_id != stage_progress.stage_id:
        raise ValueError("Contribution does not match stage progress")
    from apps.hlp_contributions.models import Contribution
    stage_progress.current_count = Contribution.objects.filter(
        beneficiary_ledger=stage_progress.ledger,
        stage=stage_progress.stage,
        status=Contribution.Status.COMPLETED,
    ).count()
    if stage_progress.current_count > stage_progress.required_count:
        raise ValueError("Stage cannot receive more than its required contributions")
    stage_progress.save(update_fields=("current_count",))
    check_stage_completion(stage_progress, actor=actor)
    return stage_progress


def check_stage_completion(stage_progress, actor=None):
    if stage_progress.current_count >= stage_progress.required_count:
        return complete_stage(stage_progress, actor=actor)
    return False


@transaction.atomic
def complete_stage(stage_progress, actor=None):
    lock_workflow()
    progress = StageProgress.objects.select_for_update(of=("self",)).select_related("ledger", "stage").get(pk=stage_progress.pk)
    if progress.status == StageProgress.Status.COMPLETED:
        return False
    if progress.current_count < progress.required_count:
        return False
    progress.status = StageProgress.Status.COMPLETED
    progress.completed_at = timezone.now()
    progress.save(update_fields=("status", "completed_at"))
    from apps.hlp_payouts.services import create_stage_payout
    create_stage_payout(progress.ledger, progress.stage, actor=None)
    audit_event(None, "stage_completed", progress)
    notify_member(progress.ledger.member, "stage_progress_completed", {"stage": progress.stage.name})
    advance_ledger(progress.ledger, actor=None)
    return True


@transaction.atomic
def advance_ledger(ledger, actor=None):
    lock_workflow()
    ledger = (
        Ledger.objects.select_for_update(of=("self",))
        .select_related("current_stage", "member")
        .get(pk=ledger.pk)
    )
    current_progress = StageProgress.objects.filter(ledger=ledger, stage=ledger.current_stage).first()
    if not current_progress or current_progress.status != StageProgress.Status.COMPLETED:
        raise ValueError("Ledger cannot advance before its current stage is completed")
    next_stage = Stage.objects.filter(is_active=True, required_contributions__gt=0, number__gt=ledger.current_stage.number).order_by("number").first()
    now = timezone.now()
    if next_stage is None:
        ledger.status = Ledger.Status.COMPLETED
        ledger.completed_at = now
        ledger.save(update_fields=("status", "completed_at"))
        audit_event(actor, "ledger_completed", ledger)
        return None
    ledger.current_stage = next_stage
    ledger.save(update_fields=("current_stage",))
    progress, _ = StageProgress.objects.get_or_create(
        ledger=ledger,
        stage=next_stage,
        defaults={"required_count": next_stage.required_contributions, "current_count": 0, "status": StageProgress.Status.ACTIVE, "entered_at": now},
    )
    if hasattr(ledger, "enrollment_charge"):
        from .funding import release_credit_for_stage
        release_credit_for_stage(ledger, next_stage)
    audit_event(actor, "ledger_advanced", ledger, {"stage": next_stage.name})
    notify_member(ledger.member, "stage_advanced", {"stage": next_stage.name})
    return progress
