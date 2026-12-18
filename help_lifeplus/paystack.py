"""Shared Paystack API client.

The transaction initialize/verify calls used to be copy-pasted separately
in members, savings, and loans views, each with its own (drifting)
header-building and error handling. This is the single place that talks
to Paystack; app-specific views stay responsible for what happens to
their own models before/after the call.
"""
import requests
import hashlib
import hmac
import logging
import re
import time
from decimal import Decimal
from django.conf import settings

PAYSTACK_BASE_URL = 'https://api.paystack.co'
logger = logging.getLogger(__name__)


class PaystackError(Exception):
    """Raised when Paystack rejects a request or the call itself fails."""


class PaystackRejection(PaystackError):
    """Raised when initialization is definitively rejected before checkout."""


class PaystackRateLimit(PaystackError):
    def __init__(self, retry_after):
        self.retry_after = retry_after
        super().__init__('Bank verification is rate-limited')


def _headers():
    if getattr(settings, 'HELP_LIFEPLUS_TEST_PAYMENTS_ONLY', False):
        if not (settings.PAYSTACK_PUBLIC_KEY.startswith('pk_test_') and settings.PAYSTACK_SECRET_KEY.startswith('sk_test_')):
            raise PaystackRejection('Test deployment requires Paystack test keys')
    return {
        'Authorization': f'Bearer {settings.PAYSTACK_SECRET_KEY}',
        'Content-Type': 'application/json',
    }


def initialize_transaction(*, email, amount_naira, callback_url, reference, metadata=None):
    """Initialize a Paystack transaction. Returns the authorization_url."""
    amount_kobo = Decimal(str(amount_naira)) * 100
    if not amount_kobo.is_finite() or amount_kobo <= 0 or amount_kobo != amount_kobo.to_integral_value():
        raise PaystackRejection('Amount must be a positive whole number of kobo')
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
        error_type = PaystackRejection if 400 <= response.status_code < 500 else PaystackError
        raise error_type(data.get('message', 'Could not initialize payment'))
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


def list_banks():
    banks = []
    cursor = None
    seen_cursors = set()
    for _ in range(20):
        params = {'country': 'nigeria', 'currency': 'NGN', 'type': 'nuban', 'use_cursor': 'true', 'perPage': 100}
        if cursor:
            params['next'] = cursor
        try:
            response = requests.get(f'{PAYSTACK_BASE_URL}/bank', headers=_headers(), params=params, timeout=10)
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise PaystackError('Could not load banks') from exc
        if not isinstance(payload, dict) or not response.ok or not payload.get('status') or not isinstance(payload.get('data'), list):
            raise PaystackError('Could not load banks')
        banks.extend(payload['data'])
        cursor = (payload.get('meta') or {}).get('next')
        if not cursor:
            return banks
        if cursor in seen_cursors:
            break
        seen_cursors.add(cursor)
    raise PaystackError('Could not load the complete bank list')


def resolve_bank_account(*, account_number, bank_code):
    try:
        response = requests.get(
            f'{PAYSTACK_BASE_URL}/bank/resolve', headers=_headers(),
            params={'account_number': account_number, 'bank_code': bank_code}, timeout=10,
        )
    except requests.RequestException as exc:
        reason = 'timeout' if isinstance(exc, requests.Timeout) else 'request_error'
        logger.warning(
            'Paystack bank resolve failed: reason=%s upstream_status=unavailable provider_code=unavailable',
            reason,
        )
        raise PaystackError('Could not verify bank account') from exc
    if response.status_code == 429:
        try:
            retry_after = int(response.headers.get('x-ratelimit-reset', '60'))
        except (TypeError, ValueError):
            retry_after = 60
        retry_after = max(1, min(retry_after, 3600))
        logger.warning(
            'Paystack bank resolve failed: reason=rate_limited upstream_status=429 retry_after=%s',
            retry_after,
        )
        raise PaystackRateLimit(retry_after)
    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning(
            'Paystack bank resolve failed: reason=invalid_json upstream_status=%s provider_code=unavailable',
            response.status_code,
        )
        raise PaystackError('Could not verify bank account') from exc
    if not isinstance(payload, dict) or not response.ok or not payload.get('status'):
        code = payload.get('code') if isinstance(payload, dict) else None
        provider_code = (
            code if isinstance(code, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}', code)
            and not re.search(r'\d{10}', code)
            and not code.startswith(('sk_', 'pk_', 'whsec_')) else 'unavailable'
        )
        logger.warning(
            'Paystack bank resolve failed: reason=provider_response upstream_status=%s provider_code=%s',
            response.status_code, provider_code,
        )
        error_type = PaystackRejection if response.status_code in (400, 404, 422) else PaystackError
        raise error_type('Could not verify bank account')
    data = payload.get('data') or {}
    if str(data.get('account_number', '')) != account_number or not isinstance(data.get('account_name'), str) or not data['account_name'].strip():
        logger.warning(
            'Paystack bank resolve failed: reason=invalid_account_data upstream_status=%s provider_code=unavailable',
            response.status_code,
        )
        raise PaystackError('Could not verify bank account')
    return data['account_name'].strip()


def verify_webhook_signature(body, headers):
    secret = getattr(settings, 'PAYSTACK_WEBHOOK_SECRET', '')
    if secret:
        header = headers.get('Paystack-Signature', '')
        parts = [part.strip() for part in header.split(',')]
        timestamps = [part[2:] for part in parts if part.startswith('t=')]
        signatures = [part[3:].split(':', 1) for part in parts if part.startswith('v1=')]
        if len(timestamps) != 1 or not timestamps[0].isdigit():
            return False
        timestamp = int(timestamps[0])
        if abs(time.time() - timestamp) > 300:
            return False
        expected = hmac.new(secret.encode(), timestamps[0].encode() + b'.' + body, hashlib.sha512).hexdigest()
        return any(
            len(signature) == 2 and signature[0].startswith('whk_')
            and re.fullmatch(r'[0-9a-f]{128}', signature[1])
            and hmac.compare_digest(expected, signature[1])
            for signature in signatures
        )
    signature = headers.get('X-Paystack-Signature', '')
    if not settings.PAYSTACK_SECRET_KEY:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), body, hashlib.sha512).hexdigest()
    return bool(re.fullmatch(r'[0-9a-f]{128}', signature) and hmac.compare_digest(expected, signature))
