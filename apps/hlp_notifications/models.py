import uuid

from django.conf import SettingsReference, settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone


class NotificationDelivery(models.Model):
    """Durable notification outbox; handlers deduplicate using delivery_key."""

    delivery_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(
        SettingsReference(settings.HELP_LIFEPLUS_MEMBER_MODEL, 'HELP_LIFEPLUS_MEMBER_MODEL'),
        on_delete=models.PROTECT,
    )
    event = models.CharField(max_length=100)
    context = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=100, blank=True)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hlp_notification_delivery'
        indexes = [models.Index(fields=('sent_at', 'next_attempt_at'), name='hlp_notification_due_idx')]
