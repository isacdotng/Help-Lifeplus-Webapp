from django.db import models
from django.db.models import Q
from django.conf import settings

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
    source_member = models.ForeignKey(settings.HELP_LIFEPLUS_MEMBER_MODEL, null=True, on_delete=models.PROTECT, related_name="help_lifeplus_contributions_made")
    beneficiary_ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="contributions_received")
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="contributions")
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.COMPLETED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hlp_contribution"
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="hlp_contribution_amount_positive"),
            models.UniqueConstraint(fields=("beneficiary_ledger", "stage", "source_member"), condition=Q(status="completed", source_member__isnull=False), name="hlp_distinct_source_per_stage"),
        ]
        indexes = [models.Index(fields=("beneficiary_ledger", "stage", "status"), name="hlp_contribution_count_idx")]

    def __str__(self):
        return self.reference


class EnrollmentCharge(models.Model):
    class Status(models.TextChoices):
        INITIATED = "initiated", "Initiated"
        FAILED = "failed", "Initialization failed"
        CONFIRMED = "confirmed", "Confirmed"
        DUPLICATE = "duplicate", "Duplicate—refund review"
        DISPUTED = "disputed", "Disputed"
        REVERSED = "reversed", "Reversed"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="help_lifeplus_charges")
    application_key = models.CharField(max_length=50)
    reference = models.CharField(max_length=100, unique=True)
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    admin_amount = models.DecimalField(max_digits=15, decimal_places=2)
    programme_amount = models.DecimalField(max_digits=15, decimal_places=2)
    provider_fee = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="NGN")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.INITIATED)
    ledger = models.OneToOneField(Ledger, null=True, blank=True, on_delete=models.PROTECT, related_name="enrollment_charge")
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hlp_enrollment_charge"
        indexes = [models.Index(fields=('status', 'last_checked_at', 'created_at'), name='hlp_charge_recovery_idx')]
        constraints = [
            models.UniqueConstraint(fields=("user",), condition=Q(status="confirmed"), name="hlp_one_confirmed_charge_per_user"),
            models.CheckConstraint(condition=Q(amount__gte=0, admin_amount__gte=0, programme_amount__gte=0, provider_fee__gte=0), name="hlp_charge_amounts_nonnegative"),
        ]


class ReservedCredit(models.Model):
    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserved for future stage"
        PENDING = "pending", "Released, awaiting recipient"
        ALLOCATED = "allocated", "Allocated"
        CANCELLED = "cancelled", "Cancelled after reversal"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="reserved_credits")
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="reserved_credits")
    ordinal = models.PositiveSmallIntegerField()
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RESERVED)
    contribution = models.OneToOneField(Contribution, null=True, blank=True, on_delete=models.PROTECT, related_name="reserved_credit")
    created_at = models.DateTimeField(auto_now_add=True)
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hlp_reserved_credit"
        constraints = [
            models.UniqueConstraint(fields=("ledger", "ordinal"), name="hlp_unique_credit_ordinal"),
            models.UniqueConstraint(fields=("ledger", "stage"), name="hlp_unique_credit_stage"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="hlp_credit_amount_positive"),
        ]
