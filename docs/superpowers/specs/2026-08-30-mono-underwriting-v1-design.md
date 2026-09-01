# Mono bank-statement integration — V1 design

Status: **SUPERSEDED (2026-08-30)** by
[`2026-08-30-mono-reconciliation-v1-design.md`](./2026-08-30-mono-reconciliation-v1-design.md).

The direction changed: rather than members linking their own accounts so the co-op can
assess them for loans (this doc), an admin links the co-op's own receiving accounts to
verify that claimed deposits/repayments actually landed. Kept for reference — the
current-state review, the `MonoClient` design, and the analysis-engine bug list are
still accurate and partly reused by the reconciliation spec. Do not implement from this
document.

---

Author context: written after a full review of the existing `mono/` app
(urls, views, `utils.py`, models, templates) and its integration points
(`loans/utils.py::check_loan_eligibility`, the admin loan-review templates,
`help_lifeplus/settings.py` CSP block). See "Current state" below.

---

## Current state (what exists today)

- `mono:mono_connect` (`GET /mono/`) renders a page that launches the Mono Connect
  JS widget. `mono:connect_callback` (`POST /mono/auth/`) exchanges the widget's
  `code` for an `account_id` and stores a `MonoAccount`. This is the only working path.
- `BankStatementView` and `path('statement/', ...)` are **commented out**.
- `MonoStatementAPI` / `MonoAPI` (`mono/utils.py`), the `BankStatement` model, and
  `templates/mono/bank_statement.html` are **unreachable dead code**.
- `loans/utils.py::check_loan_eligibility` is **entirely savings-based** and does not
  touch Mono, despite CLAUDE.md describing Mono as "used for loan-eligibility checks".
- `templates/loans/admin/loan_transaction_detail.html` / `loan_transaction_form.html`
  have a "Verify with Mono" button that POSTs to `/api/mono/verify-transaction/`
  (**no such route**) and reads `transaction.mono_verification` (**no such model**).
  They also use `user.mono_account` (wrong; the reverse accessor is `user.monoaccount`).
- `analyze_statement` has correctness problems: averages the per-transaction running
  balance instead of a time-weighted balance; detects income by English keyword match
  only; reports mean payment amount as "monthly income".
- `mono/tests.py` has one `SimpleTestCase` covering the `analyze_statement` happy path.
- The `CSP_*` settings for Mono are inert — `django-csp` is not in `MIDDLEWARE` or
  `requirements.txt`.

---

## 1. Goal & scope

**Goal:** turn the half-built Mono app into a working loan-underwriting aid — members
link a bank account, the app pulls and analyses their statement, and that analysis is
surfaced to admins during loan review and used as one input to eligibility.

### In scope (V1)

- Member bank-account linking (exists) + a real "connected" state, refresh, and unlink.
- Statement retrieval, storage, and history per member.
- A statement-analysis engine with corrected maths and Nigeria-aware income detection.
- An **advisory** affordability criterion added to `check_loan_eligibility`
  (not a hard blocker — see §7).
- Admin surfaces: analysis panel in loan-application review; a "Bank Data" admin
  section; admin-dashboard widgets; disbursement/repayment verification against the
  statement.
- Audit-log entries and CSV export for all of it.
- Feature-flagged so it can ship dark.

### Out of scope (V1) — V2 candidates

- Real-time balance polling / webhooks / reconnect automation.
- Automatic hard rejection based on Mono data.
- Multiple linked accounts per member (V1 = one).
- Income verification for anything other than loans.
- Rendering Mono's own statement PDF (we render our own transaction table).
- A pull on member application-submit (D2 — the pull happens at admin review time).
- Enabling a real Content-Security-Policy (D12 — separate hardening task).
- API-budget alerting (D15 — V1 shows a month-to-date count only).

---

## 2. Key decisions

Reviewed and confirmed 2026-08-30. Rows are grouped by who owns the call.

### 2a. Confirmed — engineering defaults

