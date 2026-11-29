import logging

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils.module_loading import import_string

from .conf import get_setting
from .exceptions import MemberIneligible

logger = logging.getLogger("help_lifeplus")


def get_member_model():
    path = get_setting("MEMBER_MODEL")
    try:
        app_label, model_name = path.split(".", 1)
        return apps.get_model(app_label, model_name, require_ready=False)
    except (ValueError, LookupError) as exc:
        raise ImproperlyConfigured(f"Invalid HELP_LIFEPLUS MEMBER_MODEL: {path}") from exc


def _handler(name):
    path = get_setting(name)
    return import_string(path) if path else None


def is_member_eligible(member):
    handler = _handler("MEMBER_ELIGIBILITY_HANDLER")
    if handler:
        return bool(handler(member))
    return bool(getattr(member, "is_active", True) and not getattr(member, "blacklisted", False))


def require_eligible_member(member):
    # Re-read and lock: callers may hold an object from before a blacklist or
    # suspension. Keep its state stable until the surrounding transaction ends.
    member = get_member_model().objects.select_for_update().get(pk=member.pk)
    if not is_member_eligible(member):
        raise MemberIneligible("Member is not eligible for HELP-LIFEPLUS")
    return member


def verify_contribution(*, source_ledger, amount, payment_reference, actor):
    handler = _handler("CONTRIBUTION_VERIFICATION_HANDLER")
    if handler:
        if handler(source_ledger=source_ledger, amount=amount,
                   payment_reference=payment_reference, actor=actor) is not True:
            raise ValueError("Contribution payment has not been confirmed")
    elif not has_management_permission(actor, action="record_contribution", obj=source_ledger):
        raise PermissionError("Manual contribution confirmation requires management permission")


def member_for_user(user):
    field = get_setting("MEMBER_USER_FIELD")
    return get_member_model().objects.filter(**{field: user}).first()


def user_for_member(member):
    return getattr(member, get_setting("MEMBER_USER_FIELD"), None)


def audit_event(actor, action, instance, metadata=None):
    handler = _handler("AUDIT_HANDLER")
    if handler:
        return handler(actor=actor, action=action, instance=instance, metadata=metadata or {})
    logger.info("HLP audit action=%s actor=%s target=%s metadata=%s", action, actor, instance, metadata or {})


def notify_member(member, event, context=None):
    from apps.hlp_notifications.models import NotificationDelivery
    from apps.hlp_notifications.delivery import try_delivery

    delivery = NotificationDelivery.objects.create(member=member, event=event, context=context or {})
    if get_setting("NOTIFICATION_HANDLER"):
        transaction.on_commit(lambda: try_delivery(delivery.pk))
    return delivery


def record_external_payment(**payload):
    handler = _handler("PAYMENT_HANDLER")
    if handler:
        return handler(**payload)
    logger.info("HLP external payment not configured payload=%s", payload)
    return None


def has_management_permission(user, action=None, obj=None):
    handler = _handler("MANAGEMENT_PERMISSION_HANDLER")
    if handler:
        return bool(handler(user=user, action=action, obj=obj))
    return bool(user and user.is_authenticated and (user.is_staff or getattr(user, "is_admin", False)))
