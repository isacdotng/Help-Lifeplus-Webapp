import json

from accounts.models import User
from audit.services import log_action


def is_eligible_member(member):
    """Use the host membership state without duplicating approval rules."""
    return bool(member.is_active and not member.blacklisted)


def record_audit_event(*, actor, action, instance, metadata):
    """Translate the plugin audit contract to the host AuditLog service."""
    description = json.dumps(metadata or {}, sort_keys=True, default=str)
    return log_action(actor, action, instance, description=description)


def can_manage_help_lifeplus(*, user, action=None, obj=None):
    """Map HELP-LIFEPLUS management actions to the host admin role."""
    return bool(
        user
        and user.is_authenticated
        and (user.is_staff or user.is_superuser or getattr(user, "role", None) == User.ADMIN)
    )
