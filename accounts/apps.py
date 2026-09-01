from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'

    def ready(self):
        import accounts.signals
        from django_daisy.admin import DaisyAdminSite
        from accounts.context_processors import get_branding_values

        # Keep django-daisy's private administration shell on the same
        # admin-managed logo source as the application's own pages.
        def get_dynamic_logo(admin_site, request):
            return get_branding_values()['brand_logo_url']

        DaisyAdminSite.get_logo = get_dynamic_logo
