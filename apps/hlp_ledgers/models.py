from django.conf import SettingsReference, settings
from django.db import models
from django.db.models import F, Q


class WorkflowLock(models.Model):
    """One transaction lock for strict FIFO and ledger lifecycle mutations."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    class Meta:
        db_table = "hlp_workflow_lock"
        constraints = [models.CheckConstraint(condition=Q(id=1), name="hlp_single_workflow_lock")]


class Stage(models.Model):
    number = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=100)
    required_contributions = models.PositiveIntegerField()
    gross_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    programme_deduction = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    net_payout = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "hlp_stage"
        ordering = ("number",)
        constraints = [
            models.CheckConstraint(condition=Q(required_contributions__gte=0), name="hlp_stage_required_nonnegative"),
            models.CheckConstraint(condition=Q(gross_amount__gte=0), name="hlp_stage_gross_nonnegative"),
            models.CheckConstraint(condition=Q(programme_deduction__gte=0), name="hlp_stage_deduction_nonnegative"),
            models.CheckConstraint(condition=Q(net_payout__gte=0), name="hlp_stage_net_nonnegative"),
            models.CheckConstraint(condition=Q(gross_amount__gte=F("programme_deduction")), name="hlp_stage_gross_covers_deduction"),
            models.CheckConstraint(condition=Q(net_payout=F("gross_amount") - F("programme_deduction")), name="hlp_stage_net_matches_amounts"),
        ]

    def __str__(self):
        return f"{self.number}. {self.name}"


class Ledger(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        SUSPENDED = "suspended", "Suspended"

    member = models.ForeignKey(
        SettingsReference(settings.HELP_LIFEPLUS_MEMBER_MODEL, "HELP_LIFEPLUS_MEMBER_MODEL"),
        on_delete=models.PROTECT,
        related_name="help_lifeplus_ledgers",
    )
    ledger_number = models.CharField(max_length=40, unique=True)
    current_stage = models.ForeignKey(Stage, null=True, blank=True, on_delete=models.PROTECT, related_name="current_ledgers")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hlp_ledger"
        ordering = ("-created_at",)

    def __str__(self):
        return self.ledger_number


class StageProgress(models.Model):
    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"

    ledger = models.ForeignKey(Ledger, on_delete=models.CASCADE, related_name="stage_progress")
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="progress_records")
    required_count = models.PositiveIntegerField()
    current_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING)
    entered_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "hlp_stage_progress"
        ordering = ("entered_at", "id")
        constraints = [
            models.UniqueConstraint(fields=("ledger", "stage"), name="hlp_unique_ledger_stage"),
            models.CheckConstraint(condition=Q(current_count__lte=F("required_count")), name="hlp_progress_not_overfilled"),
        ]
        indexes = [models.Index(fields=("status", "entered_at", "id"), name="hlp_fifo_queue_idx")]

    def __str__(self):
        return f"{self.ledger} {self.stage.name} {self.current_count}/{self.required_count}"
