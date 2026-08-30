from urllib.parse import uses_relative
from accounts.models import UserProfile, User
from members.models import Member
from django.conf import settings


def branding(request):
    """Cooperative-organisation branding: site name and brand palette,
    sourced from settings (env-configurable) so a deployment can relabel
    and recolor the whole app without touching templates."""
    return {
        'site_name': settings.SITE_NAME,
        'brand_primary_color': settings.BRAND_PRIMARY_COLOR,
        'brand_primary_dark_color': settings.BRAND_PRIMARY_DARK_COLOR,
        'brand_accent_color': settings.BRAND_ACCENT_COLOR,
        'MONO_RECONCILIATION_ENABLED': settings.MONO_RECONCILIATION_ENABLED,
    }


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