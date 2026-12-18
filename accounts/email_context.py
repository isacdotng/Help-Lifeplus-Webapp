from urllib.parse import urljoin

from django.conf import settings

from .context_processors import get_branding_values


def get_email_branding(domain=None):
    site_url = f'https://{domain or settings.SITE_DOMAIN}/'
    branding = get_branding_values()
    branding['brand_logo_url'] = urljoin(site_url, branding['brand_logo_url'])
    branding['site_url'] = site_url
    branding['site_origin'] = site_url.rstrip('/')
    return branding
