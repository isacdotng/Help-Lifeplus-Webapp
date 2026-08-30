# Mono reconciliation — V1 design

Status: **draft for review.**

This replaces the "member underwriting" direction in
`2026-08-30-mono-underwriting-v1-design.md`. Same tool (Mono), different job:
instead of pulling *members'* bank statements to assess them, an admin links the
**co-op's own receiving accounts** and the app checks whether a member's claimed
deposit / repayment actually landed — as an aid to approving pending transactions.

---

## What it does

Today an admin approves a pending `SavingsTransaction` (deposit) or `LoanTransaction`
(repayment) by eyeballing a reference number and an optional uploaded proof. There is no
check that the money actually arrived.

V1 adds: on a pending transaction's admin detail page, a **"Check against bank"** panel
that searches the relevant co-op account's recent statement (pulled from Mono, cached)
for a credit that matches the member's claim, and shows the result:

- **Match found** — the statement line(s): date, amount, narration, running balance.
- **No match** — "no matching credit found; statement current to `<timestamp>`."
- **Unavailable** — account not linked / Mono error.

The admin still clicks **Approve / Reject**. The check is advisory. The outcome
(matched line, or no-match) is saved on the transaction and written to the audit log.

Withdrawals and loan disbursements (money *out*) get the mirror check — a matching
**debit** — to confirm the payout was actually sent.

### Out of scope (V1)

- Members linking their own accounts (removed — see the underwriting spec for that).
- Any use of bank data for loan eligibility / underwriting.
- Auto-approve / auto-reject. The match is a decision aid only.
- Cash payments (no bank trace) and payments to a wrong/foreign account.
- Real-time webhooks. V1 polls + caches.
- A standalone reconciliation dashboard (unmatched credits, orphan claims) — noted as a
  fast-follow, not V1.

---

## Model

### `LinkedBankAccount` (new, `mono/models.py`)

One row per co-op receiving account.

| field | type | notes |
|---|---|---|
| `label` | `CharField` | e.g. "Ordinary savings", "Loan repayments" |
| `payment_account` | `OneToOneField(savings.PaymentAccount, null=True)` | link to the fixed account it represents, when there is one |
| `purpose` | `CharField` choices | `savings_deposit` / `savings_withdrawal` / `loan_disbursement` / `loan_repayment` — which transaction flows search this account |
| `mono_account_id` | `CharField` | returned by Mono Connect |
| `institution_name`, `account_name`, `account_number_masked` | `CharField` | from Mono `get_account`, for display |
| `is_active` | `BooleanField` | |
| `connected_by` | `FK(User, null=True)` | staff member who linked it |
| `last_refreshed_at` | `DateTimeField(null=True)` | |
| `token_status` | `CharField` choices | `ok` / `reauth_required` — set when Mono returns an auth error |

The existing `MonoAccount` (OneToOne to a member `User`) is **deleted** — nothing in V1
uses it. Migration drops it.

### `BankStatementSnapshot` (new)

| field | type | notes |
|---|---|---|
| `linked_account` | `FK(LinkedBankAccount)` | |
| `fetched_at` | `DateTimeField(auto_now_add=True)` | |
| `from_date`, `to_date` | `DateField` | period covered |
| `transactions` | `JSONField` | normalised list: `{date, type: credit|debit, amount (positive Decimal string), narration, balance, mono_ref}` |
| `raw` | `JSONField` | the raw Mono response, for debugging; purged after `MONO_RAW_RETENTION_DAYS` |
| `status` | `CharField` | `ready` / `failed`; `error` text if failed |

Only the **latest** `ready` snapshot per account is used for matching; older ones are
kept for audit and purged by a command.

### `TransactionBankCheck` (new)

One row per check run against a transaction. FK, not OneToOne — re-runs allowed.

| field | type | notes |
|---|---|---|
| `content_type` + `object_id` | generic FK | points at a `SavingsTransaction` or `LoanTransaction` |
| `snapshot` | `FK(BankStatementSnapshot)` | which statement was searched |
| `result` | `CharField` choices | `matched` / `no_match` / `unavailable` |
| `matched_lines` | `JSONField` | the statement line(s) that matched (empty for the other results) |
| `run_by` | `FK(User)` | |
| `run_at` | `DateTimeField(auto_now_add=True)` | |

