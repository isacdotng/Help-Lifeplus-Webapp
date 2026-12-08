# HELP-LIFEPLUS plugin installation

For this host's current one-payment enrollment policy, stage amounts, fund operations and release checks, see `help_lifeplus_funding.md`. Manual ledger and contribution instructions below apply only with `HELP_LIFEPLUS_ENROLLMENT_REQUIRED=False`.

HELP-LIFEPLUS is one optional domain package composed of seven Django apps. It reuses the host user, member, audit, permissions and UI shell. PostgreSQL is required for concurrent financial writes.

## Environment setup

Use `.env.example` as a checklist and put real credentials only in the ignored `.env` file or the deployment environment. `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` accept comma-separated lists; `SITE_DOMAIN` should match the public host used in reminder links. An existing `DATABASE_URL` takes precedence over the local SQLite fallback, so check the target before running migrations or tests.

Set `HELP_LIFEPLUS_CONTRIBUTION_AMOUNT` only after the amount is approved. Set `HELP_LIFEPLUS_CURRENCY=NGN` for Nigerian naira; this plugin supports only NGN because historical monetary records have no per-record currency. The optional `HELP_LIFEPLUS_NOTIFICATION_HANDLER`, `HELP_LIFEPLUS_PAYMENT_HANDLER`, and `HELP_LIFEPLUS_CONTRIBUTION_VERIFICATION_HANDLER` values must be import paths to implemented, reviewed adapters; leaving them blank keeps the current manual or queued behavior. Environment values do not establish stage/payout policy or schedule notification delivery. On Render, configure each service's environment separately; the web service and cron jobs must use the same database.

## Install and enable

The repository includes the package. To distribute it to another host, build a wheel with `python -m pip wheel --no-deps .`. The wheel contains plugin code, migrations, management commands and templates; it does not contain this project's host apps or settings. Its import namespace remains `apps.hlp_*` for compatibility.

In this host, set `HELP_LIFEPLUS_ENABLED=True` (the default). One setting controls app installation, plugin routes and host dashboard components. A different host can use:

```python
from apps.hlp_core.installation import PLUGIN_APPS

INSTALLED_APPS += PLUGIN_APPS
HELP_LIFEPLUS_ENABLED = True
HELP_LIFEPLUS = {
    "MEMBER_MODEL": "members.Member",
    "MEMBER_USER_FIELD": "user",
    "MEMBER_ELIGIBILITY_HANDLER": "membership.services.is_active_member",
    "AUDIT_HANDLER": "audit.services.record_event",
    "MANAGEMENT_PERMISSION_HANDLER": "accounts.permissions.can_manage_help_lifeplus",
    "CONTRIBUTION_AMOUNT": "0.00",
    "CURRENCY": "NGN",
    "CONTRIBUTION_VERIFICATION_HANDLER": None,
    "PAYMENT_HANDLER": None,
    "NOTIFICATION_HANDLER": None,
}
HELP_LIFEPLUS_MEMBER_MODEL = HELP_LIFEPLUS["MEMBER_MODEL"]
```

Replace example handler paths with actual callables. Install the host member app and its committed migrations first. Keep all seven plugin apps together. Enable `django.contrib.humanize` for the packaged templates, and define a host `base.html` with `title` and `content` blocks for full-page views, or override the namespaced templates.

The member/user mapping, handler imports, and NGN-only currency are checked by `manage.py check`. A missing/zero contribution amount produces `hlp.W001` and blocks new ledgers and allocations. In this host, set the approved amount through `HELP_LIFEPLUS_CONTRIBUTION_AMOUNT`; no live amount is assumed by the implementation. An invalid currency produces `hlp.E003` and blocks new ledgers and allocations.

## Database setup and upgrades

```bash
python manage.py makemigrations --check --dry-run
python manage.py migrate --noinput
python manage.py hlp_seed_stages
```

Both host and plugin migrations are committed. Deployments only apply migrations, never generate them. Keep the plugin enabled when installing/upgrading its schema.

Existing deployments previously generated host migrations during builds. Before adopting these files, compare their applied migration names and schema with this committed history. Resolve mismatches against a database backup; do not blindly fake migrations. No existing database is changed by the test commands below.

The contribution payment-reference field is nullable for historical rows and internally allocated reserved credits. Legacy manual service calls still require an external reference. Historical records must not be given invented payment evidence. Seeding creates missing stages with approved values but preserves existing configuration unless `--apply-approved-policy` is explicitly used before any stage progress exists; review all amounts and counts before operation.

## Public mutation services and payment contracts

Use services; direct ORM writes bypass financial invariants.

- `create_ledger(member, actor=None, activate=True)` and `activate_ledger(ledger, actor=None)` create/activate only eligible members' ledgers. These are trusted host entry points. The HTTP API requires management permission.
- `allocate_contribution(source_ledger, payment_reference=..., idempotency_key=..., amount=None, actor=...)` records one confirmed payment. Amount must exactly equal the configured contribution amount, be positive and finite, and have at most two decimal places. Floats are rejected.
- Idempotency keys must be stable across retries. A payment reference can fund only one contribution. Use provider-qualified references where providers have overlapping identifiers. Reusing a key with a different source, amount, payment or explicit contribution reference raises `IdempotencyConflict`. HTTP callers receive 409.
- Without a contribution verification handler, allocation is a manual payment-confirmation action restricted to management users. Supplying a reference alone is insufficient for an ordinary member.
- A contribution verification handler receives keyword arguments `source_ledger, amount, payment_reference, actor`. It must confirm the actual payment, payer/ledger, amount and successful status, returning exactly `True`. It must be read-only/idempotent; a retry can call it again.
- Payouts require approval. With no payment handler, management must supply a nonblank bank/payment reference to record an already-completed manual payment.
- A payment handler receives `payout, actor, payment_reference, idempotency_key`. The key is always the stable payout reference. It must return a confirmed reference string or an object with `.reference`; missing confirmation aborts the transition.
- If a payment handler contacts a provider, it must use the supplied key for provider-side deduplication and recover/query an earlier result on retry. Database rollback cannot undo a bank transfer. Do not configure a transfer handler without this behavior. Adapters must not reenter allocation/ledger services while holding a payout transaction.

