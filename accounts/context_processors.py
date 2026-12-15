from accounts.models import SiteBranding, UserProfile
from members.models import Member
from django.conf import settings
from django.apps import apps
from django.templatetags.static import static


def get_branding_values():
    """Return the canonical template branding values for pages and emails."""
    branding_settings = SiteBranding.objects.first()
    primary_logo_url = (
        branding_settings.primary_logo.url
        if branding_settings and branding_settings.primary_logo
        else static('assets/img/help-lifeplus-logo.jpg')
    )
    inverse_logo_url = (
        branding_settings.inverse_logo.url
        if branding_settings and branding_settings.inverse_logo
        else primary_logo_url
    )
    favicon_url = (
        branding_settings.favicon.url
        if branding_settings and branding_settings.favicon
        else static('assets/img/favicon/favicon-32x32.png')
    )
    apple_touch_icon_url = (
        branding_settings.favicon.url
        if branding_settings and branding_settings.favicon
        else static('assets/img/favicon/apple-touch-icon.png')
    )

    return {
        'site_name': settings.SITE_NAME,
        'site_branding': branding_settings,
        'brand_logo_url': primary_logo_url,
        'brand_logo_inverse_url': inverse_logo_url,
        'brand_favicon_url': favicon_url,
        'brand_apple_touch_icon_url': apple_touch_icon_url,
        'contact_phone': branding_settings.contact_phone if branding_settings else '',
        'contact_address': branding_settings.contact_address if branding_settings else '',
        'facebook_url': branding_settings.facebook_url if branding_settings else '',
        'instagram_url': branding_settings.instagram_url if branding_settings else '',
        'twitter_url': branding_settings.twitter_url if branding_settings else '',
        'linkedin_url': branding_settings.linkedin_url if branding_settings else '',
        'youtube_url': branding_settings.youtube_url if branding_settings else '',
        'whatsapp_url': branding_settings.whatsapp_url if branding_settings else '',
        'brand_primary_color': settings.BRAND_PRIMARY_COLOR,
        'brand_primary_dark_color': settings.BRAND_PRIMARY_DARK_COLOR,
        'brand_accent_color': settings.BRAND_ACCENT_COLOR,
        'MONO_RECONCILIATION_ENABLED': settings.MONO_RECONCILIATION_ENABLED,
        'HELP_LIFEPLUS_ENABLED': settings.HELP_LIFEPLUS_ENABLED and apps.is_installed('apps.hlp_ledgers'),
        'LEGACY_FINANCE_NAV_ENABLED': settings.LEGACY_FINANCE_NAV_ENABLED,
    }


def branding(request):
    """Expose admin-managed logos and environment-managed brand values globally."""
    return get_branding_values()


def get_member(request):
    try:
        member = Member.objects.get(user=request.user)
    except:
        member = None
    return dict(member=member)

def get_customer(request):
    try:
        customer = UserProfile.objects.get(user=request.user)
    except:
        customer = None
    return dict(customer=customer)

def get_user_profile(request):
    try:
        user_profile = UserProfile.objects.get(user=request.user)
    except:
        user_profile = None
    return dict(user_profile=user_profile)


# def get_google_api(request):
#     return {'GOOGLE_API_KEY': settings.GOOGLE_API_KEY}


# def get_paypal_client_id(request):
#     return {'PAYPAL_CLIENT_ID': settings.PAYPAL_CLIENT_ID}