| #  | Decision | Value |
|----|----------|-------|
| D1 | Mono result is **advisory** — shown to admins and logged; does not auto-reject. The three savings rules stay authoritative. | Advisory |
| D2 | **Pull the statement when an admin opens the loan-application review page** (not on member submission), cached per D4. Mono is not in the member's submit path. A manual "Refresh" button forces a re-pull. Rationale: defers the paid API call to applications actually being reviewed; removes a 30s external dependency from submit. | Pull on review-open + manual refresh |
| D3 | Statement period. | `6 months` |
| D4 | Cache window — do not re-pull within N days unless forced. | `7 days` |
| D7 | Feature flag. | `MONO_UNDERWRITING_ENABLED` (default `False`) |
| D8 | `BankStatement.user` OneToOne → **ForeignKey** (statement history). | FK |
| D9 | `MonoVerification` attaches to `LoanTransaction` as **FK history** (re-runs allowed); templates read `.mono_verification.latest()`. Confirms a disbursement/repayment appears in the statement. | FK per transaction |
| D10 | `check_loan_eligibility` returns **two separate lists**: `blocking_criteria` (the three savings rules — these decide `decision`) and `advisory_criteria` (bank affordability). The advisory result never enters `failed_criteria` / `failed_count`. The review UI shows them in separate sections. | Separate buckets |
| D12 | **Remove the dead `CSP_*` block** from `settings.py`. Do **not** add `django-csp` in this spec — enabling CSP requires auditing every external resource and inline script across ~50 templates and is its own hardening task. | CSP is out of scope; noted as a separate task |
| D14 | The bank check applies to **new submissions only**. Applications already `under_review` when the flag is enabled get it only when an admin clicks Refresh. | New submissions only |
| D15 | If Mono is unavailable, nothing blocks: `advisory_criteria` shows `unavailable` and the review queue is unaffected (follows D1). Add a monthly API-call count on the health panel; alerting is V2. | Fail-open |

### 2b. Needs client / credit-team / legal sign-off before implementation

| #  | Decision | Proposed default | Owner |
|----|----------|------------------|-------|
| D5 | Raw statement JSON retention. NDPR leans toward minimisation; a defensible alternative is to purge raw JSON 30–90 days after the loan decision and keep only the `StatementAnalysis` summary for the loan lifetime. | 12 months (placeholder) | Client + data-protection |
| D6 | Affordability thresholds. `1.5×` monthly-repayment income coverage is lenient (many lenders use 2–3× or a debt-service-to-income ceiling < 40%); the `₦10,000` average-balance floor is a placeholder. Also: replace "≤ 2 risk flags" with a **severity-weighted score** so `SHORT_HISTORY` ≠ `HIGH_DEBT_SERVICE`. Ship as `settings` defaults labelled "placeholder — set by credit team"; calibrate during the pilot (§15 step 2). | income ≥ 1.5× repayment; avg balance ≥ max(₦10,000, 25% of repayment); weighted risk score ≤ threshold | Credit team |
| D11 | Mono API version + endpoints + response shapes. The existing code's 3-shape guessing means nobody has pinned the live contract. Confirm against the Mono dashboard/docs before building. | `v2` (`/v2/accounts/auth`, `/v2/accounts/{id}/statement`) — assumed | Whoever holds Mono access |
| D13 | **Member consent.** Capture explicit consent at connect time ("I authorise {site} to retrieve my bank statement for loan assessment") and store a consent record (text version + timestamp). Likely an NDPR requirement, not optional. | Consent checkbox on the connect screen; `MonoConsent` record | Client + legal |

---

## 3. Architecture

```
Member --Connect widget--> MonoConnectView / MonoAuthView --> MonoAccount
                                                                 |
Loan application submitted --> hook --> StatementService.refresh(member)
                                             |  (7-day cache, feature flag)
                                             v
                              MonoClient.get_statement() --> Mono API
                                             |
                                             v
                   BankStatement (raw JSON) + StatementAnalysis (summary)
                                             |
           +---------------------------------+---------------------------------+
           v                                 v                                 v
 check_loan_eligibility()      admin application-review panel        Bank Data admin section
 (advisory criterion)          (numbers + flags + override)          (lists, detail, export)
```

New / changed modules, all inside `mono/`:

- `mono/client.py` — `MonoClient`, a thin HTTP wrapper (replaces the two overlapping
  classes in `utils.py`).
- `mono/analysis.py` — the analysis engine (pure functions, heavily unit-tested).
- `mono/services.py` — `link_account`, `refresh_statement`, `analyse`,
  `verify_transaction`, `assess_affordability`.
- `mono/models.py` — see §4.
- `mono/admin_views.py` + `mono/urls.py` — the admin section.
- `loans/utils.py::check_loan_eligibility` — one new criterion block.