Eligibility is re-read for ledger creation, pending activation and new contribution sources/beneficiaries. Ineligible beneficiaries are skipped without losing FIFO order among eligible records. An existing matching receipt remains retrievable after a member's source ledger completes. Existing approved payout obligations retain the approval/payment workflow; blacklisting does not erase them.

Ledger ownership is immutable in admin. Admin creation calls the domain service and records its audit events; deletion is disabled.

## Concurrency

A singleton `hlp_workflow_lock` row serializes FIFO allocations and ledger progression. It is acquired before entity locks and before the idempotency lookup. This deliberately trades allocation throughput for strict ordering and straightforward retry semantics. Payout transitions lock only their payout row. Adapters must use the same transaction database for host ledger writes.

SQLite is useful for isolated tests but does not provide these row-lock guarantees. Production concurrent writes require PostgreSQL.

## Notifications

Every notification is saved to `hlp_notification_delivery` in the same transaction as the domain event. Rolled-back financial changes produce no delivery. A configured handler is attempted after commit; failures remain pending with backoff. Without a handler, events remain queued.

The handler receives keyword arguments `member, event, context, idempotency_key`. It must deduplicate by this stable delivery key: a process can crash after sending but before recording success. Delivery is at least once.

Run a scheduler against the same database to retry due messages:

```bash
python manage.py hlp_deliver_notifications --limit 100
```

A missing handler fails this command explicitly. Configure the real notification provider and templates before scheduling it. No scheduler or external provider is provisioned by the package.

Other adapter contracts remain:

- Eligibility: `(member) -> bool`.
- Audit: keyword arguments `actor, action, instance, metadata`.
- Management permission: keyword arguments `user, action, obj`.

## Routes and operations

Mount namespaced routes only when the package is enabled and installed:

```python
from django.apps import apps
from django.conf import settings
from django.urls import include, path

if settings.HELP_LIFEPLUS_ENABLED and apps.is_installed("apps.hlp_ledgers"):
    urlpatterns += [
        path("help-lifeplus/", include("apps.hlp_ledgers.urls")),
        path("help-lifeplus/reports/", include("apps.hlp_reports.urls")),
        path("api/v1/help-lifeplus/", include("apps.hlp_api.urls")),
    ]
```

Session-authenticated APIs retain CSRF protection. Management can:

- POST `admin/ledgers/create/` with `member_id`.
- POST `admin/contributions/record/` with `source_ledger_id, payment_reference, idempotency_key`, optionally `amount`.
- POST `admin/payouts/<id>/approve/`, `reject/` or `mark-paid/`; manual mark-paid requires `payment_reference`.

Member reads are restricted to their own ledgers and payouts. Dashboard components are packaged under `help_lifeplus/components/`.

The host member and admin sidebars show HELP-LIFEPLUS when enabled. Member pages live under `/help-lifeplus/`; management pages live under `/help-lifeplus/manage/`. Management forms use the same domain services as the API, require CSRF-protected POSTs, and never accept a manually selected FIFO recipient. The contribution form uses the confirmed payment reference as its idempotency key. A configured payment handler may initiate payment when an operator marks a payout paid; operators should review stage amounts and confirm the transaction reference before taking that action.

For the current UI focus, Savings, Loans and Mono links are hidden from the member and admin sidebars by default. Set `LEGACY_FINANCE_NAV_ENABLED=True` and restart to restore them. This setting only changes navigation; it does not uninstall the apps, remove routes, or delete data. Mono's link also requires `MONO_RECONCILIATION_ENABLED=True`.

## Disable, remove and retain records

Set `HELP_LIFEPLUS_ENABLED=False` and restart. Routes, app registration and optional dashboard content disappear. Host login and dashboard code operate without importing any plugin modules. Disabling does not delete tables, payment history or pending notifications.

For permanent code removal, first disable the feature and stop notification jobs; retain an export/backup and decide how outstanding payouts and pending messages are handled. The retained tables reference host members/users, so those records cannot be freely deleted while foreign keys remain. Re-enabling restores access to the retained schema after applying any pending migrations.

Deleting plugin data/tables is a separate, explicit data-retention operation, not an automatic uninstall step. Do not run migrations to zero or remove constraints as part of an ordinary disable.

## Verification

```bash
DATABASE_URL='' DJANGO_DEBUG=True python manage.py test
```

For a disposable local PostgreSQL server, replace `USER` and `PORT` with its actual credentials. Never run this against a shared or production cluster; Django creates and drops a test database there:

```bash
DATABASE_URL='postgresql://USER@127.0.0.1:PORT/postgres' DJANGO_DEBUG=True python manage.py test --noinput
```

With `DATABASE_URL=''`, Django uses a temporary SQLite test database. The PostgreSQL command instead creates and drops a test database on the explicitly supplied local cluster. Regression coverage includes admin ownership, exact contribution amounts, evidence and conflicting replays, blacklist changes, payout confirmation, notification rollback/retry, fresh migrations, physical plugin import removal, reciprocal allocations and last-slot contention.
