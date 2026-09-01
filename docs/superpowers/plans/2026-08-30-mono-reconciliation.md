# Mono reconciliation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an admin link the co-op's bank accounts and check, from a pending transaction's detail page, whether the member's claimed deposit/repayment actually landed — as an advisory aid to approving it.

**Architecture:** A thin `MonoClient` fetches statements; a normalisation step turns Mono's response into our own `StatementLine` shape; a pure `find_matches()` searches a cached `BankStatementSnapshot` for lines matching a transaction; a `TransactionBankCheck` records each run. Everything downstream of normalisation depends only on our shape, so an API change touches one function.

**Tech stack:** Django 5.1, `requests`, existing `audit` app, `CSVExportMixin`, Bootstrap-5 templates.

**Spec:** `docs/superpowers/specs/2026-08-30-mono-reconciliation-v1-design.md`

## Global Constraints

- Django `5.1`, Python `3.12`. Custom user model `accounts.User`; admin = `user.role == 2` (`User.ADMIN`).
- Migrations are **git-ignored**; generate per app before migrating. `build.sh` already lists `mono` and `audit`.
- One `tests.py` per app (repo convention). Run tests with:
  `DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=help_lifeplus.test_settings .venv/bin/python manage.py test`
- Local runserver/shell needs `DATABASE_URL='' DJANGO_DEBUG=True` (no `DATABASE_URL` → SQLite; `DEBUG=False` without it now raises).
- Templates live in the global `templates/` dir. Money is Naira (`₦`), `DecimalField(max_digits=12, decimal_places=2)`.
- `audit.services.log_action(actor, action, target, description='')`. `AuditLog.action` is `max_length=50` with `choices`.
- Feature ships behind `MONO_RECONCILIATION_ENABLED` (default `False`); the check panel and endpoints are inert when off.
- Do **not** change the existing Approve/Reject flows for `SavingsTransaction` / `LoanTransaction` — the bank check is advisory and separate.

## Assumed Mono API contract — VERIFY BEFORE TASK 4

Derived from the existing `mono/utils.py` and Mono v1 docs. **Open question 1 in the spec.** If the co-op's bank is not on Mono, stop and remove the app instead.

- Auth: `POST https://api.withmono.com/account/auth`, header `mono-sec-key: <secret>`, body `{"code": "<code>"}` → `{"id": "<account_id>", ...}`.
- Account: `GET https://api.withmono.com/accounts/<account_id>` → `{"account": {"institution": {"name": ...}, "name": ..., "accountNumber": ...}}`.
- Statement: `GET https://api.withmono.com/accounts/<account_id>/statement?period=<period>&output=json` → `{"data": [ {"date": "2026-08-01T...", "type": "credit"|"debit", "amount": 15000, "balance": 40000, "narration": "..."} , ... ]}`.

Tasks 4 and 8 are the only ones that touch this. If the real shapes differ, only `MonoClient` and `normalise_statement()` change.

---

### Task 1: Data model — new models, drop the member-scoped ones

**Files:**
- Modify: `mono/models.py` (full rewrite)
- Modify: `mono/admin.py`
- Test: `mono/tests.py`

**Interfaces:**
- Produces:
  - `LinkedBankAccount(label, payment_account, purpose, mono_account_id, institution_name, account_name, account_number_masked, is_active, connected_by, last_refreshed_at, token_status)`; `purpose` in `{"savings_deposit","savings_withdrawal","loan_disbursement","loan_repayment"}`; `token_status` in `{"ok","reauth_required"}`.
  - `BankStatementSnapshot(linked_account FK, fetched_at, from_date, to_date, transactions JSON, raw JSON, status, error)`; `status` in `{"ready","failed"}`.
  - `TransactionBankCheck(content_type, object_id, target GenericForeignKey, snapshot FK, result, matched_lines JSON, run_by FK, run_at)`; `result` in `{"matched","no_match","unavailable"}`.

- [ ] **Step 1: Write the failing test**

```python
# mono/tests.py  (replace the file's imports section, keep MonoStatementAnalysisTests for now)
from datetime import date
from django.test import TestCase
from django.contrib.auth import get_user_model
from mono.models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck

User = get_user_model()


class ModelTests(TestCase):
    def test_linked_account_defaults_and_str(self):
        acc = LinkedBankAccount.objects.create(
            label="Ordinary savings", purpose="savings_deposit",
            mono_account_id="mono-123", institution_name="GTBank",
            account_name="Help-LifePlus Cooperative", account_number_masked="****6789",
        )
        self.assertEqual(acc.token_status, "ok")
        self.assertTrue(acc.is_active)
        self.assertIn("Ordinary savings", str(acc))

    def test_snapshot_and_check_link_to_a_transaction(self):
        acc = LinkedBankAccount.objects.create(
            label="L", purpose="loan_repayment", mono_account_id="m",
            institution_name="x", account_name="y", account_number_masked="z",
        )
        snap = BankStatementSnapshot.objects.create(
            linked_account=acc, from_date=date(2026, 8, 1), to_date=date(2026, 8, 31),
            transactions=[], raw={}, status="ready",
        )
        user = User.objects.create_user(username="a", email="a@e.com", password="p")
        chk = TransactionBankCheck.objects.create(
            target=acc, snapshot=snap, result="no_match", matched_lines=[], run_by=user,
        )  # target can be any model; using acc here just to exercise the GFK
        self.assertEqual(chk.result, "no_match")
```

- [ ] **Step 2: Run — expect ImportError / model-not-found**

`... manage.py test mono.tests.ModelTests -v 2` → FAIL.

- [ ] **Step 3: Rewrite `mono/models.py`**

```python
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models


class LinkedBankAccount(models.Model):
    PURPOSE_CHOICES = [
        ("savings_deposit", "Savings deposits (money in)"),
        ("savings_withdrawal", "Savings withdrawals (money out)"),
        ("loan_disbursement", "Loan disbursements (money out)"),
        ("loan_repayment", "Loan repayments (money in)"),
    ]
    TOKEN_STATUS = [("ok", "OK"), ("reauth_required", "Re-authorisation required")]

    label = models.CharField(max_length=100)
    payment_account = models.OneToOneField(
        "savings.PaymentAccount", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="linked_bank_account",
    )
    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES)
    mono_account_id = models.CharField(max_length=255)
    institution_name = models.CharField(max_length=255, blank=True)
    account_name = models.CharField(max_length=255, blank=True)
    account_number_masked = models.CharField(max_length=32, blank=True)
    is_active = models.BooleanField(default=True)
    connected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )
    last_refreshed_at = models.DateTimeField(null=True, blank=True)
    token_status = models.CharField(max_length=20, choices=TOKEN_STATUS, default="ok")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("label",)

    def __str__(self):
        return f"{self.label} — {self.institution_name} {self.account_number_masked}"


class BankStatementSnapshot(models.Model):
    STATUS = [("ready", "Ready"), ("failed", "Failed")]

    linked_account = models.ForeignKey(
        LinkedBankAccount, on_delete=models.CASCADE, related_name="snapshots",
    )
    fetched_at = models.DateTimeField(auto_now_add=True)
    from_date = models.DateField(null=True, blank=True)
    to_date = models.DateField(null=True, blank=True)
    transactions = models.JSONField(default=list)   # list[StatementLine] (see mono/matching.py)
    raw = models.JSONField(default=dict)            # raw Mono response; purged after retention
    status = models.CharField(max_length=10, choices=STATUS, default="ready")
    error = models.TextField(blank=True)

    class Meta:
        ordering = ("-fetched_at",)

    def __str__(self):
        return f"{self.linked_account.label} @ {self.fetched_at:%Y-%m-%d %H:%M}"


class TransactionBankCheck(models.Model):
    RESULT = [("matched", "Matched"), ("no_match", "No match"), ("unavailable", "Unavailable")]

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    target = GenericForeignKey("content_type", "object_id")
    snapshot = models.ForeignKey(
        BankStatementSnapshot, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="checks",
    )
    result = models.CharField(max_length=12, choices=RESULT)
    matched_lines = models.JSONField(default=list)
    run_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+",
    )
    run_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-run_at",)
        indexes = [models.Index(fields=("content_type", "object_id", "-run_at"))]
```