---

## 4. Data model

### `MonoAccount` (modify)

- Keep `user` OneToOne, `account_id`, `is_active`, timestamps.
- Add: `institution_name`, `account_name`, `account_number_masked`, `currency`,
  `last_refreshed_at` (nullable), `connect_reference` (value passed to the widget,
  for callback matching).
- Drop the redundant `unique_together`.
- Link / unlink go through `services`, never a raw `.delete()`.

### `BankStatement` (modify)

- `user` OneToOne -> **ForeignKey** (`related_name="bank_statements"`).
- Keep `mono_account`, `period`, `statement_data` (raw JSON), `generated_at`.
- Add: `status` (`pending` / `ready` / `failed`), `error_message`,
  `transaction_count`, `from_date`, `to_date`, `purged_at` (set when raw JSON is
  deleted but the summary is retained).

### `StatementAnalysis` (new — OneToOne with `BankStatement`)

- `total_credits`, `total_debits`, `time_weighted_average_balance`, `closing_balance`,
  `min_balance`, `min_balance_date`
- `estimated_monthly_income`, `income_confidence` (`high` / `medium` / `low`),
  `income_source` (`narration` / `recurring_credit` / `mixed`)
- `recurring_expenses` (JSON list: label, amount, count)
- `existing_loan_repayment_estimate`
- `risk_flags` (JSON list of `{code, severity, weight, detail}`), `risk_score` (int — D6)
- `analysed_at`, `engine_version`

### `MonoVerification` (new — FK to `LoanTransaction`, `related_name="mono_verification"`)

Matches the existing template reference.

- `is_verified` (bool, nullable = not run), `matched_amount`, `matched_date`,
  `run_by` (FK User), `run_at`, `notes`, `raw_match` (JSON — matched line(s) only).

### `AffordabilityAssessment` (new — FK to `LoanApplication`)

- `analysis` (FK to the `StatementAnalysis` used), `passed` (bool),
  `criteria` (JSON: per-check pass/fail + numbers), `assessed_at`
- `admin_decision` (`follow` / `override_approve` / `override_reject` / null),
  `admin_reason`, `decided_by`, `decided_at`

### `MonoConsent` (new — FK to User) — see D13

- `user` (FK), `granted_at`, `consent_text_version` (the exact wording shown),
  `ip_address`, `revoked_at` (nullable).
- Written when the member ticks the consent box on the connect screen; a `MonoAccount`
  cannot be created without a current (non-revoked) `MonoConsent`. Revoking consent
  unlinks the account and purges raw statement data (§12).

Migrations: generated per repo convention (`makemigrations mono loans`) — `build.sh`
already lists both apps.

---

## 5. External API layer (`mono/client.py`)

- One class `MonoClient(secret_key=settings.MONO_SECRET_KEY)`.
- Methods: `exchange_code(code) -> account_id`, `get_account(account_id) -> dict`,
  `get_statement(account_id, period) -> dict`.
- Pinned to a **single Mono API version** (D11); drop the 3-shape response guessing
  in the current `MonoAuthView`.
- Every call: 30s timeout; one retry on 429/5xx with backoff; structured logging;
  raises `MonoAPIError(status, code, message)`. Callers never see raw `requests`
  exceptions and never leak `str(exc)` to clients.
- Response bodies logged at DEBUG only; PII (account numbers, narrations) redacted.

---

## 6. Analysis engine (`mono/analysis.py`)

Pure function `analyse(statement_json, *, engine_version) -> analysis_dict`. Fixes the
current bugs:

- **Time-weighted average balance** — carry each day's closing balance forward across
  days with no transactions; average over calendar days in range, not over transaction
  count.
- **Signed amounts** — normalise: `type` is the source of truth, take `abs(amount)`.
- **Income detection (Nigeria-aware)** — three signals combined into
  `estimated_monthly_income` + `income_confidence`:
  1. Narration keywords — expanded (`salary`, `sal`, `payroll`, `wages`, `stipend`,
     `remuneration`, `emolument`, employer-name patterns) + `settings.MONO_INCOME_KEYWORDS`
     extension point.
  2. **Recurring similar-amount credits** — credits within ±10% of each other landing
     roughly monthly (25–35 day gaps) -> treated as income even without a keyword.
  3. Largest regular credit cluster as fallback (`low` confidence).
  Monthly figure = total identified income / number of months in range
  (not / number of payments).
