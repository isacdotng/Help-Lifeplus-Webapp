# HELP-LIFEPLUS test deployment

This is a preparation checklist, not evidence of a deployed environment. `render.test.yaml` is a separate Blueprint; the existing `render.yaml` is unchanged. Creating or syncing the test Blueprint can provision billable services, so review its plans and expected cost in Render before approving it. Do not point it at the production database or use live Paystack keys.

## Before syncing

1. Confirm the Render workspace, repository, branch, and existing production service's auto-deploy setting. If production deploys from `master`, pushing this commit could also deploy production. Keep production deployment disabled or use a separate staging branch before pushing for test deployment.
2. Create a new Blueprint using `render.test.yaml` as its Blueprint path. It defines an isolated PostgreSQL database, web service, and 15-minute pending-credit drain cron. Use only test/synthetic member data. The web and database use free plans, but the cron uses paid compute. Render permits only one free PostgreSQL database per workspace, and that database expires after 30 days; change the plan or workspace if these limits do not fit.
3. Supply **Paystack test** public and secret keys (`pk_test_`, `sk_test_`) through the Blueprint prompts or the test web service's Environment page. The test-mode guard blocks payment API calls and `manage.py check` if either key is missing or live. Supply non-production Mono values because the current settings require them even with Mono reconciliation disabled.
4. Supply test-mailbox SMTP credentials in `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD`. The test environment runs with `DJANGO_DEBUG=False`, so registration email uses SMTP. Do not send test email to real members.
5. Confirm `DATABASE_URL` on the web and cron resolves to **the test database**. The web build applies committed migrations and syncs the `django.contrib.sites` domain; the cron installs dependencies only. Do not run `manage.py test` against the shared test database: Django's test runner creates and drops a database.

## After the first deploy

1. Run `python manage.py showmigrations --plan` and compare the test database's applied migration history with the committed graph. For an empty database, confirm all migrations applied. Do not fake migrations to conceal a mismatch.
2. Run `python manage.py hlp_seed_stages`, then inspect all nine active stages in Django admin. On a fresh test database, it creates the approved counts, gross amounts, deductions, and net payouts. Run `python manage.py check --deploy` and `python manage.py hlp_fund_status`.
3. Create a test superuser through a secure one-off shell, then register a synthetic member. Use Paystack test mode to pay the single NGN 2,800 fee; confirm one approved member, one active ledger, nine credits (one initially pending), and no second charge. Check the callback URL uses `https`, the test hostname, and no redirect loop.
4. Enroll at least five distinct synthetic members and verify global FIFO, the first Manager payout, manual approval/payment, and nonnegative programme surplus. Test a duplicate callback, failed payment, dispute, and reversal. Never make real bank transfers while testing.
5. Confirm the drain cron runs on the same test database. Notification messages remain queued until a reviewed `HELP_LIFEPLUS_NOTIFICATION_HANDLER` and delivery schedule are configured; do not claim notification delivery is tested before then.

## Known release limits

- `hlp_fund_status` reports internal book balances, not Paystack settlement or bank cash. Reconcile against the provider and bank before any live payout.
- Uploaded media uses local filesystem storage and is not durable across ordinary stateless deploys. Use durable object storage before relying on uploaded member documents.
- Test keys and the test Blueprint do not authorize a production launch. Live settlement, refunds, notification delivery, migration history, payout operations, and legal/compliance review need their own release sign-off.
