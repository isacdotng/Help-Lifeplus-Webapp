from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models


class AuditLog(models.Model):
    """Centralized 'who did what, when' ledger for financial approval
    actions across savings/loans/members. See
    docs/superpowers/specs/2026-08-24-audit-trail-design.md."""

    ACTION_CHOICES = [
        ('savings_transaction_approved', 'Savings Transaction Approved'),
        ('savings_transaction_rejected', 'Savings Transaction Rejected'),
        ('loan_transaction_approved', 'Loan Transaction Approved'),
        ('loan_transaction_rejected', 'Loan Transaction Rejected'),
        ('loan_application_approved', 'Loan Application Approved'),
        ('loan_application_rejected', 'Loan Application Rejected'),
        ('loan_disbursed', 'Loan Disbursed'),
        ('guarantor_verified', 'Guarantor Verified'),
        ('membership_application_approved', 'Membership Application Approved'),
        ('membership_application_rejected', 'Membership Application Rejected'),
        ('bank_account_linked', 'Bank Account Linked'),
        ('bank_account_removed', 'Bank Account Removed'),
        ('bank_statement_refreshed', 'Bank Statement Refreshed'),
        ('transaction_bank_checked', 'Transaction Checked Against Bank'),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=50, choices=ACTION_CHOICES)
    content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    target = GenericForeignKey('content_type', 'object_id')
    target_repr = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        actor_name = self.actor.get_full_name() if self.actor else 'Unknown'
        return f"{self.get_action_display()} by {actor_name} on {self.target_repr}"
