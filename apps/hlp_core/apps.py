from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class HLPCoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.hlp_core"
    verbose_name = "HELP-LIFEPLUS Core"

    def ready(self):
        from . import checks  # noqa: F401
        configured_model = settings.HELP_LIFEPLUS.get("MEMBER_MODEL", "members.Member")
        if settings.HELP_LIFEPLUS_MEMBER_MODEL != configured_model:
            raise ImproperlyConfigured(
                "HELP_LIFEPLUS_MEMBER_MODEL must match HELP_LIFEPLUS['MEMBER_MODEL']"
            )