- **Recurring expenses** — cluster debits by narration stem + amount; label
  rent / utility / subscription / loan where detectable.
- **Existing loan repayments** — debits matching loan / repayment / BNPL narration
  patterns -> `existing_loan_repayment_estimate` (monthly).
- **Risk flags** (`code`, `severity`): `SHORT_HISTORY` (<90 days data),
  `IRREGULAR_INCOME`, `LOW_MIN_BALANCE`, `FREQUENT_REVERSALS`,
  `HIGH_DEBT_SERVICE` (existing repayments > 40% of income),
  `DORMANT` (no activity 30+ days), `OVERDRAWN_DAYS`.
- **Risk score** (D6): each flag has a weight (`settings` map, credit team owns the
  values); the analysis emits `risk_score = sum(weights of raised flags)`. The
  affordability check compares it to `MONO_RISK_SCORE_MAX` rather than counting flags,
  so `SHORT_HISTORY` and `HIGH_DEBT_SERVICE` don't weigh the same.
- Deterministic; no network, no DB — 100% unit-testable with fixture statements.

---

## 7. Eligibility integration (`loans/utils.py`)

`check_loan_eligibility(member, loan_amount, *, loan_monthly_repayment=None)` keeps the
three savings rules exactly as they are and adds a **separate advisory section** (D10),
populated only when `settings.MONO_UNDERWRITING_ENABLED` and the member has a `ready`
`StatementAnalysis` no older than the cache window.

The return value gains two keys and the existing shape is otherwise unchanged:

```
{
    "decision": "approved" | "rejected",          # decided ONLY by blocking_criteria
    "blocking_criteria": {                          # the three savings rules (unchanged)
        "membership_duration": {...},
        "recent_savings": {...},
        "savings_balance": {...},
    },
    "failed_criteria": [...],                       # from blocking_criteria only
    "failed_count": N,                              # from blocking_criteria only
    "passed_criteria": [...],
    "total_criteria": 3,

    "advisory_criteria": {                          # NEW — never affects `decision`
        "bank_affordability": {
            "status": "passed" | "failed" | "unavailable",
            "message": "...",
            "detail": { monthly_income, required_income, average_balance,
                        required_balance, risk_score, risk_score_threshold }
        }
    }
}
```

- `advisory_criteria` is omitted entirely when the flag is off, so existing callers and
  templates that don't know about it are unaffected.
- `unavailable` (no linked account / stale / API failed) is neutral (D1, D15) — the
  admin sees it and knows to chase a connection.
- `failed` in the advisory section is shown prominently in a distinct "Bank affordability
  (advisory)" block in the review UI but never enters `failed_criteria` / `failed_count`.
- An `AffordabilityAssessment` row is written each time the advisory section runs for an
  application, capturing the numbers and which `StatementAnalysis` was used.

---

## 8. Member-facing flow