Existing loan templates already reference `transaction.mono_verification`; V1 exposes
the latest `TransactionBankCheck` via a `mono_verification` property on `LoanTransaction`
and `SavingsTransaction` so those templates keep working after a small rewrite.

---

## Matching rule

`find_matches(snapshot, *, direction, amount, on_or_after, on_or_before, member) -> list[line]`

Pure function in `mono/matching.py`. No network, no DB. Fully unit-tested.

1. **Direction** — `credit` for deposits & loan repayments (money in), `debit` for
   withdrawals & disbursements (money out). Filter the snapshot's transactions to that
   type.
2. **Amount** — line amount within `MONO_MATCH_AMOUNT_TOLERANCE` of the claim
   (default `₦0.00` — exact; configurable for bank-fee deductions).
3. **Date window** — line date in `[on_or_after, on_or_before]`. Defaults:
   `transaction_date - MONO_MATCH_LOOKBACK_DAYS` (default 3) to
   `transaction_date + MONO_MATCH_LOOKAHEAD_DAYS` (default 2), to allow for the member
   claiming before/after the transfer clears.
4. **Narration score** (tie-breaker + confidence, not a hard filter) — +points for the
   narration containing, case-insensitively: the member's `reference_number`, surname,
   first name, phone-number digits, or `account_name` words. A match with a narration
   hit is `strong`; amount+date only is `weak`.
5. Return every line that passes 1–3, sorted by narration score then date proximity.
   The panel shows all of them and labels each `strong` / `weak`.

Edge cases the panel must state plainly, not hide:

- **> 1 candidate** (two members transferred the same amount the same day) — show all,
  let the admin pick; never auto-attach.
- **0 candidates but statement is stale** (`fetched_at` older than
  `MONO_SNAPSHOT_MAX_AGE_MINUTES`, default 90) — show "no match — but the statement is
  N minutes old; Refresh and retry."
- **Amount matches, date outside window** — not returned, but the "Refresh" hint tells
  the admin to widen the window (a query param) if they know the transfer is older.

---

## Admin surfaces

### Connect / manage (staff only)

Replaces the current member-facing `/mono/`.

- `GET  /mono/accounts/` — list `LinkedBankAccount`s: label, bank, masked number, last
  refreshed, `token_status`. "Connect an account", "Refresh", "Reauthorise", "Remove".
- `GET/POST /mono/accounts/connect/` — the Mono Connect widget; on success stores a
  `LinkedBankAccount` (`connected_by = request.user`).
- `POST /mono/accounts/<pk>/refresh/` — pull a fresh `BankStatementSnapshot`
  (respects `MONO_SNAPSHOT_MAX_AGE_MINUTES`; `?force=1` overrides).
- `POST /mono/accounts/<pk>/remove/` — deactivate + delete snapshots.

All under `UserPassesTestMixin` (staff), mirroring the `loans` admin views. The admin
nav's existing "Mono Connect" item points here.

### On the pending-transaction detail pages

`templates/savings/admin/transaction_detail.html`,
`templates/loans/admin/loan_transaction_detail.html`,
`templates/loans/admin/loan_transaction_form.html`:

- A **"Check against bank"** panel. Button → `POST /mono/check/<model>/<pk>/`, which:
  picks the `LinkedBankAccount` whose `purpose` matches this transaction flow, ensures a
  fresh-enough snapshot (auto-refresh if stale), runs `find_matches`, writes a
  `TransactionBankCheck`, returns the result as JSON.
- Panel renders: matched line(s) with `strong`/`weak` labels, or the no-match / stale /
  unavailable message. Shows who last ran it and when.
- **Fix** the existing broken bits while here: the templates POST to a non-existent
  `/api/mono/verify-transaction/` and read a non-existent `mono_verification` — both
  now real (`/mono/check/...` and the `mono_verification` property).
- The panel is **read-only advisory**; the existing Approve / Reject controls are
  unchanged. If the co-op wants, a soft nudge: "No bank match found — approve anyway?"
  confirm dialog on Approve when the latest check is `no_match`.

### Dashboard (optional, small)

One tile on `adminDashboard`: "Pending transactions with no bank match: N" linking to
the savings/loan transaction lists filtered to `status=pending` + latest check
`no_match`.

---

## URLs (final)

