from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models


class LinkedBankAccount(models.Model):
    PURPOSE_CHOICES = [
        ("savings_deposit", "Savings deposits (money in)"),
        ("savings_withdrawal", "Savings withdrawals (money out)"),
        ("loan_disbursement", "Loan disbursements (money out)"),
        ("loan_repayment", "Loan repayments (money in)"),
    ]
    TOKEN_STATUS = [("ok", "OK"), ("reauth_required", "Re-authorisation required")]

    label = models.CharField(max_length=100)
    payment_account = models.OneToOneField(
        "savings.PaymentAccount", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="linked_bank_account",
    )
    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES)
    mono_account_id = models.CharField(max_length=255)
    institution_name = models.CharField(max_length=255, blank=True)
    account_name = models.CharField(max_length=255, blank=True)
    account_number_masked = models.CharField(max_length=32, blank=True)
    is_active = models.BooleanField(default=True)
    connected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )
    last_refreshed_at = models.DateTimeField(null=True, blank=True)
    token_status = models.CharField(max_length=20, choices=TOKEN_STATUS, default="ok")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("label",)

    def __str__(self):
        return f"{self.label} — {self.institution_name} {self.account_number_masked}"


class BankStatementSnapshot(models.Model):
    STATUS = [("ready", "Ready"), ("failed", "Failed")]

    linked_account = models.ForeignKey(
        LinkedBankAccount, on_delete=models.CASCADE, related_name="snapshots",
    )
    fetched_at = models.DateTimeField(auto_now_add=True)
    from_date = models.DateField(null=True, blank=True)
    to_date = models.DateField(null=True, blank=True)
    transactions = models.JSONField(default=list)   # list[StatementLine] (see mono/matching.py)
    raw = models.JSONField(default=dict)            # raw Mono response; purged after retention
    status = models.CharField(max_length=10, choices=STATUS, default="ready")
    error = models.TextField(blank=True)

    class Meta:
        ordering = ("-fetched_at",)

    def __str__(self):
        return f"{self.linked_account.label} @ {self.fetched_at:%Y-%m-%d %H:%M}"


class TransactionBankCheck(models.Model):
    RESULT = [("matched", "Matched"), ("no_match", "No match"), ("unavailable", "Unavailable")]

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    target = GenericForeignKey("content_type", "object_id")
    snapshot = models.ForeignKey(
        BankStatementSnapshot, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="checks",
    )
    result = models.CharField(max_length=12, choices=RESULT)
    matched_lines = models.JSONField(default=list)
    run_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+",
    )
    run_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-run_at",)
        indexes = [models.Index(fields=("content_type", "object_id", "-run_at"))]
