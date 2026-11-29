from django.db import models
from django.db.models import Q

from apps.hlp_ledgers.models import Ledger, Stage


class Contribution(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        COMPLETED = "completed", "Completed"
        REVERSED = "reversed", "Reversed"

    reference = models.CharField(max_length=50, unique=True)
    idempotency_key = models.CharField(max_length=100, unique=True, null=True, blank=True)
    # Nullable only to preserve legacy rows; new service calls require evidence.
    payment_reference = models.CharField(max_length=100, unique=True, null=True, blank=True)
    source_ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="contributions_made")
    beneficiary_ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="contributions_received")
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="contributions")
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.COMPLETED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hlp_contribution"
        ordering = ("-created_at",)
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="hlp_contribution_amount_positive")]
        indexes = [models.Index(fields=("beneficiary_ledger", "stage", "status"), name="hlp_contribution_count_idx")]

    def __str__(self):
        return self.reference