```
mono/accounts/                       LinkedAccountListView       mono:accounts
mono/accounts/connect/               ConnectAccountView          mono:connect
mono/accounts/<pk>/refresh/          RefreshSnapshotView         mono:refresh        (POST)
mono/accounts/<pk>/reauth/           ReauthView                  mono:reauth
mono/accounts/<pk>/remove/           RemoveAccountView           mono:remove         (POST)
mono/check/savings/<pk>/             CheckTransactionView        mono:check_savings  (POST)
mono/check/loan/<pk>/                CheckTransactionView        mono:check_loan     (POST)
```

Delete: the member `MonoConnectView` / `MonoAuthView` connect flow, the commented-out
`BankStatementView` and `statement/` URL, `MonoAccount`, `BankStatement`,
`bank_statement.html`, and the overlapping `MonoAPI` / `MonoStatementAPI` classes
(replaced by a single `MonoClient`).

---

## Settings

All `config(...)` with defaults:

- `MONO_RECONCILIATION_ENABLED` (bool, default `False`) — feature flag
- `MONO_API_VERSION` — **[open question 1]**
- `MONO_STATEMENT_PERIOD` (`1month`) — reconciliation only needs recent history
- `MONO_SNAPSHOT_MAX_AGE_MINUTES` (90)
- `MONO_MATCH_AMOUNT_TOLERANCE` (`0.00`)
- `MONO_MATCH_LOOKBACK_DAYS` (3), `MONO_MATCH_LOOKAHEAD_DAYS` (2)
- `MONO_RAW_RETENTION_DAYS` (90)

`MonoClient` (`mono/client.py`): one class, 30s timeout, one retry on 429/5xx, raises
`MonoAPIError(status, code, message)` — never leaks `str(exc)` to a response. Response
bodies at DEBUG only, account numbers redacted.

`CSP_*` in settings is inert (`django-csp` not installed) — delete that block; a real
CSP is a separate task.

Management command: `mono_purge_snapshots` — clears `raw` past
`MONO_RAW_RETENTION_DAYS`, deletes non-latest snapshots older than that. Weekly cron in
`render.yaml` or manual.

Audit (via `audit.services.log_action`): `bank_account_linked`, `bank_account_removed`,
`bank_statement_refreshed`, `transaction_bank_checked`. Add the labels to
`AuditLog.ACTION_CHOICES`.

---

## Testing

- **`mono/matching.py`** — fixture-driven: exact amount match, tolerance match, date
  in/out of window, credit vs debit direction, narration scoring (`strong`/`weak`),
  multiple candidates, zero candidates, empty snapshot. Aim for full branch coverage.
- **`MonoClient`** — mocked `requests`: success, 400, 429-then-200, timeout, malformed
  body; assert `MonoAPIError`, assert no secret / no raw body in the exception.
- **Views** — connect success writes a `LinkedBankAccount`; refresh respects max-age and
  `?force`; check endpoint writes a `TransactionBankCheck` with the right `result`;
  staff-only enforcement on every view.
- **Templates** — the transaction detail pages render the panel and no longer reference
  the dead URL/attr.

---

## Four open questions (confirm before build)

1. **Is the co-op's bank supported by Mono Connect?** Check Mono's institution list for
   the bank(s) behind the `PaymentAccount` rows. If not supported, this feature can't
   work and Mono should just be removed.
2. **How fresh are Mono statements for that bank** — minutes, a few hours, or next-day?
   - Minutes/hours → V1 helps same-day approvals as designed.
   - Next-day only → it becomes catch-up reconciliation, not live verification; still
     useful but the panel copy and expectations change.
3. **Which accounts get linked?** The two savings `PaymentAccount`s plus whatever
   account loan disbursements/repayments run through — confirm the full list and each
   one's `purpose`.
4. **Who owns re-authorising** a connection when its Mono token expires
   (`token_status = reauth_required`)? Needs a named role; the dashboard/list surfaces
   the state but someone has to act on it.

---

## Effort shape (size, not estimate)

`MonoClient` + errors (S) · `mono/matching.py` + tests (M — the real work, but simpler
than income analysis) · models + migration incl. dropping `MonoAccount` (S) · connect /
list / refresh / remove views + one template (S) · "Check against bank" panel on 3
transaction templates + the check endpoint (M) · audit labels + purge command (S) ·
delete the dead member flow and old util classes (S) · optional dashboard tile (XS) ·
test suite (M).
