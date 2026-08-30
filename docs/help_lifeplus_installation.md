# HELP-LIFEPLUS plugin installation

HELP-LIFEPLUS adds ledger, FIFO contribution, stage progression, payout, reporting, dashboard-component, and API capabilities. It does not replace host authentication, membership, savings, payments, notifications, or auditing.

## Install apps

```python
INSTALLED_APPS += [
    "apps.hlp_core",
    "apps.hlp_ledgers",
    "apps.hlp_contributions",
    "apps.hlp_payouts",
    "apps.hlp_notifications",
    "apps.hlp_reports",
    "apps.hlp_api",
]
```

The host member model must be installed before `apps.hlp_ledgers`.

## Configure integrations

```python
HELP_LIFEPLUS = {
    "MEMBER_MODEL": "members.Member",
    "MEMBER_USER_FIELD": "user",
    "MEMBER_ELIGIBILITY_HANDLER": "membership.services.is_active_member",
    "AUDIT_HANDLER": "audit.services.record_event",
    "NOTIFICATION_HANDLER": "notifications.services.notify_member",
    "PAYMENT_HANDLER": "payments.services.record_transaction",
    "MANAGEMENT_PERMISSION_HANDLER": "accounts.permissions.can_manage_help_lifeplus",
    "CONTRIBUTION_AMOUNT": "0.00",
}

# Required so migrations can serialize the configurable member relation.
HELP_LIFEPLUS_MEMBER_MODEL = HELP_LIFEPLUS["MEMBER_MODEL"]
```

Only `MEMBER_MODEL` is required. The default eligibility policy accepts an active, non-blacklisted member. All other handlers are optional; omitted audit, notification, and payment integrations log and allow the domain operation to continue. Handler contracts are:

- Eligibility: `(member) -> bool`
- Audit: keyword arguments `actor`, `action`, `instance`, `metadata`
- Notification: keyword arguments `member`, `event`, `context`
- Payment: keyword payload containing `payout`, `actor`, and `payment_reference`
- Management permission: keyword arguments `user`, `action`, `obj`

Money configuration must use strings or `Decimal`, never floats. Contribution amounts must be positive, and every stage must satisfy `net_payout = gross_amount - programme_deduction`.

## URLs

```python
from django.urls import include, path

urlpatterns += [
    path("help-lifeplus/", include("apps.hlp_ledgers.urls")),
    path("help-lifeplus/reports/", include("apps.hlp_reports.urls")),
    path("api/v1/help-lifeplus/", include("apps.hlp_api.urls")),
]
```

The API reuses Django's authenticated session and host users. It does not provide registration, login, or tokens. Management endpoints use the configured permission handler, defaulting to staff/admin users.

## Database setup

```bash
python manage.py migrate
python manage.py hlp_seed_stages
python manage.py hlp_queue_status
```

The migrations create only tables prefixed `hlp_`. The seed command creates missing stages and preserves existing configuration. Payout figures intentionally default to zero and must be configured in Django Admin before programme use.

## Dashboard components

Views may use `member_dashboard_data(request.user)` from `apps.hlp_ledgers.selectors`, then include any partial:

```django
{% include "help_lifeplus/components/ledger_summary.html" %}
{% include "help_lifeplus/components/stage_progress.html" %}
{% include "help_lifeplus/components/payout_summary.html" %}
{% include "help_lifeplus/components/recent_activity.html" %}
```

Ledger creation and all financial/progression mutations must call plugin services. Do not update progress, contribution, or payout records directly.
