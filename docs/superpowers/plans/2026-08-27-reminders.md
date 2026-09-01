# Loan & Savings Reminders Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Email a member 7 days before their loan repayment is due or their savings plan matures, using the existing (currently unwired) `herald` app, on a daily Render Cron Job.

**Architecture:** A new `reminders` app owns two `herald.base.EmailNotification` subclasses (`LoanRepaymentReminder`, `SavingsMaturityReminder`) and one management command (`send_due_reminders`) that queries `Loan`/`SavingsPlan` for rows matching `today + REMINDER_LEAD_DAYS` and sends the matching notification, using herald's own `SentNotification` send-log for same-day idempotency instead of a new model.

**Tech Stack:** Django management commands, `herald` (already a dependency, `django-herald`), Django's test email backend (`locmem`, automatic under `manage.py test`), Render Cron Jobs (no Celery/Redis).

**Spec:** `docs/superpowers/specs/2026-08-27-reminders-design.md`

## Global Constraints

- Email only, to the member's own `User.email` — no admin digest, no SMS, no in-app channel (per spec).
- Reminders fire once, N days before the date (`REMINDER_LEAD_DAYS`, default `7`) — no day-of or overdue reminders (per spec).
- `Loan.next_payment_date` and `SavingsPlan.maturity_date` are the trigger fields. `LoanApplication.due_date` is dead/unpopulated and must not be used (confirmed via `grep` during design — only read by the CSV export).
- No new task-queue infra (no Celery, no Redis) — scheduling is a Render Cron Job running a management command (per spec, user-approved).
- A failed send for one loan/plan must not stop the rest of the batch (per spec).

---

## Important discovery not in the spec: `django.contrib.sites` must be enabled

`herald/base.py` does `from django.contrib.sites.models import Site` at module
level, and `NotificationBase.get_context_data()` calls
`Site.objects.get_current()`. `django.contrib.sites` is commented out in this
project's `INSTALLED_APPS` (`help_lifeplus/settings.py:58`) with no `SITE_ID`
set. This was verified directly:

```
$ manage.py shell -c "from herald.base import EmailNotification"
RuntimeError: Model class django.contrib.sites.models.Site doesn't declare
an explicit app_label and isn't in an application in INSTALLED_APPS.
```

This means **`herald` cannot be imported at all today** — not something
specific to this feature's code. `accounts/tasks.py` sends its emails
directly via `django.core.mail.EmailMessage`, bypassing `herald` entirely,
which is why this has never surfaced before. Enabling `django.contrib.sites`
(a built-in Django app, no new dependency) is a required prerequisite for
using `herald` for anything, and is folded into Task 1 below.

`django.contrib.sites`' own initial migration creates a default `Site` row
(`pk=1`, domain `example.com`) automatically — no manual seeding needed for
tests. The production domain shown in that row can be corrected later via
Django admin; it does not affect these reminder emails, since their
templates don't reference `base_url`.

---

## Task 1: Enable `django.contrib.sites`, scaffold `reminders` app, first notification class

**Files:**
- Modify: `help_lifeplus/settings.py`
- Create: `reminders/__init__.py`
- Create: `reminders/apps.py`
- Create: `reminders/management/__init__.py`
- Create: `reminders/management/commands/__init__.py`
- Create: `reminders/notifications.py`
- Create: `reminders/tests.py`
- Create: `templates/herald/html/loan_repayment_reminder.html`
- Create: `templates/herald/text/loan_repayment_reminder.txt`

**Interfaces:**
- Produces: `reminders.notifications.LoanRepaymentReminder(loan)` — constructor takes a `loans.models.Loan` instance; `.send()` (inherited from `herald.base.EmailNotification`) returns `True`/`False` and appends to `django.core.mail.outbox` under tests.

- [ ] **Step 1: Enable `django.contrib.sites` and scaffold the `reminders` app**

