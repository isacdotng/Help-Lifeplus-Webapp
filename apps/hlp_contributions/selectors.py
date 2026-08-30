from apps.hlp_ledgers.models import StageProgress


def eligible_fifo_queue():
    return (
        StageProgress.objects.filter(
            status=StageProgress.Status.ACTIVE,
            ledger__status="active",
            stage__is_active=True,
            current_count__lt=models.F("required_count"),
        )
        .select_related("ledger", "stage", "ledger__member")
        .order_by("entered_at", "id")
    )


from django.db import models


def find_next_fifo_target(*, lock=False):
    queryset = eligible_fifo_queue()
    if lock:
        queryset = queryset.select_for_update()
    return queryset.first()