- [ ] **Step 4: Replace `mono/admin.py`**

```python
from django.contrib import admin
from .models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck


@admin.register(LinkedBankAccount)
class LinkedBankAccountAdmin(admin.ModelAdmin):
    list_display = ("label", "purpose", "institution_name", "account_number_masked",
                    "is_active", "token_status", "last_refreshed_at")
    list_filter = ("purpose", "is_active", "token_status")


@admin.register(BankStatementSnapshot)
class BankStatementSnapshotAdmin(admin.ModelAdmin):
    list_display = ("linked_account", "fetched_at", "status", "from_date", "to_date")
    list_filter = ("status", "linked_account")
    readonly_fields = ("transactions", "raw")


@admin.register(TransactionBankCheck)
class TransactionBankCheckAdmin(admin.ModelAdmin):
    list_display = ("content_type", "object_id", "result", "run_by", "run_at")
    list_filter = ("result",)
```

- [ ] **Step 5: Delete the temporary import in `mono/tests.py`** — remove the `MonoStatementAnalysisTests` class and its `from .utils import MonoStatementAPI` import (that util is deleted in Task 2).

- [ ] **Step 6: Make migrations + run tests**

```bash
DATABASE_URL='' DJANGO_DEBUG=True .venv/bin/python manage.py makemigrations mono
DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=help_lifeplus.test_settings .venv/bin/python manage.py test mono -v 2
```
Expected: migration created (drops `MonoAccount`/`BankStatement`, adds the three models); `ModelTests` PASS.

- [ ] **Step 7: Commit**

```bash
git add mono/models.py mono/admin.py mono/tests.py
git commit -m "feat(mono): reconciliation data model; drop member-scoped MonoAccount/BankStatement"
```

---

### Task 2: Settings, feature flag, and remove dead code

**Files:**
- Modify: `help_lifeplus/settings.py` (add `MONO_*`; delete the `CSP_*` block)
- Delete: `mono/utils.py`, `templates/mono/bank_statement.html`, `templates/mono/mono_connect.html`
- Modify: `mono/views.py`, `mono/urls.py` (gut to a placeholder; Tasks 6–7 rebuild)
- Test: `mono/tests.py`

- [ ] **Step 1: Add settings** — after the existing `MONO_SECRET_KEY` / `MONO_PUBLIC_KEY` lines in `settings.py`:

```python
# Mono reconciliation
MONO_RECONCILIATION_ENABLED = config('MONO_RECONCILIATION_ENABLED', default=False, cast=bool)
MONO_API_BASE = config('MONO_API_BASE', default='https://api.withmono.com')
MONO_STATEMENT_PERIOD = config('MONO_STATEMENT_PERIOD', default='1month')
MONO_SNAPSHOT_MAX_AGE_MINUTES = config('MONO_SNAPSHOT_MAX_AGE_MINUTES', default=90, cast=int)
MONO_MATCH_AMOUNT_TOLERANCE = config('MONO_MATCH_AMOUNT_TOLERANCE', default='0.00')
MONO_MATCH_LOOKBACK_DAYS = config('MONO_MATCH_LOOKBACK_DAYS', default=3, cast=int)
MONO_MATCH_LOOKAHEAD_DAYS = config('MONO_MATCH_LOOKAHEAD_DAYS', default=2, cast=int)
MONO_RAW_RETENTION_DAYS = config('MONO_RAW_RETENTION_DAYS', default=90, cast=int)
```

- [ ] **Step 2: Delete the inert CSP block** — remove the whole `# Content Security Policy Settings` section (`CSP_DEFAULT_SRC` … `CSP_IMG_SRC`) from `settings.py`. `django-csp` is not installed, so these do nothing. Leave a one-line comment: `# CSP: intentionally not configured; enabling it is a separate hardening task.`

- [ ] **Step 3: Delete dead files**

```bash
git rm mono/utils.py templates/mono/bank_statement.html templates/mono/mono_connect.html
```

- [ ] **Step 4: Stub `mono/urls.py` and `mono/views.py`** so the project imports cleanly until Task 6:

```python
# mono/urls.py
from django.urls import path
app_name = 'mono'
urlpatterns = []
```
```python
# mono/views.py
# Rebuilt in Tasks 6-7 and 9-10.
```

- [ ] **Step 5: Fix the admin nav link** — `templates/includes/admin_nav.html` line ~84: change `{% url 'mono:mono_connect' %}` to `#` temporarily with a comment `{# TODO Task 6: mono:accounts #}`, and the label "Mono Connect" → "Bank Data". (Task 6 restores the URL.)

- [ ] **Step 6: Run the full suite**

```bash
DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=help_lifeplus.test_settings .venv/bin/python manage.py test 2>&1 | tail -15
```
Expected: `manage.py` still imports; any test that referenced `mono.urls` names or the deleted templates now fails — **note which** and fix in the task that owns that template (Tasks 11). The `mono` app's own `ModelTests` PASS. Existing non-mono tests: **must stay green** except ones asserting on the old `mono_connect` URL (grep `mono:` in `*/tests.py`; there were none as of the review — confirm).

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "chore(mono): settings + feature flag; remove dead statement/CSP code"
```

---

### Task 3: `mono/matching.py` — statement normalisation

**Files:**
- Create: `mono/matching.py`
- Test: `mono/tests.py`

**Interfaces:**
- Produces:
  - `StatementLine` = `dict` with keys `date` (`datetime.date`), `type` (`"credit"|"debit"`), `amount` (`Decimal`, positive), `narration` (`str`), `balance` (`Decimal`), `mono_ref` (`str`).
  - `normalise_statement(raw: dict) -> list[StatementLine]` — maps the assumed Mono `{"data":[...]}` shape to `StatementLine`s; tolerates missing `balance`/`narration`; skips rows with no parseable amount or date.

- [ ] **Step 1: Failing test**

```python
from datetime import date
from decimal import Decimal
from mono.matching import normalise_statement


class NormaliseTests(TestCase):
    RAW = {"data": [
        {"date": "2026-08-03T00:00:00.000Z", "type": "credit", "amount": 15000,
         "balance": 42000, "narration": "TRF FROM ADA LOVELACE REF SV-9001", "_id": "a1"},
        {"date": "2026-08-04", "type": "debit", "amount": "2500.50",
         "narration": "POS PURCHASE"},
        {"type": "credit", "amount": None, "narration": "junk"},  # dropped
    ]}

    def test_maps_and_filters(self):
        lines = normalise_statement(self.RAW)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["date"], date(2026, 8, 3))
        self.assertEqual(lines[0]["type"], "credit")
        self.assertEqual(lines[0]["amount"], Decimal("15000"))
        self.assertEqual(lines[0]["balance"], Decimal("42000"))
        self.assertEqual(lines[0]["mono_ref"], "a1")
        self.assertEqual(lines[1]["amount"], Decimal("2500.50"))
        self.assertEqual(lines[1]["balance"], Decimal("0"))

    def test_empty_or_missing_data(self):
        self.assertEqual(normalise_statement({}), [])
        self.assertEqual(normalise_statement({"data": None}), [])
```

- [ ] **Step 2: Run — FAIL (module missing).**

- [ ] **Step 3: Implement `mono/matching.py` (normalisation half)**

```python
from __future__ import annotations
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

StatementLine = dict


def _to_date(value):
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:len(fmt) + 4], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _to_decimal(value, default=Decimal("0")):
    if value in (None, ""):
        return default
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return default


def normalise_statement(raw: dict) -> list[StatementLine]:
    rows = (raw or {}).get("data") or []
    lines: list[StatementLine] = []
    for row in rows:
        d = _to_date(row.get("date"))
        amount = _to_decimal(row.get("amount"), default=None)
        if d is None or amount is None or amount <= 0:
            continue
        kind = str(row.get("type", "")).lower()
        if kind not in ("credit", "debit"):
            continue
        lines.append({
            "date": d,
            "type": kind,
            "amount": amount,
            "narration": str(row.get("narration") or "").strip(),
            "balance": _to_decimal(row.get("balance")),
            "mono_ref": str(row.get("_id") or row.get("id") or ""),
        })
    lines.sort(key=lambda l: (l["date"], l["mono_ref"]))
    return lines