In `help_lifeplus/settings.py`, add `"django.contrib.sites"` to
`INSTALLED_APPS` (near the other `django.contrib.*` entries) and set
`SITE_ID = 1` right after `INSTALLED_APPS`. Also add
`"reminders.apps.RemindersConfig"` to `INSTALLED_APPS`, alongside the other
project apps:

```python
INSTALLED_APPS = [
    'django_daisy',
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    'django.contrib.humanize',
    "django.contrib.staticfiles",
    "django.contrib.sites",
    "accounts.apps.AccountsConfig",
    "members.apps.MembersConfig",  # Use the custom app config
    "savings.apps.SavingsConfig",
    "loans.apps.LoansConfig",
    "audit.apps.AuditConfig",
    "mono.apps.MonoConfig",
    "reminders.apps.RemindersConfig",
    # "apis.apps.ApisConfig",
    'crispy_forms',
    'crispy_bootstrap5',
    'widget_tweaks',
    "herald",
]

SITE_ID = 1
```

Create `reminders/__init__.py` (empty file).

Create `reminders/apps.py`:

```python
from django.apps import AppConfig


class RemindersConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'reminders'
```

Create `reminders/management/__init__.py` (empty file).

Create `reminders/management/commands/__init__.py` (empty file).

- [ ] **Step 2: Migrate the newly-enabled `sites` app**

Run: `python manage.py migrate sites`
Expected: applies `sites.0001_initial` and `sites.0002_alter_domain_unique`, creating the `django_site` table with its default row.

- [ ] **Step 3: Write the failing test for `LoanRepaymentReminder`**

Create `reminders/tests.py`:

```python
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.utils import timezone

from loans.models import Loan, LoanApplication, LoanPlan, LoanTenure

from .notifications import LoanRepaymentReminder

User = get_user_model()


def make_user(email, **overrides):
    defaults = dict(
        first_name='Test', last_name='Member', username=email.split('@')[0],
        email=email, password='pw12345',
    )
    defaults.update(overrides)
    return User.objects.create_user(**defaults)


def make_loan(user, **overrides):
    tenure = LoanTenure.objects.create(
        plan_type='Personal', months=6, interest_rate=Decimal('10.00')
    )
    loan_plan = LoanPlan.objects.create(
        user=user, plan_type='Personal', description='desc', loan_tenure=tenure,
        min_amount=Decimal('10000'), max_amount=Decimal('100000'), requirements='none',
    )
    application = LoanApplication.objects.create(
        user=user, loan_plan=loan_plan, loan_amount=Decimal('20000'),
        tenure=tenure, purpose='business',
    )
    defaults = dict(
        user=user, application=application, loan_plan=loan_plan,
        loan_amount=Decimal('20000'), monthly_payment=Decimal('2000'),
        total_payable=Decimal('22000'), loan_balance=Decimal('10000'),
        final_payment_date='2027-01-01', status='active',
    )
    defaults.update(overrides)
    return Loan.objects.create(**defaults)


class LoanRepaymentReminderTests(TestCase):
    def test_send_emails_the_borrower_with_due_date_details(self):
        user = make_user('borrower@example.com')
        due_date = timezone.now().date() + timezone.timedelta(days=7)
        loan = make_loan(user, next_payment_date=due_date)

        result = LoanRepaymentReminder(loan).send()

        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['borrower@example.com'])
        self.assertIn(str(loan.monthly_payment), sent.body)
        self.assertIn(str(due_date), sent.subject)
```

- [ ] **Step 4: Run test to verify it fails**

