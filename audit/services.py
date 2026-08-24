from django.contrib.contenttypes.models import ContentType

from .models import AuditLog


def log_action(actor, action, target, description=''):
    """Create an AuditLog entry recording a financial approval action.

    `target` must be a saved model instance -- its ContentType and pk are
    stored, plus a frozen str(target) snapshot so the entry stays readable
    if the target row is later deleted.
    """
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        content_type=ContentType.objects.get_for_model(target),
        object_id=target.pk,
        target_repr=str(target)[:255],
        description=description,
    )


def log_status_transition(actor, previous_status, obj, *, approved_action, rejected_action, description=''):
    """Log obj's status transition, if it just became approved/rejected.

    No-ops if obj.status equals previous_status (nothing changed), or
    changed to any value other than 'approved'/'rejected'. Callers fetch
    previous_status from the DB before saving obj -- see the AdminTransaction/
    AdminLoanTransaction/AdminLoanApplication update views for the pattern.
    """
    if obj.status == previous_status:
        return None
    if obj.status == 'approved':
        return log_action(actor, approved_action, obj, description)
    if obj.status == 'rejected':
        return log_action(actor, rejected_action, obj, description)
    return None
