from herald.apps import HeraldConfig as BaseHeraldConfig


class HeraldConfig(BaseHeraldConfig):
    """Keep django-herald's models aligned with its shipped migrations."""

    default_auto_field = "django.db.models.AutoField"
