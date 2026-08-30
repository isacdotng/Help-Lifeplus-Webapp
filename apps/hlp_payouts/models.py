from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.hlp_ledgers.models import Ledger, Stage


class Payout(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        PAID = "paid", "Paid"
        REJECTED = "rejected", "Rejected"

    reference = models.CharField(max_length=50, unique=True)
    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="payouts")
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="payouts")
    gross_amount = models.DecimalField(max_digits=15, decimal_places=2)
    programme_deduction = models.DecimalField(max_digits=15, decimal_places=2)
    net_amount = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="hlp_payouts_approved")
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hlp_payout"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(fields=("ledger", "stage"), name="hlp_unique_stage_payout"),
            models.CheckConstraint(condition=Q(gross_amount__gte=0), name="hlp_payout_gross_nonnegative"),
            models.CheckConstraint(condition=Q(programme_deduction__gte=0), name="hlp_payout_deduction_nonnegative"),
            models.CheckConstraint(condition=Q(net_amount__gte=0), name="hlp_payout_net_nonnegative"),
            models.CheckConstraint(
                condition=Q(gross_amount__gte=F("programme_deduction")),
                name="hlp_payout_gross_covers_deduction",
            ),
            models.CheckConstraint(
                condition=Q(net_amount=F("gross_amount") - F("programme_deduction")),
                name="hlp_payout_net_matches_amounts",
            ),
        ]

    def __str__(self):
        return self.reference
