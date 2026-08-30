from django.conf import settings


DEFAULTS = {
    "MEMBER_MODEL": "members.Member",
    "MEMBER_ELIGIBILITY_HANDLER": None,
    "MEMBER_USER_FIELD": "user",
    "PAYMENT_HANDLER": None,
    "AUDIT_HANDLER": None,
    "NOTIFICATION_HANDLER": None,
    "MANAGEMENT_PERMISSION_HANDLER": None,
    "CONTRIBUTION_AMOUNT": "0.00",
}


def get_setting(name):
    return getattr(settings, "HELP_LIFEPLUS", {}).get(name, DEFAULTS[name])