```
Note: `_to_decimal(..., default=None)` must return `None` (not `Decimal("0")`) when unparseable — adjust the guard so `default is None` short-circuits before the `except`. Simplest: special-case at the top: `if default is None and value in (None, ""): return None`.

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: Commit**

```bash
git add mono/matching.py mono/tests.py
git commit -m "feat(mono): normalise Mono statement rows to StatementLine"
```

---

### Task 4: `mono/matching.py` — `find_matches`

**Files:**
- Modify: `mono/matching.py`
- Test: `mono/tests.py`

**Interfaces:**
- Consumes: `StatementLine` list (Task 3).
- Produces:
  `find_matches(lines, *, direction, amount, on_or_after, on_or_before, narration_terms, amount_tolerance=Decimal("0")) -> list[dict]`
  — each result is `{"line": StatementLine, "strength": "strong"|"weak", "score": int}`, sorted by `score` desc then date proximity to `on_or_before`.
  - `direction` in `{"credit","debit"}`; only lines of that `type` are considered.
  - `narration_terms`: iterable of strings (member ref, surname, first name, phone digits, account-name words); a case-insensitive substring hit adds to `score`; a line with `score > 0` is `strong`, else `weak`.

- [ ] **Step 1: Failing tests** (append to `mono/tests.py`)

```python
from mono.matching import find_matches

def _line(d, kind, amt, narr="", bal="0", ref="r"):
    from datetime import date as _date
    from decimal import Decimal as _D
    return {"date": _date(2026, 8, d), "type": kind, "amount": _D(str(amt)),
            "narration": narr, "balance": _D(bal), "mono_ref": ref}


class FindMatchesTests(TestCase):
    def setUp(self):
        from datetime import date
        self.window = dict(on_or_after=date(2026, 8, 1), on_or_before=date(2026, 8, 6))

    def test_exact_amount_and_window_credit_only(self):
        lines = [
            _line(3, "credit", 15000, "TRF ADA REF SV-9001", ref="a"),
            _line(3, "debit", 15000, "should be ignored", ref="b"),
            _line(9, "credit", 15000, "out of window", ref="c"),
            _line(3, "credit", 15001, "wrong amount", ref="d"),
        ]
        res = find_matches(lines, direction="credit", amount=Decimal("15000"),
                           narration_terms=["SV-9001", "ADA"], **self.window)
        self.assertEqual([r["line"]["mono_ref"] for r in res], ["a"])
        self.assertEqual(res[0]["strength"], "strong")

    def test_amount_tolerance(self):
        lines = [_line(3, "credit", 14990, "bank fee took 10", ref="a")]
        none_ = find_matches(lines, direction="credit", amount=Decimal("15000"),
                             narration_terms=[], **self.window)
        self.assertEqual(none_, [])
        some = find_matches(lines, direction="credit", amount=Decimal("15000"),
                            narration_terms=[], amount_tolerance=Decimal("20"), **self.window)
        self.assertEqual(len(some), 1)
        self.assertEqual(some[0]["strength"], "weak")

    def test_multiple_candidates_sorted_strong_first(self):
        lines = [
            _line(2, "credit", 5000, "random", ref="weak"),
            _line(4, "credit", 5000, "TRF FROM MUSA 08031234567", ref="strong"),
        ]
        res = find_matches(lines, direction="credit", amount=Decimal("5000"),
                           narration_terms=["MUSA", "08031234567"], **self.window)
        self.assertEqual([r["line"]["mono_ref"] for r in res], ["strong", "weak"])

    def test_debit_direction_for_payouts(self):
        lines = [_line(3, "debit", 20000, "DISBURSEMENT LN-77", ref="a")]
        res = find_matches(lines, direction="debit", amount=Decimal("20000"),
                           narration_terms=["LN-77"], **self.window)
        self.assertEqual(len(res), 1)

    def test_no_lines(self):
        self.assertEqual(
            find_matches([], direction="credit", amount=Decimal("1"),
                        narration_terms=[], **self.window), [])
```

- [ ] **Step 2: Run — FAIL.**

- [ ] **Step 3: Implement `find_matches` in `mono/matching.py`**

```python
def find_matches(lines, *, direction, amount, on_or_after, on_or_before,
                 narration_terms, amount_tolerance=Decimal("0")):
    amount = Decimal(str(amount))
    tol = Decimal(str(amount_tolerance))
    terms = [t for t in (str(x).strip().lower() for x in narration_terms) if t]

    results = []
    for line in lines:
        if line["type"] != direction:
            continue
        if abs(line["amount"] - amount) > tol:
            continue
        if not (on_or_after <= line["date"] <= on_or_before):
            continue
        narr = line["narration"].lower()
        score = sum(1 for t in terms if t in narr)
        results.append({
            "line": line,
            "score": score,
            "strength": "strong" if score > 0 else "weak",
        })

    results.sort(key=lambda r: (-r["score"], abs((r["line"]["date"] - on_or_before).days)))
    return results
```

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: Commit**

```bash
git add mono/matching.py mono/tests.py
git commit -m "feat(mono): find_matches — amount/date/direction filter + narration scoring"
```

---

### Task 5: `mono/client.py` — `MonoClient`

> **VERIFY the assumed contract (top of this plan) against current Mono docs before implementing.** If shapes differ, adjust the method bodies and Task 8's normalisation only.

**Files:**
- Create: `mono/client.py`
- Test: `mono/tests.py`

**Interfaces:**
- Produces:
  - `class MonoAPIError(Exception)` with `.status`, `.code`, `.message`.
  - `MonoClient(secret_key=None, base=None)` — defaults from `settings.MONO_SECRET_KEY` / `settings.MONO_API_BASE`.
  - `.exchange_code(code) -> str` (account id)
  - `.get_account(account_id) -> dict` (raw)
  - `.get_statement(account_id, period) -> dict` (raw)
  - All raise `MonoAPIError` on non-2xx or transport failure; one retry on 429/5xx; 30s timeout; never put the secret or the raw body in the exception message.

- [ ] **Step 1: Failing tests**

```python
from unittest.mock import patch, MagicMock
from mono.client import MonoClient, MonoAPIError


def _resp(status, json_body):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = json_body
    return r


class MonoClientTests(TestCase):
    @patch("mono.client.requests.get")
    def test_get_statement_ok(self, mock_get):
        mock_get.return_value = _resp(200, {"data": [{"amount": 1}]})
        out = MonoClient(secret_key="s").get_statement("acc", "1month")
        self.assertEqual(out, {"data": [{"amount": 1}]})
        self.assertIn("acc/statement", mock_get.call_args.args[0])
        self.assertEqual(mock_get.call_args.kwargs["headers"]["mono-sec-key"], "s")

    @patch("mono.client.requests.get")
    def test_retries_once_on_500_then_raises(self, mock_get):
        mock_get.side_effect = [_resp(500, {}), _resp(503, {"message": "down"})]
        with self.assertRaises(MonoAPIError) as ctx:
            MonoClient(secret_key="s").get_statement("acc", "1month")
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(ctx.exception.status, 503)

    @patch("mono.client.requests.get")
    def test_400_raises_without_leaking_secret(self, mock_get):
        mock_get.return_value = _resp(400, {"message": "bad", "code": "INVALID"})
        with self.assertRaises(MonoAPIError) as ctx:
            MonoClient(secret_key="supersecret").get_statement("acc", "1month")
        self.assertNotIn("supersecret", str(ctx.exception))
        self.assertEqual(ctx.exception.code, "INVALID")

    @patch("mono.client.requests.post")
    def test_exchange_code(self, mock_post):
        mock_post.return_value = _resp(200, {"id": "acc-9"})
        self.assertEqual(MonoClient(secret_key="s").exchange_code("code123"), "acc-9")