Run: `python manage.py test reminders.tests.LoanRepaymentReminderTests -v 2`
Expected: FAIL/ERROR with `ImportError: cannot import name 'LoanRepaymentReminder' from 'reminders.notifications'` (module doesn't exist yet).

- [ ] **Step 5: Implement `LoanRepaymentReminder` and its templates**

Create `reminders/notifications.py`:

```python
from herald.base import EmailNotification


class LoanRepaymentReminder(EmailNotification):
    template_name = 'loan_repayment_reminder'

    def __init__(self, loan):
        self.loan = loan
        self.to_emails = [loan.user.email]
        self.subject = (
            f"Reminder: your loan repayment of NGN {loan.monthly_payment} "
            f"is due on {loan.next_payment_date}"
        )
        self.context = {'loan': loan, 'user': loan.user}
```

Create `templates/herald/text/loan_repayment_reminder.txt`:

```
{% autoescape off %}Hi {{ user.first_name }},

This is a reminder that your next loan repayment is coming up.

Amount due: NGN {{ loan.monthly_payment }}
Due date: {{ loan.next_payment_date }}
Outstanding balance: NGN {{ loan.loan_balance }}

Please ensure funds are available to avoid a late payment.

Help-LifePlus
{% endautoescape %}
```

Create `templates/herald/html/loan_repayment_reminder.html`:

```html
<p>Hi {{ user.first_name }},</p>

<p>This is a reminder that your next loan repayment is coming up.</p>

<ul>
  <li>Amount due: NGN {{ loan.monthly_payment }}</li>
  <li>Due date: {{ loan.next_payment_date }}</li>
  <li>Outstanding balance: NGN {{ loan.loan_balance }}</li>
</ul>

<p>Please ensure funds are available to avoid a late payment.</p>

<p>Help-LifePlus</p>
```

- [ ] **Step 6: Run test to verify it passes**

Run: `python manage.py test reminders.tests.LoanRepaymentReminderTests -v 2`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add help_lifeplus/settings.py reminders/ templates/herald/
git commit -m "feat(reminders): scaffold reminders app, enable sites framework for herald, add LoanRepaymentReminder"
```

---

## Task 2: `SavingsMaturityReminder` notification class

**Files:**
- Modify: `reminders/notifications.py`
- Modify: `reminders/tests.py`
- Create: `templates/herald/html/savings_maturity_reminder.html`
- Create: `templates/herald/text/savings_maturity_reminder.txt`

**Interfaces:**
- Consumes: nothing from Task 1 beyond the already-working `herald.base.EmailNotification` import and test scaffolding pattern.
- Produces: `reminders.notifications.SavingsMaturityReminder(plan)` — constructor takes a `savings.models.SavingsPlan` instance; same `.send()` contract as `LoanRepaymentReminder`.

- [ ] **Step 1: Write the failing test for `SavingsMaturityReminder`**

Add to `reminders/tests.py` (below the existing imports and helpers, add
this import at the top alongside the existing ones):

```python
from savings.models import PaymentAccount, SavingsPlan

from .notifications import LoanRepaymentReminder, SavingsMaturityReminder
```

(replacing the single-name import from Task 1). Add this helper below
`make_loan`:

```python
def make_savings_plan(user, **overrides):
    account = PaymentAccount.objects.create(
        plan_type='Ordinary', account_name='Help-LifePlus',
        account_number='0123456789', bank_name='Test Bank',
    )
    defaults = dict(
        user=user, plan_type='Ordinary', payment_account=account,
        amount=Decimal('5000'), status='active',
    )
    defaults.update(overrides)
    return SavingsPlan.objects.create(**defaults)
```

Add this test class at the bottom of the file:

```python
class SavingsMaturityReminderTests(TestCase):
    def test_send_emails_the_member_with_maturity_date_details(self):
        user = make_user('saver@example.com')
        maturity_date = timezone.now().date() + timezone.timedelta(days=7)
        plan = make_savings_plan(user, maturity_date=maturity_date)

        result = SavingsMaturityReminder(plan).send()

        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['saver@example.com'])
        self.assertIn(str(maturity_date), sent.subject)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python manage.py test reminders.tests.SavingsMaturityReminderTests -v 2`
Expected: FAIL/ERROR with `ImportError: cannot import name 'SavingsMaturityReminder' from 'reminders.notifications'`.

- [ ] **Step 3: Implement `SavingsMaturityReminder` and its templates**

Add to `reminders/notifications.py`, below `LoanRepaymentReminder`:

```python
class SavingsMaturityReminder(EmailNotification):
    template_name = 'savings_maturity_reminder'

    def __init__(self, plan):
        self.plan = plan
        self.to_emails = [plan.user.email]
        self.subject = (
            f"Your {plan.get_plan_type_display()} savings plan matures on "
            f"{plan.maturity_date}"
        )
        self.context = {'plan': plan, 'user': plan.user}
