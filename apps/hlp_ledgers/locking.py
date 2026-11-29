from django.db import connection

from .models import WorkflowLock


def lock_workflow():
    """Acquire before member, ledger, progress or payout locks in FIFO work.

    A single queue mutex intentionally serializes writes across stages. It
    avoids reciprocal-transfer deadlocks and gives retries a stable queue.
    PostgreSQL is required for concurrent writers; SQLite is for unit tests.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("The workflow lock requires an atomic transaction")
    WorkflowLock.objects.get_or_create(pk=1)
    return WorkflowLock.objects.select_for_update().get(pk=1)
