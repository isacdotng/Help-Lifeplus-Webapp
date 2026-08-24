# Audit Trail for Financial Actions — Design

Date: 2026-08-24
Status: Approved for implementation

## Problem

Individual rows in `savings`, `loans`, and `members` already carry
`approved_by`/`approval_date`/`verified_by` fields, but there is no
centralized "who did what, when" ledger across the app. Standard
expectation for cooperative-society admin tooling; needed for dispute
resolution and audit/compliance.

## Scope

Financial approval events only (not general CRUD, not auth events):

1. Savings transaction (deposit/withdrawal) approved or rejected
2. Loan transaction (disbursement/repayment) approved or rejected
3. Loan application approved or rejected
4. Guarantor verified
5. Membership application approved or rejected
6. Payment verification (folded into the membership-approval log entry's
   description, not a separate row)

Out of scope for this pass: admin/member login events, general model
CRUD outside the above, a detail view for individual log entries (each
row is already a complete atomic fact — actor, action, target,
timestamp, description).

## Architecture

New `audit` app, added to `INSTALLED_APPS`.

### Model: `audit.models.AuditLog`

| field | type | notes |
|---|---|---|
| `actor` | FK → `settings.AUTH_USER_MODEL`, `null=True`, `on_delete=SET_NULL` | the admin who performed the action |
| `action` | `CharField` with `choices` | e.g. `savings_transaction_approved`, `savings_transaction_rejected`, `loan_transaction_approved`, `loan_transaction_rejected`, `loan_application_approved`, `loan_application_rejected`, `guarantor_verified`, `membership_application_approved`, `membership_application_rejected` |
| `content_type` | FK → `django.contrib.contenttypes.ContentType`, nullable | generic target reference |
| `object_id` | `PositiveIntegerField`, nullable | generic target reference |
| `target` | `GenericForeignKey('content_type', 'object_id')` | |
| `target_repr` | `CharField` | frozen `str(target)` snapshot at log time, so the entry stays readable if the target row is later deleted |
| `description` | `TextField`, blank | free-text context, e.g. amount, notes, payment verification summary |
| `timestamp` | `DateTimeField(auto_now_add=True)` | |

`Meta.ordering = ['-timestamp']`.

### Helper: `audit.services.log_action`

```python
def log_action(actor, action, target, description=''):
    AuditLog.objects.create(
        actor=actor,
        action=action,
        content_type=ContentType.objects.get_for_model(target),
        object_id=target.pk,
        target_repr=str(target),
        description=description,
    )
```

### Helper: `audit.services.log_status_transition`

For the three call sites where status is just one field on a generic
edit form (savings/loan transaction update, loan application update),
the view doesn't know the *previous* status by the time `form_valid`
runs — Django's `ModelForm._post_clean()` mutates the bound instance
with cleaned data before `save()`. Each of those three views fetches
the previous status from the DB before calling `form.save()`
(mirroring the `previous_status` pattern already used inside
`SavingsTransaction.save()`), then calls a shared guard:

```python
def log_status_transition(actor, previous_status, obj, *, approved_action, rejected_action, description=''):
    """No-ops unless obj.status just transitioned into approved/rejected."""
    if obj.status == previous_status:
        return
    if obj.status == 'approved':
        log_action(actor, approved_action, obj, description)
    elif obj.status == 'rejected':
        log_action(actor, rejected_action, obj, description)
```

### Instrumented call sites

1. `savings/views.py::AdminTransactionUpdateView.form_valid` — capture
   previous status, call `log_status_transition` after save.
2. `loans/views.py::AdminLoanTransactionUpdateView.form_valid` — same
   pattern.
3. `loans/views.py::AdminLoanApplicationUpdateView.form_valid` — same
   pattern.
4. `loans/views.py::VerifyGuarantorView.post` — single `log_action`
   call in the `if not guarantor.has_verified:` branch (always
   "verified", no reject path on this model).
5. `members/views.py::review_application` — one `log_action` call in
   the `action == 'approve'` branch, one in the `action == 'reject'`
   branch. The approve branch's call includes a `description`
   summarizing which `PaymentVerification` rows were verified in the
   same request (e.g. `"2 payment(s) verified: REGISTRATION, WELFARE"`).

### Admin dashboard / navigation

- `templates/includes/admin_nav.html`: one new sidebar item, "Audit
  Log", linking to `audit:admin_audit_log_list`.
- `audit/views.py::AdminAuditLogListView` (staff-only, same
  `AdminRequiredMixin`/`UserPassesTestMixin` pattern used elsewhere),
  filterable by `action` and by date range, paginated.
  `templates/audit/admin/audit_log_list.html`.
- `accounts/views.py::adminDashboard` gains
  `recent_activity = AuditLog.objects.select_related('actor')[:8]` in
  context; `templates/accounts/adminDashboard.html` gains a new
  "Recent Activity" card (no existing activity feed there today).

## Testing plan

- `audit/tests.py`:
  - `AuditLog` model + `log_action`/`log_status_transition` helper
    unit tests (including the no-op case when status doesn't change).
  - `AdminAuditLogListView` access-control test (non-staff gets
    redirected/denied) and filter test.
- One integration test per call site, added to the owning app's
  existing `tests.py` (next to `VerifyGuarantorViewTests` in
  `loans/tests.py`, etc.): hit the real admin endpoint as a staff
  user, assert an `AuditLog` row now exists with the expected
  `actor`/`action`/`target_repr`.
- Requires a working local venv (`decouple` isn't on system Python) —
  set one up from `requirements.txt` before running `manage.py test`.

## Non-goals / explicitly deferred

- Signals-based capture (rejected — can't see `request.user` without
  extra plumbing; see prior discussion in conversation).
- A detail view per audit log entry.
- Reminders and admin CSV/PDF export/reporting — separate backlog
  items, not part of this design.
- Django-admin site bypass: actions taken through Django's built-in
  `/admin/` change forms (not this app's own admin views) are not
  logged — e.g. an admin editing `status` directly via `/admin/loans/loanapplication/`
  or `/admin/savings/savingstransaction/` bypasses the ledger entirely.
  Confirmed present for all 5 instrumented models, not just savings
  (which additionally has an explicit `approve_transactions` bulk action
  in `savings/admin.py`).
- Member-initiated auto-approval bypass: Paystack payment callbacks
  (membership registration-fee payment, savings deposits) can move a
  `MembershipApplication`/`SavingsTransaction` to an approved state
  without going through an admin review view, and are not logged --
  only admin-reviewed approvals are covered by this ledger.