```

Create `templates/herald/text/savings_maturity_reminder.txt`:

```
{% autoescape off %}Hi {{ user.first_name }},

Your {{ plan.get_plan_type_display }} savings plan is approaching its maturity date.

Maturity date: {{ plan.maturity_date }}
Current balance: NGN {{ plan.amount }}

Help-LifePlus
{% endautoescape %}
```

Create `templates/herald/html/savings_maturity_reminder.html`:

```html
<p>Hi {{ user.first_name }},</p>

<p>Your {{ plan.get_plan_type_display }} savings plan is approaching its maturity date.</p>

<ul>
  <li>Maturity date: {{ plan.maturity_date }}</li>
  <li>Current balance: NGN {{ plan.amount }}</li>
</ul>

<p>Help-LifePlus</p>
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python manage.py test reminders.tests -v 2`
Expected: PASS (both `LoanRepaymentReminderTests` and `SavingsMaturityReminderTests`)

- [ ] **Step 5: Commit**

```bash
git add reminders/notifications.py reminders/tests.py templates/herald/
git commit -m "feat(reminders): add SavingsMaturityReminder notification class"
```

---

## Task 3: `send_due_reminders` management command

**Files:**
- Modify: `help_lifeplus/settings.py`
- Create: `reminders/management/commands/send_due_reminders.py`
- Modify: `reminders/tests.py`

**Interfaces:**
- Consumes: `reminders.notifications.LoanRepaymentReminder`, `reminders.notifications.SavingsMaturityReminder` (Tasks 1-2); `loans.models.Loan` (fields: `status`, `next_payment_date`, `user`); `savings.models.SavingsPlan` (fields: `status`, `maturity_date`, `user`); `settings.REMINDER_LEAD_DAYS`; `herald.models.SentNotification` (fields: `notification_class`, `recipients`, `status`, `date_sent`; `STATUS_SUCCESS` constant).
- Produces: `python manage.py send_due_reminders` — a runnable Django management command with no arguments.

- [ ] **Step 1: Add the `REMINDER_LEAD_DAYS` setting**

In `help_lifeplus/settings.py`, near the other `config(...)` calls (e.g. next
to `EMAIL_HOST_USER`/`EMAIL_HOST_PASSWORD`), add:

```python
REMINDER_LEAD_DAYS = config('REMINDER_LEAD_DAYS', default=7, cast=int)
```

- [ ] **Step 2: Write the failing tests for the command**

Add to `reminders/tests.py`. First, add these imports at the top (extending
the existing import block):

```python
from unittest.mock import patch

