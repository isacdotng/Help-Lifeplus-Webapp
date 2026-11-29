from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Warning, register
from django.core.exceptions import FieldDoesNotExist
from django.utils.module_loading import import_string

from .conf import DEFAULTS, contribution_amount, get_setting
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
        contribution_amount()
    except ConfigurationError:
        issues.append(Warning('HELP_LIFEPLUS contribution amount is not configured; ledger creation and new contributions are blocked.', id='hlp.W001'))
    return issues
