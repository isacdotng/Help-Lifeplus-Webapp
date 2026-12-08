from django.db import models
from django.db.models import Exists, OuterRef

from apps.hlp_ledgers.models import StageProgress


def eligible_fifo_queue(*, exclude_ledger=None, exclude_source_member=None):
    queryset = StageProgress.objects.filter(
            status=StageProgress.Status.ACTIVE,
            ledger__status="active",
            stage__is_active=True,
            current_count__lt=models.F("required_count"),
        )
    if exclude_ledger is not None:
        queryset = queryset.exclude(ledger=exclude_ledger)
    if exclude_source_member is not None:
        from .models import Contribution

        prior_source = Contribution.objects.filter(
            beneficiary_ledger_id=OuterRef("ledger_id"),
            stage_id=OuterRef("stage_id"),
            source_member=exclude_source_member,
            status=Contribution.Status.COMPLETED,
        )
        queryset = queryset.exclude(ledger__member=exclude_source_member).alias(prior_source=Exists(prior_source)).filter(prior_source=False)
    return queryset.select_related("ledger", "stage", "ledger__member").order_by("entered_at", "id")


def find_next_fifo_target(*, lock=False, exclude_ledger=None):
    queryset = eligible_fifo_queue(exclude_ledger=exclude_ledger)
    if lock:
        # Strict FIFO intentionally waits for the queue head. Lock only the
        # progress row, not joined stage/member reference rows.
        queryset = queryset.select_for_update(of=("self",))
    return queryset.first()
