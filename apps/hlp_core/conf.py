from django.conf import settings
from decimal import Decimal, InvalidOperation

from .exceptions import ConfigurationError


DEFAULTS = {
    "MEMBER_MODEL": "members.Member",
    "MEMBER_ELIGIBILITY_HANDLER": None,
    "MEMBER_USER_FIELD": "user",
    "PAYMENT_HANDLER": None,
    "AUDIT_HANDLER": None,
    "NOTIFICATION_HANDLER": None,
    "MANAGEMENT_PERMISSION_HANDLER": None,
    "CONTRIBUTION_AMOUNT": "0.00",
    "CURRENCY": "NGN",
    "CONTRIBUTION_VERIFICATION_HANDLER": None,
}


def get_setting(name):
    return getattr(settings, "HELP_LIFEPLUS", {}).get(name, DEFAULTS[name])


def money(value):
    if isinstance(value, (float, bool)):
        raise ValueError("Money must be a decimal string or Decimal")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount <= 0 or amount >= Decimal('10000000000000'):
            raise ValueError("Amount must be positive, finite, and within the supported range")
        if amount != amount.quantize(Decimal('0.01')):
            raise ValueError("Amount must have at most two decimal places")
        return amount
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Invalid monetary amount") from exc


def currency():
    value = get_setting("CURRENCY")
    if not isinstance(value, str) or value.strip().upper() != "NGN":
        raise ConfigurationError("HELP-LIFEPLUS currency must be NGN (Nigerian naira)")
    return "NGN"


def contribution_amount():
    currency()
    try:
        return money(get_setting("CONTRIBUTION_AMOUNT"))
    except ValueError as exc:
        raise ConfigurationError("Configure a positive HELP_LIFEPLUS CONTRIBUTION_AMOUNT before operating") from exc


def payment_reference(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100:
        raise ValueError("A payment reference of 1–100 characters is required")
    return value.strip()