```

- [ ] **Step 2: Run — FAIL.**

- [ ] **Step 3: Implement `mono/client.py`**

```python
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
                resp = requests.request(method, url, headers=self._headers,
                                        timeout=_TIMEOUT, **kw)
            except requests.RequestException as exc:
                logger.warning("Mono transport error: %s", exc.__class__.__name__)
                raise MonoAPIError(0, "transport", "network error contacting Mono") from None
            if resp.status_code in _RETRY_STATUSES and attempts == 1:
                time.sleep(1.0)
                continue
            try:
                body = resp.json()
            except ValueError:
                body = {}
            if 200 <= resp.status_code < 300:
                return body
            raise MonoAPIError(
                resp.status_code,
                str(body.get("code", "error")),
                str(body.get("message", "request failed"))[:200],
            )

    def exchange_code(self, code):
        body = self._request("POST", f"{self._base}/account/auth", json={"code": code})
        return body.get("id") or (body.get("data") or {}).get("id")

    def get_account(self, account_id):
        return self._request("GET", f"{self._base}/accounts/{account_id}")

    def get_statement(self, account_id, period):
        return self._request(
            "GET", f"{self._base}/accounts/{account_id}/statement",
            params={"period": period, "output": "json"},
        )
```
Tests patch `mono.client.requests.get` / `.post`; `_request` uses `requests.request`. Change `_request` to call `requests.get`/`requests.post` directly by method, or change the tests to patch `mono.client.requests.request`. **Use the latter** — update Step 1 patches to `@patch("mono.client.requests.request")` and drop the `_resp` method-arg assumptions; assert on `mock_req.call_args`.

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: Commit**

```bash
git add mono/client.py mono/tests.py
git commit -m "feat(mono): MonoClient with retry, timeout, non-leaking errors"
```

---

### Task 6: Admin connect / list / refresh / remove — views, urls, template

**Files:**
- Create: `mono/views.py` (list/connect/refresh/remove), rewrite `mono/urls.py`
- Create: `templates/mono/accounts_list.html`
- Modify: `templates/includes/admin_nav.html` (restore the link → `mono:accounts`)
- Test: `mono/tests.py`

**Interfaces:**
- Consumes: `MonoClient` (Task 5), `LinkedBankAccount` (Task 1), `refresh_snapshot` (Task 8 — but list/remove don't need it; the "Connect" view stores the account, "Refresh" delegates to Task 8's service).
- Produces URL names: `mono:accounts`, `mono:connect`, `mono:refresh`, `mono:reauth`, `mono:remove`.

> Ordering note: this task's "Refresh" button posts to `mono:refresh`, which calls `services.refresh_snapshot` from Task 8. Implement Task 8 first if doing these inline; if using subagents, Task 8 is a dependency edge — sequence 1→2→3→4→5→8→6→7→9→10→11→12.

- [ ] **Step 1: Failing test**

```python
class ConnectViewsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="ad", email="ad@e.com", password="p")
        self.admin.role = 2
        self.admin.is_staff = True
        self.admin.save()
        self.member = User.objects.create_user(username="mb", email="mb@e.com", password="p")

    def test_list_is_staff_only(self):
        self.client.force_login(self.member)
        self.assertNotEqual(self.client.get("/mono/accounts/").status_code, 200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/mono/accounts/").status_code, 200)

    @patch("mono.views.MonoClient")
    def test_connect_stores_linked_account(self, MockClient):
        inst = MockClient.return_value
        inst.exchange_code.return_value = "acc-1"
        inst.get_account.return_value = {"account": {
            "institution": {"name": "GTBank"}, "name": "COOP OPS",
            "accountNumber": "0123456789"}}
        self.client.force_login(self.admin)
        resp = self.client.post("/mono/accounts/connect/", {
            "code": "c", "label": "Ordinary savings", "purpose": "savings_deposit"})
        self.assertIn(resp.status_code, (200, 302))
        acc = LinkedBankAccount.objects.get()
        self.assertEqual(acc.mono_account_id, "acc-1")
        self.assertEqual(acc.institution_name, "GTBank")
        self.assertEqual(acc.account_number_masked, "******6789")
        self.assertEqual(acc.connected_by, self.admin)

    def test_remove_deactivates_and_drops_snapshots(self):
        acc = LinkedBankAccount.objects.create(
            label="L", purpose="savings_deposit", mono_account_id="m",
            institution_name="x", account_name="y", account_number_masked="z")
        BankStatementSnapshot.objects.create(linked_account=acc, transactions=[], raw={})
        self.client.force_login(self.admin)
        self.client.post(f"/mono/accounts/{acc.pk}/remove/")
        acc.refresh_from_db()
        self.assertFalse(acc.is_active)
        self.assertEqual(acc.snapshots.count(), 0)
```

- [ ] **Step 2: Run — FAIL.**

- [ ] **Step 3: `mono/urls.py`**

```python
from django.urls import path
from . import views

app_name = 'mono'
urlpatterns = [
    path('accounts/', views.LinkedAccountListView.as_view(), name='accounts'),
    path('accounts/connect/', views.ConnectAccountView.as_view(), name='connect'),
    path('accounts/<int:pk>/refresh/', views.RefreshSnapshotView.as_view(), name='refresh'),
    path('accounts/<int:pk>/reauth/', views.ReauthView.as_view(), name='reauth'),
    path('accounts/<int:pk>/remove/', views.RemoveAccountView.as_view(), name='remove'),
    path('check/savings/<int:pk>/', views.CheckTransactionView.as_view(),
         {'model': 'savings'}, name='check_savings'),
    path('check/loan/<int:pk>/', views.CheckTransactionView.as_view(),
         {'model': 'loan'}, name='check_loan'),
]
```

- [ ] **Step 4: `mono/views.py`** (connect/list/refresh/remove; `CheckTransactionView` added in Task 10 — add a stub now)

```python
import json
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import ListView

from audit.services import log_action
from .client import MonoClient, MonoAPIError
from .models import LinkedBankAccount
from . import services


class AdminOnly(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        u = self.request.user
        return u.is_authenticated and getattr(u, "role", None) == 2


class LinkedAccountListView(AdminOnly, ListView):
    model = LinkedBankAccount
    template_name = "mono/accounts_list.html"
    context_object_name = "accounts"


class ConnectAccountView(AdminOnly, View):
    def post(self, request):
        code = request.POST.get("code")
        label = request.POST.get("label", "").strip()
        purpose = request.POST.get("purpose")
        if not (code and label and purpose):
            messages.error(request, "Code, label and purpose are required.")
            return redirect("mono:accounts")
        client = MonoClient()
        try:
            account_id = client.exchange_code(code)
            info = client.get_account(account_id).get("account", {})
        except MonoAPIError as exc:
            messages.error(request, f"Mono could not link the account: {exc.message}")
            return redirect("mono:accounts")
        number = str(info.get("accountNumber") or "")
        acc = LinkedBankAccount.objects.create(
            label=label, purpose=purpose, mono_account_id=account_id,
            institution_name=(info.get("institution") or {}).get("name", ""),
            account_name=info.get("name", ""),
            account_number_masked=("*" * max(0, len(number) - 4) + number[-4:]),
            connected_by=request.user,
        )
        log_action(request.user, "bank_account_linked", acc)
        messages.success(request, f"Linked {acc.label}.")
        return redirect("mono:accounts")


class RefreshSnapshotView(AdminOnly, View):
    def post(self, request, pk):
        acc = get_object_or_404(LinkedBankAccount, pk=pk)
        force = request.POST.get("force") or request.GET.get("force")
        snap = services.refresh_snapshot(acc, force=bool(force), actor=request.user)
        if snap.status == "ready":
            messages.success(request, f"Statement refreshed ({snap.transactions and len(snap.transactions) or 0} rows).")
        else:
            messages.error(request, f"Refresh failed: {snap.error}")
        return redirect("mono:accounts")


class ReauthView(AdminOnly, View):
    def get(self, request, pk):
        get_object_or_404(LinkedBankAccount, pk=pk)
        # Re-run the Connect widget for this account (same template as connect).
        return redirect("mono:accounts")  # widget handled client-side; see accounts_list.html


class RemoveAccountView(AdminOnly, View):
    def post(self, request, pk):
        acc = get_object_or_404(LinkedBankAccount, pk=pk)
        acc.snapshots.all().delete()
        acc.is_active = False
        acc.save(update_fields=["is_active"])
        log_action(request.user, "bank_account_removed", acc)
        messages.success(request, f"Removed {acc.label}.")
        return redirect("mono:accounts")


class CheckTransactionView(AdminOnly, View):
    """Implemented in Task 10."""
    def post(self, request, pk, model):
        return JsonResponse({"error": "not implemented"}, status=501)
```

- [ ] **Step 5: `templates/mono/accounts_list.html`** — extends `base.html`, includes `includes/admin_nav.html`, wraps content in `<main class="content">` (shell pattern). A table of `accounts` (label, purpose, institution, masked number, last refreshed, token status) with per-row Refresh/Remove forms (POST + `{% csrf_token %}`), and a "Connect an account" section that loads the Mono Connect widget (`<script src="https://connect.withmono.com/connect.js">`), collects `label` + `purpose`, and POSTs `code` to `mono:connect` on `onSuccess`. Reuse the JS shape from the old `mono_connect.html` (git history) but point it at `mono:connect` and add the label/purpose fields.

- [ ] **Step 6: Restore admin nav link** — `templates/includes/admin_nav.html`: `{% url 'mono:accounts' %}`, label "Bank Data".

- [ ] **Step 7: Run tests — PASS** (`ConnectViewsTests`, and `mono` suite).

- [ ] **Step 8: Commit**

```bash
git add mono/views.py mono/urls.py templates/mono/accounts_list.html templates/includes/admin_nav.html mono/tests.py
git commit -m "feat(mono): admin connect/list/refresh/remove for linked bank accounts"
```

---

### Task 7: `mono_verification` property on the transaction models

**Files:**
- Modify: `loans/models.py` (add property to `LoanTransaction`)
- Modify: `savings/models.py` (add property to `SavingsTransaction`)
- Test: `mono/tests.py`

**Interfaces:**
- Produces: `SavingsTransaction.mono_verification` and `LoanTransaction.mono_verification` → the latest `TransactionBankCheck` for that instance, or `None`.

- [ ] **Step 1: Failing test**

```python
class VerificationPropertyTests(TestCase):
    def test_latest_check_is_exposed(self):
        from django.contrib.contenttypes.models import ContentType
        # Build a minimal SavingsTransaction; reuse loans/tests or savings helpers if present.
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        acct = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
                                             account_number="1", bank_name="b")
        u = User.objects.create_user(username="m", email="m@e.com", password="p")
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
                                          payment_account=acct, amount=0, status="active")
        txn = SavingsTransaction.objects.create(savings_plan=plan, transaction_type="deposit",
                                                amount=100, reference_number="SV-1")
        self.assertIsNone(txn.mono_verification)
        acc = LinkedBankAccount.objects.create(label="L", purpose="savings_deposit",
              mono_account_id="m", institution_name="x", account_name="y",
              account_number_masked="z")
        snap = BankStatementSnapshot.objects.create(linked_account=acc, transactions=[], raw={})
        TransactionBankCheck.objects.create(target=txn, snapshot=snap, result="no_match",
                                            matched_lines=[], run_by=u)
        latest = TransactionBankCheck.objects.create(target=txn, snapshot=snap,
                                            result="matched", matched_lines=[{"x": 1}], run_by=u)
        txn.refresh_from_db()
        self.assertEqual(txn.mono_verification.pk, latest.pk)
        self.assertEqual(txn.mono_verification.result, "matched")
