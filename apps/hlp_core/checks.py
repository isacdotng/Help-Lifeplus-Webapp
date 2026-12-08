from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Warning, register
from django.core.exceptions import FieldDoesNotExist
from django.utils.module_loading import import_string

from .conf import DEFAULTS, currency, get_setting, money
from .exceptions import ConfigurationError


@register()
def check_configuration(app_configs, **kwargs):
    issues = []
    for name in DEFAULTS:
        if not name.endswith('_HANDLER') or not get_setting(name):
            continue
        try:
            if not callable(import_string(get_setting(name))):
                raise TypeError('not callable')
        except (ImportError, AttributeError, TypeError, ValueError):
            issues.append(Error(f'HELP_LIFEPLUS {name} must reference an importable callable.', id='hlp.E001'))
    try:
        model = apps.get_model(get_setting('MEMBER_MODEL'))
        field = model._meta.get_field(get_setting('MEMBER_USER_FIELD'))
        if not field.is_relation or field.related_model._meta.label_lower != settings.AUTH_USER_MODEL.lower():
            raise ValueError('not a user relation')
    except (LookupError, AttributeError, ValueError, TypeError, FieldDoesNotExist):
        issues.append(Error('HELP_LIFEPLUS member/user mapping is invalid.', id='hlp.E002'))
    try:
        currency()
    except ConfigurationError as exc:
        issues.append(Error(str(exc), id='hlp.E003'))
    try:
        money(get_setting('CONTRIBUTION_AMOUNT'))
    except ValueError:
        issues.append(Warning('HELP_LIFEPLUS contribution amount is not configured; ledger creation and new contributions are blocked.', id='hlp.W001'))
    if getattr(settings, 'HELP_LIFEPLUS_TEST_PAYMENTS_ONLY', False):
        if not (settings.PAYSTACK_PUBLIC_KEY.startswith('pk_test_') and settings.PAYSTACK_SECRET_KEY.startswith('sk_test_')):
            issues.append(Error('Test deployment requires Paystack test public and secret keys.', id='hlp.E004'))
    return issues