from django.core.management import call_command
```

Then append this test class at the bottom of the file:

```python
class SendDueRemindersCommandTests(TestCase):
    def setUp(self):
        self.due_date = timezone.now().date() + timezone.timedelta(days=7)
        self.off_window_date = timezone.now().date() + timezone.timedelta(days=3)

    def test_sends_reminder_for_loan_due_in_lead_days(self):
        user = make_user('borrower1@example.com')
        make_loan(user, next_payment_date=self.due_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['borrower1@example.com'])

    def test_no_reminder_for_loan_outside_the_lead_window(self):
        user = make_user('borrower2@example.com')
        make_loan(user, next_payment_date=self.off_window_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

    def test_no_reminder_for_inactive_loan(self):
        user = make_user('borrower3@example.com')
        make_loan(user, next_payment_date=self.due_date, status='completed')

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

    def test_sends_reminder_for_savings_plan_maturing_in_lead_days(self):
        user = make_user('saver1@example.com')
        make_savings_plan(user, maturity_date=self.due_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['saver1@example.com'])

    def test_no_reminder_for_savings_plan_outside_the_lead_window(self):
        user = make_user('saver2@example.com')
        make_savings_plan(user, maturity_date=self.off_window_date)

        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 0)

    def test_running_command_twice_same_day_sends_each_reminder_once(self):
        user = make_user('borrower4@example.com')
        make_loan(user, next_payment_date=self.due_date)

        call_command('send_due_reminders')
        call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)

    def test_a_failed_send_does_not_block_other_reminders_in_the_same_run(self):
        loan_user = make_user('borrower5@example.com')
        make_loan(loan_user, next_payment_date=self.due_date)
        saver_user = make_user('saver3@example.com')
        make_savings_plan(saver_user, maturity_date=self.due_date)

        with patch(
            'reminders.notifications.LoanRepaymentReminder.send',
            side_effect=Exception('smtp exploded'),
        ):
            call_command('send_due_reminders')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['saver3@example.com'])
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python manage.py test reminders.tests.SendDueRemindersCommandTests -v 2`
Expected: FAIL/ERROR — `send_due_reminders` isn't a registered management command yet.

- [ ] **Step 4: Implement the command**

Create `reminders/management/commands/send_due_reminders.py`:

```python
import logging
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from herald.models import SentNotification
from loans.models import Loan
from savings.models import SavingsPlan

from reminders.notifications import LoanRepaymentReminder, SavingsMaturityReminder

logger = logging.getLogger(__name__)


def already_sent_today(notification_class, email):
    return SentNotification.objects.filter(
        notification_class=notification_class.get_class_path(),
        recipients=email,
        status=SentNotification.STATUS_SUCCESS,
        date_sent__date=timezone.now().date(),
    ).exists()


class Command(BaseCommand):
    help = (
        "Email members whose loan repayment is due, or whose savings plan "
        "matures, in REMINDER_LEAD_DAYS days."
    )

    def handle(self, *args, **options):
        target_date = timezone.now().date() + timedelta(days=settings.REMINDER_LEAD_DAYS)
        sent_count = 0

        for loan in Loan.objects.filter(status='active', next_payment_date=target_date):
            if already_sent_today(LoanRepaymentReminder, loan.user.email):
                continue
            try:
                if LoanRepaymentReminder(loan).send():
                    sent_count += 1
            except Exception:
                logger.exception(
                    "Failed to send loan repayment reminder for loan %s", loan.pk
                )

        for plan in SavingsPlan.objects.filter(status='active', maturity_date=target_date):
            if already_sent_today(SavingsMaturityReminder, plan.user.email):
                continue
            try:
                if SavingsMaturityReminder(plan).send():
                    sent_count += 1
            except Exception:
                logger.exception(
                    "Failed to send savings maturity reminder for plan %s", plan.pk
                )

        self.stdout.write(f"Sent {sent_count} reminder(s) for {target_date}.")
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python manage.py test reminders.tests -v 2`
Expected: PASS — all tests in `reminders/tests.py`, including
`LoanRepaymentReminderTests` and `SavingsMaturityReminderTests` from Tasks
1-2.

- [ ] **Step 6: Commit**

```bash
git add help_lifeplus/settings.py reminders/management/
git commit -m "feat(reminders): add send_due_reminders management command"
```

---

## Task 4: Render Cron Job wiring

**Files:**
- Modify: `render.yaml`

**Interfaces:**
- Consumes: `python manage.py send_due_reminders` (Task 3), the existing web service's `envVars` list in `render.yaml` (copied, not referenced — Render does not share env vars across services automatically).

This task has no automated test — it's deploy configuration. Verification
is a local dry-run of the command plus a manual post-deploy step called out
below.

- [ ] **Step 1: Add the cron service to `render.yaml`**

Modify `render.yaml` so the `services:` list has a second entry, of
`type: cron`, alongside the existing `web` service:

```yaml
services:
  - type: web
    name: help-lifeplus
    env: python
    buildCommand: chmod +x build.sh && ./build.sh
    startCommand: gunicorn help_lifeplus.wsgi:application
    envVars:
      - key: PYTHON_VERSION
        value: 3.11.0
      # - key: DATABASE_URL
      #   fromDatabase:
      #     name: help_lifeplus_db
      #     property: connectionString
      - key: DJANGO_SECRET_KEY
        generateValue: true
      - key: DJANGO_DEBUG
        value: false
      - key: MONO_PUBLIC_KEY
        sync: false
      - key: MONO_SECRET_KEY
        sync: false
      - key: PAYSTACK_PUBLIC_KEY
        sync: false
      - key: PAYSTACK_SECRET_KEY
        sync: false
      - key: EMAIL_HOST_USER
        sync: false
      - key: EMAIL_HOST_PASSWORD
        sync: false
  - type: cron
    name: send-due-reminders
    env: python
    schedule: "0 7 * * *"
    buildCommand: chmod +x build.sh && ./build.sh
    startCommand: python manage.py send_due_reminders
    envVars:
      - key: PYTHON_VERSION
        value: 3.11.0
      - key: DJANGO_SECRET_KEY
        generateValue: true
      - key: DJANGO_DEBUG
        value: false
      - key: MONO_PUBLIC_KEY
        sync: false
      - key: MONO_SECRET_KEY
        sync: false
      - key: PAYSTACK_PUBLIC_KEY
        sync: false
      - key: PAYSTACK_SECRET_KEY
        sync: false
      - key: EMAIL_HOST_USER
        sync: false
      - key: EMAIL_HOST_PASSWORD
        sync: false