```

- [ ] **Step 2: Run — FAIL (`mono_verification` attr missing).**

- [ ] **Step 3: Add the property** to both models (identical body). In `savings/models.py` on `SavingsTransaction`, and `loans/models.py` on `LoanTransaction`:

```python
    @property
    def mono_verification(self):
        # Latest bank-reconciliation check for this transaction, or None.
        from django.contrib.contenttypes.models import ContentType
        from mono.models import TransactionBankCheck
        ct = ContentType.objects.get_for_model(self.__class__)
        return (TransactionBankCheck.objects
                .filter(content_type=ct, object_id=self.pk)
                .order_by("-run_at")
                .first())
```

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: Commit**

```bash
git add loans/models.py savings/models.py mono/tests.py
git commit -m "feat(mono): mono_verification property = latest bank check per transaction"
```

---

### Task 8: `mono/services.py` — `refresh_snapshot`

**Files:**
- Create: `mono/services.py`
- Test: `mono/tests.py`

**Interfaces:**
- Consumes: `MonoClient` (Task 5), `normalise_statement` (Task 3), `LinkedBankAccount` / `BankStatementSnapshot` (Task 1).
- Produces:
  - `refresh_snapshot(account, *, force=False, actor=None) -> BankStatementSnapshot`
    — if a `ready` snapshot exists newer than `MONO_SNAPSHOT_MAX_AGE_MINUTES` and not `force`, returns it. Else calls `client.get_statement`, normalises, writes a `ready` snapshot (sets `account.last_refreshed_at`, `token_status="ok"`), logs `bank_statement_refreshed`. On `MonoAPIError`: writes a `failed` snapshot with `.error`; if the error looks like auth (`status in (401, 403)`), sets `account.token_status="reauth_required"`.
  - `latest_ready_snapshot(account) -> BankStatementSnapshot | None`.

- [ ] **Step 1: Failing tests**

```python
from datetime import timedelta
from unittest.mock import patch
from django.utils import timezone
from mono import services
from mono.client import MonoAPIError


class RefreshSnapshotTests(TestCase):
    def setUp(self):
        self.acc = LinkedBankAccount.objects.create(
            label="L", purpose="savings_deposit", mono_account_id="acc-1",
            institution_name="x", account_name="y", account_number_masked="z")

    @patch("mono.services.MonoClient")
    def test_fetches_normalises_and_stores(self, MockClient):
        MockClient.return_value.get_statement.return_value = {
            "data": [{"date": "2026-08-03", "type": "credit", "amount": 15000,
                      "balance": 20000, "narration": "TRF", "_id": "x1"}]}
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "ready")
        self.assertEqual(len(snap.transactions), 1)
        self.acc.refresh_from_db()
        self.assertIsNotNone(self.acc.last_refreshed_at)

    @patch("mono.services.MonoClient")
    def test_uses_cache_within_max_age(self, MockClient):
        MockClient.return_value.get_statement.return_value = {"data": []}
        first = services.refresh_snapshot(self.acc, force=True)
        again = services.refresh_snapshot(self.acc, force=False)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(MockClient.return_value.get_statement.call_count, 1)

    @patch("mono.services.MonoClient")
    def test_auth_error_marks_reauth(self, MockClient):
        MockClient.return_value.get_statement.side_effect = MonoAPIError(401, "unauth", "expired")
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "failed")
        self.acc.refresh_from_db()
        self.assertEqual(self.acc.token_status, "reauth_required")
```

- [ ] **Step 2: Run — FAIL.**

- [ ] **Step 3: Implement `mono/services.py`**

```python
from datetime import timedelta
from django.conf import settings
from django.utils import timezone

from audit.services import log_action
from .client import MonoClient, MonoAPIError
from .matching import normalise_statement
from .models import BankStatementSnapshot


def latest_ready_snapshot(account):
    return account.snapshots.filter(status="ready").order_by("-fetched_at").first()


def _is_fresh(snapshot):
    if not snapshot:
        return False
    age = timezone.now() - snapshot.fetched_at
    return age <= timedelta(minutes=settings.MONO_SNAPSHOT_MAX_AGE_MINUTES)


def refresh_snapshot(account, *, force=False, actor=None):
    current = latest_ready_snapshot(account)
    if current and _is_fresh(current) and not force:
        return current

    client = MonoClient()
    try:
        raw = client.get_statement(account.mono_account_id, settings.MONO_STATEMENT_PERIOD)
    except MonoAPIError as exc:
        snap = BankStatementSnapshot.objects.create(
            linked_account=account, transactions=[], raw={}, status="failed",
            error=exc.message[:500],
        )
        if exc.status in (401, 403):
            account.token_status = "reauth_required"
            account.save(update_fields=["token_status"])
        return snap

    lines = normalise_statement(raw)
    dates = [l["date"] for l in lines]
    snap = BankStatementSnapshot.objects.create(
        linked_account=account,
        transactions=[
            {**l, "date": l["date"].isoformat(),
             "amount": str(l["amount"]), "balance": str(l["balance"])}
            for l in lines
        ],
        raw=raw,
        status="ready",
        from_date=min(dates) if dates else None,
        to_date=max(dates) if dates else None,
    )
    account.last_refreshed_at = timezone.now()
    account.token_status = "ok"
    account.save(update_fields=["last_refreshed_at", "token_status"])
    if actor:
        log_action(actor, "bank_statement_refreshed", account)
    return snap
