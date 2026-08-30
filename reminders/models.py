from django.db import models


class ReminderDelivery(models.Model):
    """One row per reminder actually sent for a specific object and due date.

    Replaces the herald-log heuristic in ``send_due_reminders``: dedup is now
    per (notification class, object, target date), so a member with two loans
    due -- or an Ordinary and a Special plan maturing -- on the same day gets a
    reminder for each. The unique constraint also makes the command safe to run
    concurrently: a second overlapping run loses the race with IntegrityError
    and skips instead of sending a duplicate.
    """

    notification_class = models.CharField(max_length=255)
    object_id = models.PositiveIntegerField()
    target_date = models.DateField()
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("notification_class", "object_id", "target_date"),
                name="reminders_delivery_unique_per_object_date",
            )
        ]
        indexes = [models.Index(fields=("notification_class", "target_date"))]

    def __str__(self):
        return f"{self.notification_class} #{self.object_id} @ {self.target_date}"
