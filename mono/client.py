import logging
import time

import requests
from django.conf import settings

logger = logging.getLogger("mono")

_TIMEOUT = 30
_RETRY_STATUSES = {429, 500, 502, 503, 504}


class MonoAPIError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message
        super().__init__(f"Mono API error {status} ({code}): {message}")


class MonoClient:
    def __init__(self, secret_key=None, base=None):
        self._key = secret_key or settings.MONO_SECRET_KEY
        self._base = (base or settings.MONO_API_BASE).rstrip("/")

    @property
    def _headers(self):
        return {"mono-sec-key": self._key, "Content-Type": "application/json"}

    def _request(self, method, url, **kw):
        attempts = 0
        while True:
            attempts += 1
            try:
                resp = requests.request(
                    method, url, headers=self._headers, timeout=_TIMEOUT, **kw
                )
            except requests.RequestException as exc:
                logger.warning("Mono transport error: %s", exc.__class__.__name__)
                raise MonoAPIError(
                    0, "transport", "network error contacting Mono"
                ) from None
            if resp.status_code in _RETRY_STATUSES and attempts == 1:
                time.sleep(1.0)
                continue
            try:
                body = resp.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            if 200 <= resp.status_code < 300:
                return body
            raise MonoAPIError(
                resp.status_code,
                str(body.get("code", "error")),
                str(body.get("message", "request failed"))[:200],
            )

    def exchange_code(self, code):
        body = self._request(
            "POST", f"{self._base}/account/auth", json={"code": code}
        )
        return body.get("id") or (body.get("data") or {}).get("id")

    def get_account(self, account_id):
        return self._request("GET", f"{self._base}/accounts/{account_id}")

    def get_statement(self, account_id, period):
        return self._request(
            "GET",
            f"{self._base}/accounts/{account_id}/statement",
            params={"period": period, "output": "json"},
        )