```
Note: `transactions` is stored JSON-serialisable (dates/decimals → strings). Task 9's `run_bank_check` must parse them back (`date.fromisoformat`, `Decimal`). Add a helper `deserialize_lines(snapshot) -> list[StatementLine]` in `mono/matching.py` and a test for it (round-trips one line).

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: Commit**

```bash
git add mono/services.py mono/matching.py mono/tests.py
git commit -m "feat(mono): refresh_snapshot service with cache + reauth handling"
```

---

### Task 9: `mono/services.py` — `run_bank_check`

**Files:**
- Modify: `mono/services.py`, `mono/matching.py` (add `deserialize_lines`)
- Modify: `audit/models.py` (add `ACTION_CHOICES` entries) + migration
- Test: `mono/tests.py`

**Interfaces:**
- Consumes: `find_matches` (Task 4), `refresh_snapshot` / `latest_ready_snapshot` (Task 8), `LinkedBankAccount` (Task 1).
- Produces:
  - `run_bank_check(transaction, *, actor) -> TransactionBankCheck`
    — resolves the flow: `SavingsTransaction` deposit → `purpose="savings_deposit"`, withdrawal → `savings_withdrawal`; `LoanTransaction` disbursement → `loan_disbursement`, repayment → `loan_repayment`. Picks the active `LinkedBankAccount` with that purpose. If none, or `MONO_RECONCILIATION_ENABLED` is false → writes `result="unavailable"`. Else ensures a fresh snapshot, builds `narration_terms` from the member (ref number, first/last name, phone digits, account-name words), builds the date window from `transaction_date ± lookback/lookahead`, calls `find_matches`, writes a `TransactionBankCheck` (`matched` if any results, else `no_match`), logs `transaction_bank_checked`.
  - Direction: `credit` for `savings_deposit` / `loan_repayment`; `debit` otherwise.

- [ ] **Step 1: Add audit choices** — in `audit/models.py`, extend `ACTION_CHOICES`:

```python
        ('bank_account_linked', 'Bank Account Linked'),
        ('bank_account_removed', 'Bank Account Removed'),
        ('bank_statement_refreshed', 'Bank Statement Refreshed'),
        ('transaction_bank_checked', 'Transaction Checked Against Bank'),
```
Then `makemigrations audit`.

- [ ] **Step 2: Failing tests**

```python
from decimal import Decimal
from django.test import override_settings


@override_settings(MONO_RECONCILIATION_ENABLED=True)
class RunBankCheckTests(TestCase):
    def _savings_txn(self, amount, ref, first="Ada", last="Lovelace"):
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        pa = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
                                           account_number="1", bank_name="b")
        u = User.objects.create_user(username=ref, email=f"{ref}@e.com", password="p",
                                     first_name=first, last_name=last)
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
                                          payment_account=pa, amount=0, status="active")
        return SavingsTransaction.objects.create(savings_plan=plan,
                transaction_type="deposit", amount=amount, reference_number=ref)

    def test_unavailable_when_no_linked_account(self):
        from mono.services import run_bank_check
        txn = self._savings_txn(Decimal("15000"), "SV-1")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "unavailable")

    @patch("mono.services.MonoClient")
    def test_matched_when_credit_line_present(self, MockClient):
        from mono.services import run_bank_check
        MockClient.return_value.get_statement.return_value = {"data": [{
            "date": timezone.now().date().isoformat(), "type": "credit", "amount": 15000,
            "balance": 1, "narration": "TRF FROM ADA LOVELACE SV-2", "_id": "x"}]}
        LinkedBankAccount.objects.create(label="Ord", purpose="savings_deposit",
            mono_account_id="acc", institution_name="i", account_name="n",
            account_number_masked="m")
        txn = self._savings_txn(Decimal("15000"), "SV-2")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "matched")
        self.assertEqual(len(chk.matched_lines), 1)

    @patch("mono.services.MonoClient")
    def test_no_match_when_amount_wrong(self, MockClient):
        from mono.services import run_bank_check
        MockClient.return_value.get_statement.return_value = {"data": [{
            "date": timezone.now().date().isoformat(), "type": "credit", "amount": 999,
            "balance": 1, "narration": "x", "_id": "y"}]}
        LinkedBankAccount.objects.create(label="Ord", purpose="savings_deposit",
            mono_account_id="acc", institution_name="i", account_name="n",
            account_number_masked="m")
        txn = self._savings_txn(Decimal("15000"), "SV-3")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "no_match")
```

- [ ] **Step 3: Run — FAIL.**

- [ ] **Step 4: Implement**

`mono/matching.py` — add:

```python
def deserialize_lines(snapshot) -> list[StatementLine]:
    out = []
    for l in snapshot.transactions or []:
        out.append({
            "date": _to_date(l["date"]),
            "type": l["type"],
            "amount": Decimal(str(l["amount"])),
            "narration": l.get("narration", ""),
            "balance": Decimal(str(l.get("balance", "0"))),
            "mono_ref": l.get("mono_ref", ""),
        })
    return out
```

`mono/services.py` — add:

```python
import re
from datetime import timedelta
from django.contrib.contenttypes.models import ContentType
from .matching import deserialize_lines, find_matches
from .models import LinkedBankAccount, TransactionBankCheck

_PURPOSE_BY_FLOW = {
    ("savings", "deposit"): ("savings_deposit", "credit"),
    ("savings", "withdrawal"): ("savings_withdrawal", "debit"),
    ("loan", "disbursement"): ("loan_disbursement", "debit"),
    ("loan", "repayment"): ("loan_repayment", "credit"),
}


def _member_of(transaction):
    if hasattr(transaction, "savings_plan"):
        return transaction.savings_plan.user
    return transaction.loan.user


def _flow(transaction):
    if transaction.__class__.__name__ == "SavingsTransaction":
        return "savings", transaction.transaction_type
    return "loan", transaction.transaction_type


def _narration_terms(transaction, member):
    terms = [getattr(transaction, "reference_number", "") or "",
             member.first_name or "", member.last_name or ""]
    profile = getattr(member, "userprofile", None)
    phone = re.sub(r"\D", "", getattr(profile, "phone_number", "") or "")
    if len(phone) >= 7:
        terms.append(phone)
    acc = LinkedBankAccount.objects.filter(is_active=True).first()
    return [t for t in terms if t]


def _record(transaction, actor, *, result, snapshot=None, lines=None):
    ct = ContentType.objects.get_for_model(transaction.__class__)
    chk = TransactionBankCheck.objects.create(
        content_type=ct, object_id=transaction.pk, snapshot=snapshot,
        result=result, matched_lines=lines or [], run_by=actor,
    )
    log_action(actor, "transaction_bank_checked", transaction,
               description=f"{result}")
    return chk


def run_bank_check(transaction, *, actor):
    if not settings.MONO_RECONCILIATION_ENABLED:
        return _record(transaction, actor, result="unavailable")

    system, ttype = _flow(transaction)
    mapping = _PURPOSE_BY_FLOW.get((system, ttype))
    if not mapping:
        return _record(transaction, actor, result="unavailable")
    purpose, direction = mapping

    account = LinkedBankAccount.objects.filter(purpose=purpose, is_active=True).first()
    if not account:
        return _record(transaction, actor, result="unavailable")

    snapshot = refresh_snapshot(account, actor=actor)
    if snapshot.status != "ready":
        return _record(transaction, actor, result="unavailable", snapshot=snapshot)

    member = _member_of(transaction)
    txn_date = timezone.localtime(transaction.transaction_date).date()
    matches = find_matches(
        deserialize_lines(snapshot),
        direction=direction,
        amount=transaction.amount,
        on_or_after=txn_date - timedelta(days=settings.MONO_MATCH_LOOKBACK_DAYS),
        on_or_before=txn_date + timedelta(days=settings.MONO_MATCH_LOOKAHEAD_DAYS),
        narration_terms=_narration_terms(transaction, member),
        amount_tolerance=settings.MONO_MATCH_AMOUNT_TOLERANCE,
    )
    lines = [
        {**m["line"], "date": m["line"]["date"].isoformat(),
         "amount": str(m["line"]["amount"]), "balance": str(m["line"]["balance"]),
         "strength": m["strength"]}
        for m in matches
    ]
    return _record(transaction, actor,
                   result="matched" if lines else "no_match",
                   snapshot=snapshot, lines=lines)