# databases:
#   - name: help_lifeplus_db
#     databaseName: help_lifeplus
#     plan: free
```

- [ ] **Step 2: Verify locally**

Run: `python manage.py check`
Expected: `System check identified no issues (0 silenced).`

Run: `python manage.py send_due_reminders`
Expected: exits 0, prints `Sent 0 reminder(s) for <date>.` (no matching
loans/plans in the local dev database), and does not raise.

- [ ] **Step 3: Commit**

```bash
git add render.yaml
git commit -m "chore(reminders): add Render Cron Job for send_due_reminders"
```

**Manual, non-automatable follow-up (do this in the Render dashboard after
this branch is deployed, not as part of this task):** the `DJANGO_SECRET_KEY`
`generateValue: true` entry will generate independently per service, which
is fine (the cron job doesn't serve HTTP, so it doesn't need to share the
web service's secret key). The `sync: false` keys
(`MONO_*`, `PAYSTACK_*`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`) and the
currently-dashboard-only `DATABASE_URL` must be set on the new
`send-due-reminders` cron service in the Render dashboard — Render does not
copy per-service secret values from the web service automatically, even
though both are declared in the same `render.yaml`.

---

## Self-review notes

- **Spec coverage:** loan reminders ✓ (Task 1/3), savings reminders ✓ (Task
  2/3), member-only email recipient ✓ (both notification classes'
  `to_emails`), N-days-before timing via `REMINDER_LEAD_DAYS` ✓ (Task 3
  Step 1 + command), idempotency via herald's own send log ✓ (`already_sent_today`,
  Task 3), one failure doesn't block the batch ✓ (Task 3's
  `test_a_failed_send_does_not_block_other_reminders_in_the_same_run`),
  Render Cron Job scheduling with no new task-queue infra ✓ (Task 4),
  `reminders` app placement ✓ (Task 1).
- **Discovered-but-necessary addition beyond the spec:** enabling
  `django.contrib.sites` (Task 1) — without it, `herald` cannot be imported
  at all, which would block every other task. Documented above with the
  verified traceback, not asserted from memory.
- **Type/signature consistency:** `LoanRepaymentReminder(loan)` and
  `SavingsMaturityReminder(plan)` constructors are used identically across
  `reminders/notifications.py`, `reminders/management/commands/send_due_reminders.py`,
  and every test in `reminders/tests.py`. `already_sent_today(notification_class, email)`
  is defined once (Task 3) and used twice in the same file — no duplicate
  or divergent definitions.
