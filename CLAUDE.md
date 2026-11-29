# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Django web app for **Help-LifePlus** — a member-based thrift/cooperative society. It manages membership applications, member savings plans, loans (application → disbursement → repayment), Paystack payments, and Mono bank-statement integration used to reconcile pending member transactions against the co-op's own bank accounts.

## Commands

Setup (no virtualenv is committed):
```bash
pip install -r requirements.txt
```

`help_lifeplus/settings.py` parses `DATABASE_URL` directly (`urlparse(os.getenv("DATABASE_URL"))`). If it is unset: with `DJANGO_DEBUG=True` the app falls back to local SQLite (`db.sqlite3`); with `DEBUG` false it raises `ImproperlyConfigured` on startup rather than silently using an empty SQLite file (this guard exists because a Render service that doesn't inherit `DATABASE_URL` would otherwise "succeed" while doing nothing). `.env` is loaded automatically via `load_dotenv()`. `PAYSTACK_PUBLIC_KEY`/`PAYSTACK_SECRET_KEY` are read with `decouple.config()` and have no default, so the app will crash on startup without them.

Host and plugin migrations are committed. Generate migrations only when changing models; a fresh checkout only needs `migrate`:
```bash
python manage.py makemigrations accounts members savings loans mono audit reminders
python manage.py migrate
```

Run the dev server:
```bash
python manage.py runserver
```

Tests use an isolated database and explicitly disable production HTTPS redirects:
```bash
DATABASE_URL='' DJANGO_DEBUG=True python manage.py test --settings=help_lifeplus.test_settings
DATABASE_URL='' DJANGO_DEBUG=True python manage.py test accounts --settings=help_lifeplus.test_settings
```

Static files: `staticfiles/` is the committed `collectstatic` output served by WhiteNoise; the `static/` source directory is git-ignored and auto-created by settings.py if missing.

```bash
python manage.py collectstatic --no-input
```

Deploy: Render.com, driven by `build.sh` (install deps → collectstatic → apply committed migrations → sync the `django.contrib.sites` row to `SITE_DOMAIN`) and `render.yaml` (a `web` service running `gunicorn help_lifeplus.wsgi:application`, plus a `send-due-reminders` `cron` service that runs `python manage.py send_due_reminders` daily at 07:00 UTC). The cron only `pip install`s — the web service owns collectstatic/migrate — but it needs its **own** `DATABASE_URL` env var (Render does not share vars between services) pointing at the same DB. The sites row (pk=`SITE_ID`, default domain `app.help-lifeplus.org`, override via `SITE_DOMAIN`) is what `herald` uses to build absolute links in reminder emails.
Deploy: Render.com, driven by `build.sh` (install deps → collectstatic → apply committed migrations → sync the `django.contrib.sites` row to `SITE_DOMAIN`) and `render.yaml` (a `web` service running `gunicorn help_lifeplus.wsgi:application`, plus a `send-due-reminders` `cron` service that runs `python manage.py send_due_reminders` daily at 07:00 UTC). The cron only `pip install`s — the web service owns collectstatic/migrate — but it needs its **own** `DATABASE_URL` env var (Render does not share vars between services) pointing at the same DB. The sites row (pk=`SITE_ID`, default domain `app.help-lifeplus.org`, override via `SITE_DOMAIN`) is what `herald` uses to build absolute links in reminder emails.

HELP-LIFEPLUS plugin: install all seven `apps.hlp_*` apps as one unit. `HELP_LIFEPLUS_ENABLED=False` removes app registration, routes and host dashboard content without deleting records. See `docs/help_lifeplus_installation.md` for the payment adapter contracts, durable notification delivery, concurrency guarantees and package installation. A positive `HELP_LIFEPLUS_CONTRIBUTION_AMOUNT` is required before ledger creation or new allocations.

## Architecture

**Apps** (all under `INSTALLED_APPS` except `apis`, which is defined but commented out and unused):
- `accounts` — custom `User`/`UserProfile` models, auth views (login/register/activate/reset-password), role-based dashboard redirection, context processors.
- `members` — `MembershipApplication` → `Member` lifecycle, Paystack registration-fee payment, admin review of applications/members.
- `savings` — `SavingsPlan` (Ordinary/Special) and `SavingsTransaction` (deposit/withdrawal) against a fixed `PaymentAccount` per plan type.
- `loans` — `LoanPlan`/`LoanTenure` → `LoanApplication` (with `Guarantor`s) → `Loan` → `LoanTransaction` (disbursement/repayment) lifecycle.
- `mono` — Mono Open Banking, **reconciliation only**: an admin links the co-op's receiving accounts (`LinkedBankAccount`) and the app checks pending `SavingsTransaction` / `LoanTransaction` records against a cached statement (`BankStatementSnapshot`) via `mono/matching.py::find_matches`. Advisory; behind `MONO_RECONCILIATION_ENABLED` (default `False`). `mono/services.py` has `refresh_snapshot` (pull + cache) and `run_bank_check` (resolve flow → match → record `TransactionBankCheck`); `mono_purge_snapshots` is the weekly retention sweep. Not used for loan eligibility (`loans/utils.py::check_loan_eligibility` is savings-only).
- `herald` — third-party app used for notifications, wired at `/herald/`.
- `reminders` — `LoanRepaymentReminder`/`SavingsMaturityReminder` (herald `EmailNotification` subclasses) and the `send_due_reminders` management command that emails members `REMINDER_LEAD_DAYS` (default 7) before a loan repayment or savings-plan maturity date. Requires `django.contrib.sites` (`SITE_ID` / `SITE_DOMAIN`), which the reminders work added to `INSTALLED_APPS`. Has one model, `ReminderDelivery` — a row per reminder sent, keyed unique on `(notification_class, object_id, target_date)`; the command does `get_or_create` per object so a member with two loans due (or an Ordinary + Special plan maturing) the same day gets a reminder for each, and overlapping cron runs can't double-send. A failed send deletes its marker so the next run retries.

**Auth model**: `AUTH_USER_MODEL = 'accounts.User'`, a custom `AbstractBaseUser` with `USERNAME_FIELD = 'email'` and an integer `role` field (`User.MEMBER = 1`, `User.ADMIN = 2`). Role-based redirect after login is handled explicitly in view code (`accounts.utils.detectUser` / `accounts.views`), not by the `RoleMiddleware` described below.

**URL routing**: each app owns its own `urls.py` with an `app_name` namespace (`members`, `savings`, `loans`, `mono`); `accounts.urls` is mounted at the site root with no namespace. Root config is `help_lifeplus/urls.py`. Cross-app view reuse happens directly — e.g. `members/urls.py` routes dashboard URLs to `accounts.views`.

**Payments**: Paystack integration (init/verify/callback view pairs) is duplicated per-app in `members/views.py`, `savings/views.py`, and `loans/views.py` rather than shared — check the existing pattern in one before adding a new payment flow.

**Templates**: global `templates/` at the project root (not per-app `templates/` dirs), sub-divided by app (`templates/accounts`, `templates/members`, `templates/loans`, `templates/savings`, `templates/mono`, `templates/pages`, `templates/faqs`, `templates/includes`).

**Admin UI**: uses `django-daisy` (`DAISY_SETTINGS` in settings.py) as the admin theme; a `django-jazzmin` config block exists but is fully commented out.

## Known unwired / dead code

Several modules exist in the codebase but are not actually connected to anything — don't assume they're active without checking:
- `celery`/`@shared_task` is used in `accounts/tasks.py`, but there is no Celery app instance (no `help_lifeplus/celery.py`), no Celery broker settings, and `celery` isn't in `INSTALLED_APPS` — tasks decorated with `@shared_task` will run synchronously/inline at best, not as background jobs, unless this is wired up.

`accounts/middleware/` (`RoleMiddleware` and `SessionTrackingMiddleware`) and `accounts/models/session.py` (`UserSession`, only ever used by that middleware) have been removed — neither middleware was ever listed in `MIDDLEWARE` in `settings.py` or imported elsewhere, and `RoleMiddleware` also had a broken import (`detect_user_role`/`get_allowed_urls_for_role` didn't exist in `accounts.utils`), which used to make `python manage.py test` fail immediately on discovery. Role-based redirect after login remains handled explicitly in view code (`accounts.utils.detectUser` / `accounts.views`), as noted above.

## Notes

- All secrets (`PAYSTACK_*`, `MONO_*`, `EMAIL_HOST_USER`/`EMAIL_HOST_PASSWORD`, `DJANGO_SECRET_KEY`) are sourced via `decouple.config()` from environment variables / `.env` — don't hardcode credentials directly in `help_lifeplus/settings.py`.
- There is a stray `txt` file at the repo root that looks like an older/aspirational `requirements.txt` (unpinned versions, references packages like `django-comments-xtd`, `celery`, `channels`, `cloudinary` that aren't in the real `requirements.txt`). It is not used by tooling — `requirements.txt` is the source of truth.