```

- [ ] **Step 5: Run tests + migrations**

```bash
DATABASE_URL='' DJANGO_DEBUG=True .venv/bin/python manage.py makemigrations audit
DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=help_lifeplus.test_settings .venv/bin/python manage.py test mono -v 2
```
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add mono/services.py mono/matching.py audit/models.py mono/tests.py
git commit -m "feat(mono): run_bank_check — resolve flow, match, record TransactionBankCheck"
```

---

### Task 10: `CheckTransactionView` endpoint

**Files:**
- Modify: `mono/views.py` (replace the Task 6 stub)
- Test: `mono/tests.py`

**Interfaces:**
- Consumes: `run_bank_check` (Task 9).
- Produces: `POST /mono/check/savings/<pk>/` and `/mono/check/loan/<pk>/` → JSON
  `{"result": "matched|no_match|unavailable", "lines": [...], "run_at": iso, "run_by": name}`.
  Staff only. 404 if the transaction doesn't exist.

- [ ] **Step 1: Failing test**

```python
@override_settings(MONO_RECONCILIATION_ENABLED=True)
class CheckEndpointTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="ad2", email="ad2@e.com",
                                              password="p")
        self.admin.role = 2; self.admin.is_staff = True; self.admin.save()

    def _txn(self):
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        pa = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
              account_number="1", bank_name="b")
        u = User.objects.create_user(username="mm", email="mm@e.com", password="p")
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
              payment_account=pa, amount=0, status="active")
        return SavingsTransaction.objects.create(savings_plan=plan,
              transaction_type="deposit", amount=100, reference_number="SVX")

    def test_staff_only_and_returns_result(self):
        txn = self._txn()
        r = self.client.post(f"/mono/check/savings/{txn.pk}/")
        self.assertIn(r.status_code, (302, 403))       # not logged in / not staff
        self.client.force_login(self.admin)
        r = self.client.post(f"/mono/check/savings/{txn.pk}/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["result"], "unavailable")  # no linked account
        from mono.models import TransactionBankCheck
        self.assertEqual(TransactionBankCheck.objects.count(), 1)
```

- [ ] **Step 2: Run — FAIL (501).**

- [ ] **Step 3: Implement**

```python
class CheckTransactionView(AdminOnly, View):
    def post(self, request, pk, model):
        if model == "savings":
            from savings.models import SavingsTransaction as M
        else:
            from loans.models import LoanTransaction as M
        txn = get_object_or_404(M, pk=pk)
        chk = services.run_bank_check(txn, actor=request.user)
        return JsonResponse({
            "result": chk.result,
            "lines": chk.matched_lines,
            "run_at": chk.run_at.isoformat(),
            "run_by": request.user.get_full_name() or request.user.email,
        })
```

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: Commit**

```bash
git add mono/views.py mono/tests.py
git commit -m "feat(mono): CheckTransactionView JSON endpoint"
```

---

### Task 11: "Check against bank" panel on the transaction pages

**Files:**
- Modify: `templates/savings/admin/transaction_detail.html`
- Modify: `templates/loans/admin/loan_transaction_detail.html` (replace the broken Mono block ~L197–234 and its JS ~L317–364)
- Modify: `templates/loans/admin/loan_transaction_form.html` (same broken block)
- Modify: `templates/loans/admin/loan_application_detail.html` (drop the `application.user.monoaccount` block ~L208–225 — the application page has no transaction to check; leave a comment)
- Create: `templates/mono/_check_panel.html` (shared include)
- Test: `mono/tests.py`

**Interfaces:**
- Consumes: `mono:check_savings` / `mono:check_loan` (Task 10), `transaction.mono_verification` (Task 7).

- [ ] **Step 1: Failing test** — the pages must render and not reference the dead URL/attr:

