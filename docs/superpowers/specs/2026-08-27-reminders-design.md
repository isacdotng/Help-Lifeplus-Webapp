# Loan & Savings Reminders — Design

Date: 2026-08-27
Status: Approved, pending implementation

## Problem

Loan repayment due dates (`Loan.next_payment_date`) and savings-plan maturity
dates (`SavingsPlan.maturity_date`) sit inert — nothing checks for or
notifies on them. The `herald` app is installed (`INSTALLED_APPS`, mounted at
`/herald/`) but never invoked for any business event. There is no
scheduled-job runner (Celery beat, cron) wired into the project.

## Scope

- Loan repayment reminders, fired 7 days before `Loan.next_payment_date`, for
  loans with `status='active'`.
- Savings maturity reminders, fired 7 days before `SavingsPlan.maturity_date`,
  for plans with `status='active'`.
- Email only, to the member's own `User.email`. No admin digest, no
  in-app/SMS channel, no overdue/day-of reminders — out of scope for this
  pass.
- `LoanApplication.due_date` is dead/unpopulated (only read by the CSV
  export added earlier this session) and is **not** used as a trigger field.
  `Loan.next_payment_date` is the live, maintained field
  (`Loan.calculate_next_payment_date`, `signals.update_loan_on_transaction`).

## Architecture

A new `reminders` app owns the notification classes and the scheduled
command. It has no models — herald's own `SentNotification` log doubles as
the send-idempotency record, so no new table is needed.

```
reminders/
  __init__.py
  apps.py
  notifications.py      # LoanRepaymentReminder, SavingsMaturityReminder
  management/
    __init__.py
    commands/
      __init__.py
      send_due_reminders.py
  tests.py
templates/herald/
  html/loan_repayment_reminder.html
  text/loan_repayment_reminder.txt
  html/savings_maturity_reminder.html
  text/savings_maturity_reminder.txt
```

## Components

### `reminders/notifications.py`

Two `herald.base.NotificationBase` subclasses, one per event type:

```python
class LoanRepaymentReminder(NotificationBase):
    render_types = ['html', 'text']
    template_name = 'loan_repayment_reminder'

    def __init__(self, loan):
        self.loan = loan
        self.context = {'loan': loan, 'user': loan.user}

    def get_recipients(self):
        return [self.loan.user.email]

    def get_subject(self):
        return f"Reminder: your loan repayment is due {self.loan.next_payment_date}"

    def get_sent_from(self):
        return settings.DEFAULT_FROM_EMAIL
```

`SavingsMaturityReminder` mirrors this shape against a `SavingsPlan`
(`plan.maturity_date`, `plan.user`).

### `reminders/management/commands/send_due_reminders.py`

The whole job in one place:

```python
target_date = timezone.now().date() + timedelta(days=settings.REMINDER_LEAD_DAYS)

for loan in Loan.objects.filter(status='active', next_payment_date=target_date):
    notif = LoanRepaymentReminder(loan)
    if not already_sent_today(notif, loan.user.email):
        try:
            notif.send()
        except Exception:
            logger.exception("Failed to send loan repayment reminder for loan %s", loan.pk)

for plan in SavingsPlan.objects.filter(status='active', maturity_date=target_date):
    notif = SavingsMaturityReminder(plan)
    if not already_sent_today(notif, plan.user.email):
        try:
            notif.send()
        except Exception:
            logger.exception("Failed to send savings maturity reminder for plan %s", plan.pk)
```

`already_sent_today(notif, email)` queries
`herald.models.SentNotification.objects.filter(notification_class=notif.get_class_path(), recipients=email, date_sent__date=timezone.now().date())`.
This makes the command safe to re-run on the same day without double-emailing,
and requires no new model.

`REMINDER_LEAD_DAYS` is a new Django setting, default `7`, read via
`decouple.config('REMINDER_LEAD_DAYS', default=7, cast=int)` in
`settings.py`, following this codebase's existing config pattern.

### Settings / deploy

- Add `"reminders"` to `INSTALLED_APPS` in `help_lifeplus/settings.py`.
- Add `REMINDER_LEAD_DAYS` setting as above.
- Add a second service of `type: cron` to `render.yaml`, alongside the
  existing `web` service under `services:`. Render does not share env vars
  across services automatically, so the same `envVars` list (secrets marked
  `sync: false`, filled in via the Render dashboard same as the web service)
  is duplicated onto this service:
  ```yaml
  services:
    - type: web
      # ...existing web service unchanged...
    - type: cron
      name: send-due-reminders
      env: python
      schedule: "0 7 * * *"   # daily, 07:00 UTC
      buildCommand: chmod +x build.sh && ./build.sh
      startCommand: python manage.py send_due_reminders
      envVars:
        # same list as the web service above (DATABASE_URL, DJANGO_SECRET_KEY,
        # EMAIL_HOST_USER/PASSWORD, PAYSTACK_*, MONO_*, etc.)
  ```
- `reminders` has no models, so it is **not** added to the
  `makemigrations` lines in `build.sh`.

## Error handling

- A failed `.send()` (SMTP error, etc.) for one loan/plan is logged via
  `logging.getLogger(__name__).exception(...)` and does not stop the batch —
  every other eligible loan/plan still gets processed in the same run.
- Missing `user.email` is not specially handled — `get_recipients()`
  returning an empty-string recipient will surface as a herald/SMTP failure,
  caught by the same try/except and logged, consistent with how the rest of
  the app treats bad data (fail loud in logs, don't crash the batch).

## Testing

`reminders/tests.py`, `TestCase`-based, using Django's `locmem` email
backend (the default test-runner backend, requires no settings override):

- A loan with `next_payment_date` exactly `today + REMINDER_LEAD_DAYS` and
  `status='active'` produces one email in `mail.outbox` addressed to the
  member.
- A loan with `next_payment_date` outside that window, or `status!='active'`,
  produces no email.
- Running the command twice on the same day sends only one email per
  loan/plan (idempotency via `SentNotification`).
- Same three cases mirrored for `SavingsPlan`/maturity.
- A `.send()` failure (mocked to raise) for one loan does not prevent a
  second, valid loan's reminder from sending in the same run.

## Out of scope / explicitly deferred

- Overdue reminders (after due date) and same-day reminders — only the
  N-days-before case is built now.
- Admin-facing digest of reminders sent.
- In-app notifications or SMS.
- Configurable per-user lead time (single global `REMINDER_LEAD_DAYS`).