- `/mono/` (`MonoConnectView`) — no account: a **consent checkbox** (D13) + the Connect
  button. The Connect button is disabled until consent is ticked; ticking it writes a
  `MonoConsent` row. Linked: a **connected card** — bank, masked number, last refreshed,
  "Refresh" and "Unlink" buttons. (Fixes today's "success just shows the button again".)
- `MonoAuthView` — refuses if there is no current `MonoConsent`; `update_or_create`
  (atomic); validate `connect_reference` against the session; store institution/account
  metadata from `get_account`; return a clean JSON error (`code` + friendly `message`);
  never `str(exc)`.
- **No statement pull on loan-application submit** (D2). Mono is not on the member's
  submit path. The statement is pulled when an admin opens the review page (§9.1),
  subject to the D4 cache.
- Member dashboard: a small "Bank account: connected / not connected" line linking to
  `/mono/`.

---

## 9. Admin-facing surfaces

### 9.1 Loan application review (`templates/loans/admin/loan_application_detail.html`)

New **"Bank statement analysis"** panel. On page load, if the member has a linked
account and no `ready` `StatementAnalysis` within the D4 cache window, the view triggers
`refresh_statement` (D2) before rendering; a stale/failed state shows an inline error
with the "Refresh" button.

- Connection status; "Refresh statement" button (forces a re-pull, period selector).
- Income (est. monthly + confidence + source), time-weighted average balance,
  min balance & date, total credits/debits over period.
- Recurring expenses list; existing loan-repayment estimate.
- Risk flags as severity-coloured chips.
- Affordability verdict (pass/fail per threshold, with the numbers) + **admin decision
  control**: Follow / Override-approve / Override-reject; reason required; writes
  `AffordabilityAssessment.admin_decision` + an audit entry.
- "View full statement" -> raw transaction table.

### 9.2 Disbursement / repayment verification

`loan_transaction_detail.html`, `loan_transaction_form.html`:

- Rebuild the existing **"Verify with Mono"** button against a real endpoint (§13).
  Runs `services.verify_transaction(txn)` — uses the cached statement, finds a matching
  credit (disbursement) or debit (repayment) by amount ±tolerance and date window,
  writes `MonoVerification`.
- Show a badge (Verified / Not found / Not run), matched amount/date, who ran it, when.
- Fix `user.mono_account` -> `user.monoaccount` in these templates.

### 9.3 Admin dashboard widgets (`accounts.views.adminDashboard`)

- **Bank connections**: linked X / Y members; Z stale (>90 days).
- **Applications awaiting bank review** (linked account, no `ready` analysis, or
  analysis failed).
- **Verifications outstanding** (pending disbursements with a linked account and no
  `MonoVerification`).
- Recent Mono API failures (24h) — count, link to detail.

### 9.4 "Bank Data" admin section (new nav item under a "Verification" group)

Three list pages, each a `ListView` + `CSVExportMixin` + filters, matching the existing
admin-list pattern:

- **Connections** — member, bank, status, last refreshed; row action: refresh / unlink.
- **Statements** — member, period, date range, status, txn count; open -> analysis +
  raw table.
- **Verifications** — transaction, result, run by, date.

URLs namespaced `mono:`. Staff-only via `UserPassesTestMixin` (mirror the `loans`
admin views).

### 9.5 Reporting

- Portfolio report (CSV): for approved/active loans with an analysis — loan amount,
  monthly repayment, Mono monthly income, income multiple, average balance, flag count,
  admin decision. For risk review.

---

## 10. Audit events (via the existing `audit` app)

Log through `audit.services.log_action`: `mono_account_linked`,
`mono_account_unlinked`, `mono_statement_pulled`, `mono_statement_failed`,
`mono_transaction_verified`, `mono_affordability_assessed`,
`mono_affordability_overridden`. Add the display labels to `AuditLog.ACTION_CHOICES` in
a `loans` / `audit`-owned migration.

---

## 11. Config & health

`settings.py` additions (all `config(...)` with defaults):

- `MONO_UNDERWRITING_ENABLED` (bool, default `False`) — D7
- `MONO_API_VERSION` (`v2`) — D11, verify before build
- `MONO_STATEMENT_PERIOD` (`6months`) — D3
- `MONO_STATEMENT_CACHE_DAYS` (7) — D4
- `MONO_RAW_RETENTION_DAYS` (365) — D5, **placeholder**, client to set
- Affordability (D6, **placeholders**, credit team to set):
  `MONO_INCOME_MULTIPLE` (1.5), `MONO_MIN_AVG_BALANCE` (10000),
  `MONO_RISK_SCORE_MAX` (weighted score ceiling), and a `risk weights` map
- `MONO_INCOME_KEYWORDS` (comma list, appended to built-ins)
- `MONO_CONSENT_TEXT_VERSION` (string) — D13, bumped when the consent wording changes

**CSP:** out of scope (D12). This spec **removes** the inert `CSP_*` block from
`settings.py`. Enabling a real Content-Security-Policy is a separate hardening task —
it requires cataloguing every external script/style/font/image the app loads (jsDelivr,
unpkg, code.jquery.com, Paystack, Monnify, Mono, Google Fonts) plus every inline block
across ~50 templates, then testing every page. Not a Mono concern.

**Health panel** (in the Bank Data section): keys present?, last successful call,
24h error rate, **month-to-date API call count** (D15), "Test connection" button.

**Management commands:**

- `mono_purge_statements` — nulls `statement_data` past `MONO_RAW_RETENTION_DAYS`, sets
  `purged_at`. Add to a weekly cron in `render.yaml` or document as manual.
- `mono_refresh_stale` — optional; refresh connections older than N days for members
  with open applications.

---

## 12. Security & privacy

- **Consent (D13):** no `MonoAccount` is created without a current `MonoConsent`. The
  connect screen shows the consent wording (versioned via `MONO_CONSENT_TEXT_VERSION`)
  and records grant time + IP. Members can revoke from `/mono/`; revoke → unlink →
  purge raw statement data.
- Bank statements are sensitive PII. Access limited to staff; never exposed in
  member-facing pages beyond the member's own connection status.
- Raw JSON redacted in logs; purged on schedule (D5 — retention TBC by client).
- `MonoVerification.raw_match` stores only the matched line(s), not the whole statement.
- Unlink / consent-revoke deletes the member's `MonoAccount` and `BankStatement` raw
  data.
- The Connect callback validates `connect_reference` against the server-side session to
  prevent code replay from another user.

---

## 13. URLs (final)

```
mono/                         MonoConnectView            mono:connect            (member)
mono/auth/                    MonoAuthView               mono:connect_callback   (member, POST)
mono/refresh/                 RefreshStatementView       mono:refresh            (member, POST)
mono/unlink/                  UnlinkView                 mono:unlink             (member, POST)

mono/admin/connections/       ConnectionListView         mono:admin_connections
mono/admin/statements/        StatementListView          mono:admin_statements
mono/admin/statements/<pk>/   StatementDetailView        mono:admin_statement_detail
mono/admin/verifications/     VerificationListView       mono:admin_verifications
mono/admin/pull/<user_pk>/    AdminPullStatementView     mono:admin_pull          (POST)
mono/admin/verify/<txn_pk>/   AdminVerifyTransactionView mono:admin_verify        (POST)
mono/admin/health/            HealthView                 mono:admin_health
mono/admin/report.csv         PortfolioReportView        mono:admin_report
```

`mono:admin_verify` replaces the dead `/api/mono/verify-transaction/` the templates
currently call. Delete the `# path('statement/', ...)` comment and the commented-out
`BankStatementView`.

---

## 14. Testing

- **`mono/analysis.py`**: fixture-driven unit tests — time-weighted balance, signed
  amounts, keyword income, recurring-credit income, monthly-vs-per-payment, each risk
  flag, short-history / empty statement.
- **`MonoClient`**: mocked `requests` — success, 400, 429-then-200 retry, timeout,
  malformed body; assert `MonoAPIError` and no leak.
- **Services**: `refresh_statement` cache hit / miss / forced; `verify_transaction`
  match / no-match / tolerance; `assess_affordability` pass / fail / unavailable.
- **Views**: connect callback (no consent → refused, valid/invalid reference, duplicate
  link), refresh, unlink, consent-revoke → purge, admin pull/verify permission checks,
  admin list pages render + export.
- **Eligibility**: `check_loan_eligibility` with flag off (return shape byte-identical
  to today, no `advisory_criteria` key); flag on + advisory passing / failing /
  unavailable; assert `decision`, `failed_count` and `failed_criteria` are unaffected
  by the advisory result.
- Target: the analysis engine at ~full branch coverage; everything else happy-path +
  key error paths. Consistent with the repo's current suite.

---

## 15. Rollout

0. Client/legal sign-off on D5, D6, D11, D13 (§2b) before implementation starts.
1. Ship behind `MONO_UNDERWRITING_ENABLED=False`. Models, admin section, and the member
   connect+consent flow are live; the advisory eligibility section and review-time pull
   are dark.
2. Link a few pilot members, pull statements via the admin review page, eyeball the
   analysis vs. reality, tune thresholds/keywords/risk-weights in settings.
3. Enable the flag in staging; run a batch of past applications through
   `assess_affordability` (read-only) and compare to actual outcomes.
4. Enable in production as **advisory** (D1). New submissions only (D14); existing
   applications get the check when an admin clicks Refresh. Revisit hard-gating in V2
   once there is a track record.

---

## 16. Effort shape (size, not estimate)

Models + migrations incl. `MonoConsent` (S) · `MonoClient` + error handling (S) ·
analysis engine + tests (M — the real work) · services + eligibility advisory section
(S) · member connect/consent/refresh/unlink UI (S) · application-review panel with
review-time pull (M) · verification rebuild (S) · Bank Data admin section: 3 lists + 2
detail + report + health (M) · dashboard widgets (S) · audit labels + retention command
(S) · remove dead `CSP_*` block (XS) · test suite (M).