```python
class TemplateTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="ad3", email="ad3@e.com",
                                              password="p")
        self.admin.role = 2; self.admin.is_staff = True; self.admin.save()
        self.client.force_login(self.admin)

    def test_loan_txn_detail_has_panel_not_dead_refs(self):
        # build a minimal LoanTransaction via loans test helpers if available;
        # otherwise skip-guard with self.skipTest if the fixture is heavy.
        from loans.tests import make_user  # reuse
        ...
        html = self.client.get(url).content.decode()
        self.assertNotIn("/api/mono/verify-transaction/", html)
        self.assertIn("Check against bank", html)
```
(If `loans.tests` helpers aren't importable, assert on `templates/loans/admin/loan_transaction_detail.html` source directly: `self.assertNotIn("/api/mono/verify-transaction/", open(path).read())`.)

- [ ] **Step 2: Run — FAIL.**

- [ ] **Step 3: `templates/mono/_check_panel.html`**

```django
{% load static %}
<div class="card" id="bank-check-panel"
     data-check-url="{% if model == 'savings' %}{% url 'mono:check_savings' transaction.pk %}{% else %}{% url 'mono:check_loan' transaction.pk %}{% endif %}"
     data-csrf="{{ csrf_token }}">
  <div class="card-header"><h5 class="mb-0">Check against bank</h5></div>
  <div class="card-body">
    {% with chk=transaction.mono_verification %}
      {% if chk %}
        <p class="mb-2">
          Last check:
          <span class="chip chip--{% if chk.result == 'matched' %}pos{% elif chk.result == 'no_match' %}warn{% else %}info{% endif %}">
            {{ chk.get_result_display }}
          </span>
          <span class="text-muted">by {{ chk.run_by.get_full_name|default:chk.run_by.email }},
            {{ chk.run_at|date:"M d, Y H:i" }}</span>
        </p>
        {% for line in chk.matched_lines %}
          <div class="border rounded p-2 mb-1small">
            <strong>₦{{ line.amount }}</strong> · {{ line.date }} ·
            <span class="text-muted">{{ line.narration }}</span>
            <span class="chip chip--{% if line.strength == 'strong' %}pos{% else %}info{% endif %}">{{ line.strength }}</span>
          </div>
        {% endfor %}
      {% else %}
        <p class="text-muted mb-2">Not checked yet.</p>
      {% endif %}
    {% endwith %}
    <button class="btn btn-sm btn-outline-primary" id="run-bank-check">Run check</button>
    <div id="bank-check-result" class="mt-2"></div>
  </div>
</div>
<script>
document.getElementById('run-bank-check').addEventListener('click', function () {
  var panel = document.getElementById('bank-check-panel');
  var out = document.getElementById('bank-check-result');
  this.disabled = true; out.textContent = 'Checking…';
  fetch(panel.dataset.checkUrl, {method: 'POST',
      headers: {'X-CSRFToken': panel.dataset.csrf}})
    .then(function (r) { return r.json(); })
    .then(function (d) {
      out.innerHTML = '<strong>' + d.result + '</strong>' +
        (d.lines && d.lines.length
          ? '<ul>' + d.lines.map(function (l) {
              return '<li>₦' + l.amount + ' · ' + l.date + ' · ' + l.narration +
                     ' (' + l.strength + ')</li>'; }).join('') + '</ul>'
          : '');
      setTimeout(function () { location.reload(); }, 800);
    })
    .catch(function () { out.textContent = 'Check failed.'; })
    .finally(function () { document.getElementById('run-bank-check').disabled = false; });
});
</script>
```

- [ ] **Step 4: Wire it in**
  - `templates/loans/admin/loan_transaction_detail.html`: delete lines ~197–234 (the `Mono Bank Verification` card) and its JS block ~317–364 (`// Mono verification` … `verify-mono` handler). In their place: `{% include 'mono/_check_panel.html' with transaction=transaction model='loan' %}`.
  - `templates/loans/admin/loan_transaction_form.html`: same replacement (`with transaction=... model='loan'`).
  - `templates/savings/admin/transaction_detail.html`: add `{% include 'mono/_check_panel.html' with transaction=transaction model='savings' %}` in the sidebar column.
  - `templates/loans/admin/loan_application_detail.html`: remove the `{% if application.user.monoaccount %}` block; replace with `{# Bank checks live on the individual loan-transaction pages, not the application. #}`.

- [ ] **Step 5: Run tests + `manage.py check`** — PASS; grep the repo for `verify-transaction` and `monoaccount` → only the removed spots.

- [ ] **Step 6: Commit**

```bash
git add templates/mono/_check_panel.html templates/savings/admin/transaction_detail.html templates/loans/admin/ mono/tests.py
git commit -m "feat(mono): 'Check against bank' panel; remove dead verify-with-mono UI"
```

---

### Task 12: Purge command, cron, docs, final sweep

**Files:**
- Create: `mono/management/__init__.py`, `mono/management/commands/__init__.py`, `mono/management/commands/mono_purge_snapshots.py`
- Modify: `render.yaml` (weekly cron), `CLAUDE.md`, `build.sh` (confirm `makemigrations mono audit` present — it is)
- Test: `mono/tests.py`

**Interfaces:**
- Produces: `manage.py mono_purge_snapshots` — for snapshots older than `MONO_RAW_RETENTION_DAYS`: clears `raw` (set to `{}`) on all; deletes non-latest snapshots per account entirely.

- [ ] **Step 1: Failing test**

```python
class PurgeCommandTests(TestCase):
    def test_purges_old_raw_and_extra_snapshots(self):
        from django.core.management import call_command
        acc = LinkedBankAccount.objects.create(label="L", purpose="savings_deposit",
              mono_account_id="m", institution_name="x", account_name="y",
              account_number_masked="z")
        old = BankStatementSnapshot.objects.create(linked_account=acc, transactions=[],
              raw={"big": "blob"}, status="ready")
        BankStatementSnapshot.objects.filter(pk=old.pk).update(
            fetched_at=timezone.now() - timedelta(days=120))
        newer = BankStatementSnapshot.objects.create(linked_account=acc, transactions=[],
              raw={"x": 1}, status="ready")
        call_command("mono_purge_snapshots")
        self.assertFalse(BankStatementSnapshot.objects.filter(pk=old.pk).exists())
        newer.refresh_from_db()
        self.assertEqual(newer.raw, {"x": 1})   # latest, recent → kept intact
```

- [ ] **Step 2: Run — FAIL.**

- [ ] **Step 3: Implement the command**

```python
from datetime import timedelta
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from mono.models import BankStatementSnapshot, LinkedBankAccount


class Command(BaseCommand):
    help = "Purge raw statement blobs and non-latest snapshots past the retention window."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=settings.MONO_RAW_RETENTION_DAYS)
        deleted = 0
        cleared = 0
        for acc in LinkedBankAccount.objects.all():
            snaps = list(acc.snapshots.order_by("-fetched_at"))
            keep = snaps[0].pk if snaps else None
            for s in snaps:
                if s.pk != keep and s.fetched_at < cutoff:
                    s.delete()
                    deleted += 1
                elif s.raw and s.fetched_at < cutoff:
                    s.raw = {}
                    s.save(update_fields=["raw"])
                    cleared += 1
        self.stdout.write(f"Deleted {deleted} old snapshots, cleared raw on {cleared}.")
```

- [ ] **Step 4: Run — PASS.**

- [ ] **Step 5: `render.yaml`** — add a weekly cron service mirroring `send-due-reminders` (which is `pip install -r requirements.txt` + `python manage.py <cmd>`), `schedule: "0 3 * * 1"`, `startCommand: python manage.py mono_purge_snapshots`, same `DATABASE_URL` (`sync: false`) env.

- [ ] **Step 6: `CLAUDE.md`** — update the `mono` bullet: "Mono Open Banking, **reconciliation only**: an admin links the co-op's receiving accounts (`LinkedBankAccount`) and the app checks pending `SavingsTransaction` / `LoanTransaction` records against a cached statement (`BankStatementSnapshot`) via `mono/matching.py::find_matches`. Advisory; behind `MONO_RECONCILIATION_ENABLED`. Not used for loan eligibility (`loans/utils.py::check_loan_eligibility` is savings-only)."

- [ ] **Step 7: Full suite + check**

```bash
DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=help_lifeplus.test_settings .venv/bin/python manage.py test 2>&1 | tail -12
DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=help_lifeplus.test_settings .venv/bin/python manage.py check
```
Expected: all green; `check` clean.

- [ ] **Step 8: Commit**

```bash
git add mono/management render.yaml CLAUDE.md mono/tests.py
git commit -m "chore(mono): retention purge command + cron; docs"
```

---

### Task 13 (optional): admin dashboard tile

**Files:**
- Modify: `accounts/views.py` (`adminDashboard` context), `templates/accounts/adminDashboard.html`
- Test: `accounts/tests.py`

- [ ] **Step 1: Failing test** — `adminDashboard` context includes `pending_unmatched_count`:

```python
def test_dashboard_counts_pending_transactions_without_bank_match(self):
    # one pending SavingsTransaction whose latest TransactionBankCheck is 'no_match'
    ...
    resp = self.client.get(reverse('members:adminDashboard'))
    self.assertEqual(resp.context['pending_unmatched_count'], 1)
```

- [ ] **Step 2–4:** add to `adminDashboard`:

```python
from django.contrib.contenttypes.models import ContentType
from mono.models import TransactionBankCheck
# count pending savings+loan txns whose most-recent check is 'no_match'
```
(Implement with a subquery on `TransactionBankCheck` ordered by `-run_at`; keep it one query per model.) Render a tile linking to the filtered transaction lists.

- [ ] **Step 5: Commit**

```bash
git add accounts/views.py templates/accounts/adminDashboard.html accounts/tests.py
git commit -m "feat(mono): admin dashboard tile — pending transactions with no bank match"
```

---

## Self-review

**Spec coverage:**
- "What it does" → Tasks 10–11 (panel + endpoint), Task 9 (matching→record). ✓
- 3 models → Task 1. ✓
- Matching rule (direction/amount/window/narration score, multi/zero/stale) → Tasks 4 (rule), 9 (window + terms), 11 (stale/multi shown in panel). ✓ *(stale-message copy lives in the panel template — verify wording during Task 11.)*
- Admin surfaces: connect/list/refresh/remove → Task 6; panel → Task 11; dashboard tile → Task 13. ✓
- URLs → Task 6. ✓
- Delete member flow / old models / `bank_statement.html` / `CSP_*` → Tasks 1, 2, 11. ✓
- Settings → Task 2; `MonoClient` → Task 5. ✓
- Purge command + cron → Task 12. ✓
- Audit labels → Task 9. ✓
- Tests: matching / client / views / templates → Tasks 4, 5, 6, 10, 11. ✓
- Four open questions → **not code**; the "VERIFY BEFORE TASK 4/5" note and this list carry them. Q1 (bank supported) and Q2 (freshness) must be answered by a human before starting; Q3 (which accounts) shapes the `LinkedBankAccount` rows created in production, not the code; Q4 (who re-auths) is operational — the `token_status` surface exists (Tasks 1, 6, 8).

**Placeholder scan:** Task 13 steps 2–4 describe the dashboard query without full code — it's marked optional and the pattern (`TransactionBankCheck` ordered by `-run_at`, one query per model) is named. Tighten to real code if Task 13 is taken.

**Type consistency:** `StatementLine` keys are fixed in Task 3 and reused verbatim in Tasks 4, 8 (serialise), 9 (`deserialize_lines`), 11 (template reads `line.amount` / `line.date` / `line.narration` / `line.strength`). `find_matches` result shape (`{"line","score","strength"}`) is consumed only in Task 9, which maps it to the stored `matched_lines` shape (adds `strength`, stringifies `date`/`amount`/`balance`) — the template reads that stored shape. Consistent.

## Execution handoff

**Plan complete and saved to `docs/superpowers/plans/2026-08-30-mono-reconciliation.md`. Two execution options:**

**1. Subagent-Driven (recommended)** — I dispatch a fresh subagent per task, review between tasks, fast iteration. Sequence: 1 → 2 → 3 → 4 → 5 → 7 → 8 → 9 → 6 → 10 → 11 → 12 → (13).

**2. Inline Execution** — Execute tasks in this session using executing-plans, batch execution with checkpoints for review.

**Prerequisite for both:** answer open questions 1 & 2 (is the co-op's bank on Mono; how fresh are its statements) — if the bank isn't supported, don't build this, remove the app instead.

**Which approach?**
