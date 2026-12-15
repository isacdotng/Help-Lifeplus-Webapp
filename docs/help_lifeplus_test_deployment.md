# HELP-LIFEPLUS test deployment

This is a preparation checklist, not evidence of a deployed environment. `render.test.yaml` is a separate Blueprint; `render.yaml` also defines a production maintenance cron. Creating or syncing either Blueprint can provision billable services, so review its plans and expected cost in Render before approving it. Do not point test services at the production database or use live Paystack keys.

## Before syncing

1. Confirm the Render workspace, repository, branch, and existing production service's auto-deploy setting. If production deploys from `master`, pushing this commit could also deploy production. Keep production deployment disabled or use a separate staging branch before pushing for test deployment.
2. Create a new Blueprint using `render.test.yaml` as its Blueprint path. It defines an isolated PostgreSQL database, web service, and 15-minute maintenance cron for missed-payment reconciliation, pending-credit draining, and notification delivery. Use only test/synthetic member data. Review the proposed plans and cost before syncing.
3. Supply **Paystack test** public and secret keys (`pk_test_`, `sk_test_`) through the Blueprint prompts or the test web service's Environment page. Generate a test-mode `PAYSTACK_WEBHOOK_SECRET` (`whsec_...`) in Paystack and configure the test webhook URL as `https://<test-host>/members/payment/webhook/`. The test-mode guard blocks payment API calls if the API keys are missing or live. Supply non-production Mono values because the current settings require them even with Mono reconciliation disabled.
4. Supply test-mailbox SMTP credentials in `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD`. The test environment runs with `DJANGO_DEBUG=False`, so registration and HELP-LIFEPLUS notification emails use SMTP. Do not send test email to real members. Leave `HELP_LIFEPLUS_NOTIFICATION_HANDLER` unset to use the built-in email handler; a deliberately blank override pauses delivery.
5. Supply a separate test `CLOUDINARY_URL` (`cloudinary://<api_key>:<api_secret>@<cloud_name>`). Non-debug startup now refuses local-only media storage. Existing local uploads are **not** moved automatically; migrate them separately before switching an existing environment. Member photos and payment proofs use signed Cloudinary URLs; review access/privacy policy because a shared signed URL may still be reused.
6. Confirm `DATABASE_URL` on the web and cron resolves to **the test database**. The web build applies committed migrations and syncs the `django.contrib.sites` domain; the cron installs dependencies only. Do not run `manage.py test` against the shared test database: Django's test runner creates and drops a database.

## After the first deploy

1. Run `python manage.py showmigrations --plan` and compare the test database's applied migration history with the committed graph. For an empty database, confirm all migrations applied. Do not fake migrations to conceal a mismatch.
2. Run `python manage.py hlp_seed_stages`, then inspect all nine active stages in Django admin. On a fresh test database, it creates the approved counts, gross amounts, deductions, and net payouts. Run `python manage.py check --deploy` and `python manage.py hlp_fund_status`.
3. Create a test superuser through a secure one-off shell, then register a synthetic member. Use Paystack test mode to pay the single NGN 2,800 fee; confirm one approved member, one active ledger, nine credits (one initially pending), and no second charge. Check the callback URL uses `https`, the test hostname, and no redirect loop. Also verify a signed `charge.success` webhook approves an account when the browser never returns; confirm invalid signatures and mismatched amounts do not approve it.
4. Enroll at least five distinct synthetic members and verify global FIFO, the first Manager payout, manual approval/payment, and nonnegative programme surplus. Test a duplicate callback, failed payment, dispute, and reversal. Never make real bank transfers while testing.
5. Confirm the maintenance cron runs on the same test database. Leave one initiated charge older than five minutes to test automatic recovery. Confirm a notification email arrives and that a temporary SMTP failure leaves an outbox row for retry. SMTP is at-least-once; a failure after provider acceptance can produce a duplicate message, so monitor retries.

## Known release limits

- If application submission shows a generic save error, inspect the `Could not save membership application` traceback in the web logs; do not assume Cloudinary is the cause until the exception identifies it. A real image upload remains required for acceptance.
- A Paystack `Invalid key` response requires a valid current test secret key in the staging web service; a `pk_test_`/`sk_test_` prefix alone does not prove validity. After updating it, deploy and retry checkout. Do not share keys in logs or chat.
- If activation email fails during SMTP login, check the staging sender account and its provider-issued app password, then verify delivery to the test mailbox. Render paid compute permits port 587, but an SMTP connection alone does not prove authentication or delivery.
- `hlp_fund_status` reports internal book balances, not Paystack settlement or bank cash. Reconcile against the provider and bank before any live payout.
- Cloudinary storage requires real credentials and a test upload/download check. Existing files in local `media/` are not migrated by this code.
- Test keys and the test Blueprint do not authorize a production launch. Live settlement, refunds, notification delivery, migration history, payout operations, and legal/compliance review need their own release sign-off.
