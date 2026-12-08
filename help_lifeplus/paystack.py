"""Shared Paystack API client.

The transaction initialize/verify calls used to be copy-pasted separately
in members, savings, and loans views, each with its own (drifting)
header-building and error handling. This is the single place that talks
to Paystack; app-specific views stay responsible for what happens to
their own models before/after the call.
"""
import requests
from decimal import Decimal
from django.conf import settings

PAYSTACK_BASE_URL = 'https://api.paystack.co'


class PaystackError(Exception):
    """Raised when Paystack rejects a request or the call itself fails."""


def _headers():
    if getattr(settings, 'HELP_LIFEPLUS_TEST_PAYMENTS_ONLY', False):
        if not (settings.PAYSTACK_PUBLIC_KEY.startswith('pk_test_') and settings.PAYSTACK_SECRET_KEY.startswith('sk_test_')):
            raise PaystackError('Test deployment requires Paystack test keys')
    return {
        'Authorization': f'Bearer {settings.PAYSTACK_SECRET_KEY}',
        'Content-Type': 'application/json',
    }


def initialize_transaction(*, email, amount_naira, callback_url, reference, metadata=None):
    """Initialize a Paystack transaction. Returns the authorization_url."""
    amount_kobo = Decimal(str(amount_naira)) * 100
    if not amount_kobo.is_finite() or amount_kobo <= 0 or amount_kobo != amount_kobo.to_integral_value():
        raise PaystackError('Amount must be a positive whole number of kobo')
    payload = {
        'email': email,
        'amount': int(amount_kobo),
        'currency': 'NGN',
        'callback_url': callback_url,
        'reference': reference,
    }
    if metadata is not None:
        payload['metadata'] = metadata

    response = requests.post(
        f'{PAYSTACK_BASE_URL}/transaction/initialize',
        headers=_headers(), json=payload, timeout=30,
    )
    data = response.json()
    if not response.ok or not data.get('status'):
        raise PaystackError(data.get('message', 'Could not initialize payment'))
    return data['data']['authorization_url']


def verify_transaction(reference):
    """Verify a Paystack transaction. Returns Paystack's 'data' dict
    (status, amount, metadata, ...) -- callers still need to check
    data['status'] == 'success' to know whether the payment succeeded."""
    response = requests.get(
        f'{PAYSTACK_BASE_URL}/transaction/verify/{reference}',
        headers=_headers(), timeout=30,
    )
    data = response.json()
    if not response.ok or not data.get('status'):
        raise PaystackError(data.get('message', 'Could not verify transaction'))
    return data['data']
