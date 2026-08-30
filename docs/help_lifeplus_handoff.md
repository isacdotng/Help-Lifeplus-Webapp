# HELP-LIFEPLUS implementation handoff

Last updated: 2026-08-27 (Africa/Lagos)

## Objective

HELP-LIFEPLUS V1 was added to the existing cooperative Django monolith as removable, namespaced plugin applications. The host authentication, user, membership, savings, loans, audit, notification package, and UI shell were retained.

## Plugin applications

- `apps.hlp_core`: configuration, model resolution, integration adapters, exceptions, references
- `apps.hlp_ledgers`: Stage, Ledger, StageProgress, dashboard selectors/views, commands
- `apps.hlp_contributions`: Contribution model and transactional FIFO services
- `apps.hlp_payouts`: Payout model, selectors, and explicit state-transition services
- `apps.hlp_notifications`: notification adapter facade
- `apps.hlp_reports`: filtered CSV reports
- `apps.hlp_api`: session-authenticated versioned JSON API

## Host integration

- User: reuses `accounts.User` through `AUTH_USER_MODEL`.
- Member: configured as `members.Member`.
- Eligibility: `prudent_proj.help_lifeplus_integrations.is_eligible_member`.
- Audit: `prudent_proj.help_lifeplus_integrations.record_audit_event` writes through `audit.services.log_action`.
- Management permissions: `prudent_proj.help_lifeplus_integrations.can_manage_help_lifeplus` maps to host admin/staff users.
- Notification handler: not configured; logging fallback remains.
- Payment handler: not configured; plugin payout records remain authoritative.
- Member and admin host dashboards include optional HELP-LIFEPLUS summary components and remain functional if the plugin is removed.

## Implemented domain behavior

- Configurable stages and complete per-ledger stage history.
- Multiple ledgers per eligible member.
- FIFO ordering by `entered_at`, then `id`.
- PostgreSQL-compatible row locks with FIFO-target-first lock ordering.
- Idempotency keys and nested savepoint handling for uniqueness races.
- Every progress count is derived from completed Contribution records.
- Stage completion creates exactly one pending payout and advances exactly once.
- Each new stage starts from zero.
- Payouts require explicit approval before being marked paid.
- Notifications are scheduled through `transaction.on_commit()`.
- Contributions must have a positive Decimal amount.
- Stage values must satisfy `gross >= deduction` and `net = gross - deduction`.
- Plugin tables use the `hlp_` namespace.
- Member ownership is enforced by API selectors.

## Development SQLite state

Database: repository `db.sqlite3`.

- All HELP-LIFEPLUS migrations are applied.
- SQLite `PRAGMA integrity_check` returned `ok`.
- Ten stages are seeded.
- FIFO queue is empty.
- No development ledgers, contributions, progress records, or payouts were created.
- Feeder and all nine contributory stages currently have zero gross, deduction, and net values.

Applied plugin migrations:

- `hlp_ledgers.0001_initial`
- `hlp_ledgers.0002_stage_hlp_stage_gross_covers_deduction_and_more`
- `hlp_contributions.0001_initial`
- `hlp_contributions.0002_initial`
- `hlp_contributions.0003_contribution_hlp_contribution_amount_positive`
- `hlp_payouts.0001_initial`

## Verification

- `python manage.py check`: passed.
- Plugin migration drift check: no changes detected.
- Full test suite: 109 tests passed.
- One PostgreSQL-only concurrent FIFO test is skipped on SQLite by design.
- `git diff --check`: passed.

The meaningful local test invocation is:

```bash
DJANGO_DEBUG=True DJANGO_SETTINGS_MODULE=prudent_proj.test_settings python manage.py test
```

The `.env` file contains a PostgreSQL `DATABASE_URL`; explicitly use `DATABASE_URL=''` when a management command must target development SQLite:

```bash
DATABASE_URL='' DJANGO_DEBUG=True python manage.py <command>
```

## Manual work remaining

1. Enter gross payout, programme deduction, and net payout for Manager through Crown Diamond. The arithmetic constraint must hold.
2. Set a positive `HELP_LIFEPLUS["CONTRIBUTION_AMOUNT"]`.
3. Decide which host financial model receives paid payout transactions, then configure `PAYMENT_HANDLER`.
4. Implement/configure member notification delivery and templates, then configure `NOTIFICATION_HANDLER`.
5. Decide whether to extend host `AuditLog.ACTION_CHOICES` with HELP-LIFEPLUS display labels in a host-owned migration.
6. Run the complete suite on PostgreSQL so the real row-lock concurrency test executes.
7. Apply migrations and seed stages in production only after financial configuration review.

Do not enable real ledger creation or payouts before items 1–3 are complete.

## Working tree note

HELP-LIFEPLUS changes are currently present in the working tree and have not been committed by Codex. The unrelated `.claude/` directory was not modified.
