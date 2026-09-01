# Audit Trail for Financial Actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a centralized "who did what, when" audit ledger for financial approval actions across `savings`, `loans`, and `members`, surface it in the admin dashboard/navigation, and cover it with tests end to end.

**Architecture:** A new `audit` Django app owns one model (`AuditLog`, with a generic FK to the approved/rejected/verified object) and two plain functions (`log_action`, `log_status_transition`). The five existing admin approval views/endpoints across `savings`, `loans`, and `members` each get a one-to-few-line explicit call to those functions — no signals, no middleware, no thread-locals. A new staff-only list view + template renders the ledger, linked from the admin sidebar nav and summarized on the admin dashboard.

**Tech Stack:** Django 5.1 (existing project), `django.contrib.contenttypes` (already installed), Django's test client + `TestCase`.

**Spec:** `docs/superpowers/specs/2026-08-24-audit-trail-design.md`

## Global Constraints

- Financial approval events only — no auth/login events, no general CRUD logging (per spec Scope section).
- Capture via explicit calls at the approval call sites, not `post_save` signals (per spec Architecture section — signals can't see `request.user` without extra plumbing).
- No detail view for individual `AuditLog` entries — each row is already a complete atomic fact (per spec Scope section).
- `migrations/` directories are git-ignored in this repo (see root `CLAUDE.md`) — run `makemigrations`/`migrate` locally as part of each task; do not hand-write migration files.
- No git repository exists in this working directory — commit steps below are written as `git add`/`git commit` per the standard plan format, but skip them (or tell the user) if `git status` still reports "not a git repository" when you reach them.
- Local Python has no project venv set up (`decouple` import fails on system Python) — Task 1 sets one up.
- `DATABASE_URL` in `.env` points at a remote Neon Postgres instance; `manage.py test` creates/drops a `test_<dbname>` database against it — this requires the configured role to have `CREATEDB`, which it already does (this project's existing tests already exercise this).

---

## Task 1: `audit` app scaffold — model, admin registration, project wiring

**Files:**
- Create: `audit/__init__.py`
- Create: `audit/apps.py`
- Create: `audit/models.py`
- Create: `audit/admin.py`
- Create: `audit/tests.py`
- Modify: `help_lifeplus/settings.py` (`INSTALLED_APPS`, ~line 40-60)
- Test: `audit/tests.py`

**Interfaces:**
- Produces: `audit.models.AuditLog` — fields `actor` (FK→`AUTH_USER_MODEL`, nullable), `action` (`CharField`, choices = `AuditLog.ACTION_CHOICES`), `content_type`/`object_id`/`target` (generic FK, nullable), `target_repr` (`CharField`), `description` (`TextField`, blank), `timestamp` (`DateTimeField`, auto). `Meta.ordering = ['-timestamp']`.

- [ ] **Step 1: Set up a local venv and confirm the existing test suite runs**

```bash
cd /Users/jay/Code/Django/Help-LifePlus-main
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py test loans.tests.VerifyGuarantorViewTests -v 2
```

Expected: all tests in that class PASS (this confirms `DATABASE_URL`/Neon test-database creation works before any new code is added). Keep this venv activated (`source .venv/bin/activate`) for every subsequent task's test/manage.py commands.

- [ ] **Step 2: Create the app package**

```bash
mkdir -p audit
touch audit/__init__.py
```

- [ ] **Step 3: Write `audit/apps.py`**

```python
from django.apps import AppConfig


class AuditConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'audit'
```

- [ ] **Step 4: Register the app in `INSTALLED_APPS`**

In `help_lifeplus/settings.py`, the current block (~line 40-60) reads:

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
    # "django.contrib.sites",
    "accounts.apps.AccountsConfig",
    "members.apps.MembersConfig",  # Use the custom app config
    "savings.apps.SavingsConfig",
    "loans.apps.LoansConfig",
    "mono.apps.MonoConfig",
    # "apis.apps.ApisConfig",
    'crispy_forms',
    'crispy_bootstrap5',
    'widget_tweaks',
    "herald",
]
```

Change the `"loans.apps.LoansConfig",` line to add the new app right after it:

```python
    "loans.apps.LoansConfig",
    "audit.apps.AuditConfig",
```

- [ ] **Step 5: Write the failing model test in `audit/tests.py`**

```python
from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import AuditLog

User = get_user_model()


class AuditLogModelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='audit_admin1',
            email='audit_admin1@example.com', password='pw12345',
        )

    def test_default_ordering_is_newest_first(self):
        first = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='A')
        second = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='B')
        self.assertEqual(list(AuditLog.objects.all()), [second, first])

    def test_str_includes_action_actor_and_target(self):
        entry = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='Jane Guarantor')
        self.assertIn('Jane Guarantor', str(entry))
        self.assertIn('Admin User', str(entry))

    def test_actor_survives_as_null_when_user_is_deleted(self):
        entry = AuditLog.objects.create(actor=self.admin, action='guarantor_verified', target_repr='X')
        self.admin.delete()
        entry.refresh_from_db()
        self.assertIsNone(entry.actor)
```

- [ ] **Step 6: Run the test to verify it fails**

```bash
python manage.py test audit -v 2
```

Expected: FAIL — `ModuleNotFoundError: No module named 'audit.models'` (or `ImportError`), since `audit/models.py` doesn't exist yet.

- [ ] **Step 7: Write `audit/models.py`**

```python
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models


class AuditLog(models.Model):
    """Centralized 'who did what, when' ledger for financial approval
    actions across savings/loans/members. See
    docs/superpowers/specs/2026-08-24-audit-trail-design.md."""

    ACTION_CHOICES = [
        ('savings_transaction_approved', 'Savings Transaction Approved'),
        ('savings_transaction_rejected', 'Savings Transaction Rejected'),
        ('loan_transaction_approved', 'Loan Transaction Approved'),
        ('loan_transaction_rejected', 'Loan Transaction Rejected'),
        ('loan_application_approved', 'Loan Application Approved'),
        ('loan_application_rejected', 'Loan Application Rejected'),
        ('guarantor_verified', 'Guarantor Verified'),
        ('membership_application_approved', 'Membership Application Approved'),
        ('membership_application_rejected', 'Membership Application Rejected'),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=50, choices=ACTION_CHOICES)
    content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    target = GenericForeignKey('content_type', 'object_id')
    target_repr = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        actor_name = self.actor.get_full_name() if self.actor else 'Unknown'
        return f"{self.get_action_display()} by {actor_name} on {self.target_repr}"
```

- [ ] **Step 8: Generate and run the migration**

```bash
python manage.py makemigrations audit
python manage.py migrate audit
```

Expected: a `0001_initial.py` migration is created and applied without errors.

- [ ] **Step 9: Run the test to verify it passes**

```bash
python manage.py test audit -v 2
```

Expected: PASS (3 tests).

- [ ] **Step 10: Add read-only Django-admin registration (matches this repo's convention of registering every model in `admin.py`)**

`audit/admin.py`:

```python
from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('timestamp', 'actor', 'action', 'target_repr')
    list_filter = ('action',)
    search_fields = ('target_repr', 'actor__email', 'description')
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
```

- [ ] **Step 11: Commit**

```bash
git add audit help_lifeplus/settings.py
git commit -m "feat(audit): add AuditLog model and audit app scaffold"
```

---

## Task 2: `audit.services` — `log_action` and `log_status_transition`

**Files:**
- Create: `audit/services.py`
- Test: `audit/tests.py` (append)

**Interfaces:**
- Consumes: `audit.models.AuditLog` (Task 1).
- Produces: `log_action(actor, action, target, description='') -> AuditLog` and `log_status_transition(actor, previous_status, obj, *, approved_action, rejected_action, description='') -> AuditLog | None` — both imported as `from audit.services import log_action, log_status_transition` by every later task.

- [ ] **Step 1: Write the failing tests**

Append to `audit/tests.py`:

```python
from .services import log_action, log_status_transition


class LogActionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='audit_admin2',
            email='audit_admin2@example.com', password='pw12345',
        )
        self.target = User.objects.create_user(
            first_name='Target', last_name='Member', username='audit_target1',
            email='audit_target1@example.com', password='pw12345',
        )

    def test_log_action_creates_entry_with_target_repr_snapshot(self):
        log_action(self.admin, 'guarantor_verified', self.target, description='note')

        entry = AuditLog.objects.get()
        self.assertEqual(entry.actor, self.admin)
        self.assertEqual(entry.action, 'guarantor_verified')
        self.assertEqual(entry.target, self.target)
        self.assertEqual(entry.target_repr, str(self.target))
        self.assertEqual(entry.description, 'note')


class LogStatusTransitionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='audit_admin3',
            email='audit_admin3@example.com', password='pw12345',
        )

    def test_logs_when_status_becomes_approved(self):
        self.admin.status = 'approved'  # duck-typed for this test; obj only needs .pk/.status
        log_status_transition(
            self.admin, 'pending', self.admin,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
        )
        self.assertEqual(AuditLog.objects.count(), 1)
        self.assertEqual(AuditLog.objects.get().action, 'loan_transaction_approved')

    def test_logs_when_status_becomes_rejected(self):
        self.admin.status = 'rejected'
        log_status_transition(
            self.admin, 'pending', self.admin,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
        )
        self.assertEqual(AuditLog.objects.get().action, 'loan_transaction_rejected')

    def test_no_op_when_status_unchanged(self):
        self.admin.status = 'pending'
        log_status_transition(
            self.admin, 'pending', self.admin,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
        )
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_no_op_when_new_status_is_neither_approved_nor_rejected(self):
        self.admin.status = 'disbursed'
        log_status_transition(
            self.admin, 'under_review', self.admin,
            approved_action='loan_application_approved',
            rejected_action='loan_application_rejected',
        )
        self.assertEqual(AuditLog.objects.count(), 0)
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python manage.py test audit -v 2
```

Expected: FAIL — `ImportError: cannot import name 'log_action' from 'audit.services'` (module doesn't exist yet).

- [ ] **Step 3: Write `audit/services.py`**

```python
from django.contrib.contenttypes.models import ContentType

from .models import AuditLog


def log_action(actor, action, target, description=''):
    """Create an AuditLog entry recording a financial approval action.

    `target` must be a saved model instance -- its ContentType and pk are
    stored, plus a frozen str(target) snapshot so the entry stays readable
    if the target row is later deleted.
    """
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        content_type=ContentType.objects.get_for_model(target),
        object_id=target.pk,
        target_repr=str(target),
        description=description,
    )


def log_status_transition(actor, previous_status, obj, *, approved_action, rejected_action, description=''):
    """Log obj's status transition, if it just became approved/rejected.

    No-ops if obj.status equals previous_status (nothing changed), or
    changed to any value other than 'approved'/'rejected'. Callers fetch
    previous_status from the DB before saving obj -- see the AdminTransaction/
    AdminLoanTransaction/AdminLoanApplication update views for the pattern.
    """
    if obj.status == previous_status:
        return None
    if obj.status == 'approved':
        return log_action(actor, approved_action, obj, description)
    if obj.status == 'rejected':
        return log_action(actor, rejected_action, obj, description)
    return None
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
python manage.py test audit -v 2
```

Expected: PASS (7 tests total in `audit`).

- [ ] **Step 5: Commit**

```bash
git add audit/services.py audit/tests.py
git commit -m "feat(audit): add log_action and log_status_transition helpers"
```

---

## Task 3: Admin Audit Log list view, URL, template, and nav link

**Files:**
- Create: `audit/views.py`
- Create: `audit/urls.py`
- Create: `templates/audit/admin/audit_log_list.html`
- Modify: `help_lifeplus/urls.py`
- Modify: `templates/includes/admin_nav.html`
- Test: `audit/tests.py` (append)

**Interfaces:**
- Consumes: `audit.models.AuditLog`, `audit.services.log_action` (Tasks 1-2).
- Produces: URL name `audit:admin_audit_log_list`, used by Task 9's dashboard link and by `admin_nav.html`.

- [ ] **Step 1: Write the failing tests**

Append to `audit/tests.py`:

```python
from django.urls import reverse

from .services import log_action


def make_staff_user(email, role=User.ADMIN, is_staff=True):
    user = User.objects.create_user(
        first_name='Test', last_name='User', username=email.split('@')[0],
        email=email, password='pw12345',
    )
    user.role = role
    user.is_active = True
    user.is_staff = is_staff
    user.save()
    return user


class AdminAuditLogListViewTests(TestCase):
    def setUp(self):
        self.admin = make_staff_user('audit_listadmin@example.com', role=User.ADMIN, is_staff=True)
        self.member = make_staff_user('audit_listmember@example.com', role=User.MEMBER, is_staff=False)
        log_action(self.admin, 'guarantor_verified', self.admin, description='first')
        log_action(self.admin, 'membership_application_approved', self.member, description='second')

    def test_non_admin_cannot_view_audit_log(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertNotEqual(response.status_code, 200)

    def test_anonymous_user_cannot_view_audit_log(self):
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertNotEqual(response.status_code, 200)

    def test_admin_sees_all_entries(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('audit:admin_audit_log_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['audit_logs']), 2)

    def test_filter_by_action(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('audit:admin_audit_log_list'), {'action': 'guarantor_verified'})
        entries = list(response.context['audit_logs'])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].action, 'guarantor_verified')
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python manage.py test audit -v 2
```

Expected: FAIL — `NoReverseMatch: 'audit' is not a registered namespace` (URL doesn't exist yet).

- [ ] **Step 3: Write `audit/views.py`**

```python
from django.contrib.auth.mixins import UserPassesTestMixin
from django.views.generic import ListView

from .models import AuditLog


class AdminRequiredMixin(UserPassesTestMixin):
    """Duplicated per-app on purpose -- matches the existing pattern in
    loans/views.py and members/views.py rather than introducing a shared
    mixin module (see root CLAUDE.md: payment/admin logic is intentionally
    duplicated per-app in this codebase)."""

    def test_func(self):
        return self.request.user.is_authenticated and self.request.user.role == 2


class AdminAuditLogListView(AdminRequiredMixin, ListView):
    model = AuditLog
    template_name = 'audit/admin/audit_log_list.html'
    context_object_name = 'audit_logs'
    paginate_by = 25

    def get_queryset(self):
        queryset = super().get_queryset().select_related('actor', 'content_type')
        action = self.request.GET.get('action')
        if action:
            queryset = queryset.filter(action=action)
        date_from = self.request.GET.get('date_from')
        if date_from:
            queryset = queryset.filter(timestamp__date__gte=date_from)
        date_to = self.request.GET.get('date_to')
        if date_to:
            queryset = queryset.filter(timestamp__date__lte=date_to)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Audit Log'
        context['action_choices'] = AuditLog.ACTION_CHOICES
        return context
```

- [ ] **Step 4: Write `audit/urls.py`**

```python
from django.urls import path

from . import views

app_name = 'audit'

urlpatterns = [
    path('admin/log/', views.AdminAuditLogListView.as_view(), name='admin_audit_log_list'),
]
```

- [ ] **Step 5: Wire it into the root URLconf**

In `help_lifeplus/urls.py`, the current `urlpatterns` block reads:

```python
urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('members/', include('members.urls')),
    path('savings/', include('savings.urls')),
    path('loans/', include('loans.urls')),
    path('mono/', include('mono.urls')),
    path('herald/', include('herald.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
```

Add one line after the `loans` include:

```python
    path('loans/', include('loans.urls')),
    path('audit/', include('audit.urls')),
```

- [ ] **Step 6: Run the tests to verify access-control tests pass but rendering still fails**

```bash
python manage.py test audit -v 2
```

Expected: `test_non_admin_cannot_view_audit_log` and `test_anonymous_user_cannot_view_audit_log` PASS; `test_admin_sees_all_entries` and `test_filter_by_action` FAIL with `TemplateDoesNotExist: audit/admin/audit_log_list.html`.

- [ ] **Step 7: Write `templates/audit/admin/audit_log_list.html`**

Follows the existing filter+table+pagination pattern from `templates/savings/admin/transaction_list.html`:

```html
{% extends '../../base.html' %}
{% load static %}

{% block title %}Admin Dashboard - Audit Log{% endblock title %}

{% block content %}
<div class="container-fluid bg-soft">
    <div class="row">
        <div class="col-12">
            {% include '../../includes/alerts.html' %}
            {% include '../../includes/admin_nav.html' %}

            <main class="content px-3 py-4">
                <div class="d-flex justify-content-between flex-wrap flex-md-nowrap align-items-center mb-4">
                    <div>
                        <nav aria-label="breadcrumb">
                            <ol class="breadcrumb breadcrumb-dark breadcrumb-transparent mb-2">
                                <li class="breadcrumb-item"><a href="{% url 'adminDashboard' %}"><span class="fas fa-home"></span></a></li>
                                <li class="breadcrumb-item"><a href="{% url 'adminDashboard' %}">Help-LifePlus</a></li>
                                <li class="breadcrumb-item active" aria-current="page">Audit Log</li>
                            </ol>
                        </nav>
                        <h2 class="h4 mb-0">Audit Log</h2>
                        <p class="mb-0">Financial approval actions taken by admins</p>
                    </div>
                </div>

                <!-- Filters -->
                <div class="card border-0 shadow-sm mb-4">
                    <div class="card-body">
                        <form method="get" class="row g-3 align-items-center">
                            <div class="col-12 col-sm-6 col-md-4">
                                <label class="form-label">Action</label>
                                <select name="action" class="form-select">
                                    <option value="">All Actions</option>
                                    {% for value, label in action_choices %}
                                    <option value="{{ value }}" {% if request.GET.action == value %}selected{% endif %}>{{ label }}</option>
                                    {% endfor %}
                                </select>
                            </div>
                            <div class="col-12 col-sm-6 col-md-4">
                                <label class="form-label">Date From</label>
                                <input type="date" name="date_from" class="form-control" value="{{ request.GET.date_from }}">
                            </div>
                            <div class="col-12 col-sm-6 col-md-4">
                                <label class="form-label">Date To</label>
                                <input type="date" name="date_to" class="form-control" value="{{ request.GET.date_to }}">
                            </div>
                            <div class="col-12 text-end">
                                <button type="submit" class="btn btn-primary">
                                    <i class="fas fa-filter me-2"></i>Apply Filters
                                </button>
                                <a href="{% url 'audit:admin_audit_log_list' %}" class="btn btn-light">
                                    <i class="fas fa-redo me-2"></i>Reset
                                </a>
                            </div>
                        </form>
                    </div>
                </div>

                <!-- Audit Log Table -->
                <div class="card border-0 shadow-sm">
                    <div class="card-body p-0">
                        <div class="table-responsive">
                            <table class="table table-hover mb-0">
                                <thead class="bg-light">
                                    <tr>
                                        <th class="border-0 text-muted px-4">When</th>
                                        <th class="border-0 text-muted">Admin</th>
                                        <th class="border-0 text-muted">Action</th>
                                        <th class="border-0 text-muted">Target</th>
                                        <th class="border-0 text-muted">Details</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {% for entry in audit_logs %}
                                    <tr>
                                        <td class="px-4">{{ entry.timestamp|date:"M d, Y H:i" }}</td>
                                        <td>{{ entry.actor.get_full_name|default:"Unknown" }}</td>
                                        <td><span class="badge bg-primary-soft text-primary">{{ entry.get_action_display }}</span></td>
                                        <td class="text-muted">{{ entry.target_repr }}</td>
                                        <td class="text-muted">{{ entry.description|default:"—" }}</td>
                                    </tr>
                                    {% empty %}
                                    <tr>
                                        <td colspan="5" class="text-center py-5">
                                            <div class="text-muted">
                                                <i class="fas fa-inbox fa-3x mb-3"></i>
                                                <p class="mb-0">No audit log entries found</p>
                                            </div>
                                        </td>
                                    </tr>
                                    {% endfor %}
                                </tbody>
                            </table>
                        </div>

                        {% if audit_logs.paginator.num_pages > 1 %}
                        <div class="px-4 py-3 border-top">
                            <nav>
                                <ul class="pagination mb-0 justify-content-center">
                                    {% if audit_logs.has_previous %}
                                    <li class="page-item">
                                        <a class="page-link" href="?page={{ audit_logs.previous_page_number }}{% if request.GET.action %}&action={{ request.GET.action }}{% endif %}">
                                            <i class="fas fa-angle-left"></i>
                                        </a>
                                    </li>
                                    {% endif %}
                                    {% if audit_logs.has_next %}
                                    <li class="page-item">
                                        <a class="page-link" href="?page={{ audit_logs.next_page_number }}{% if request.GET.action %}&action={{ request.GET.action }}{% endif %}">
                                            <i class="fas fa-angle-right"></i>
                                        </a>
                                    </li>
                                    {% endif %}
                                </ul>
                            </nav>
                        </div>
                        {% endif %}
                    </div>
                </div>
            </main>
        </div>
    </div>
</div>

<style>
    .bg-primary-soft { background-color: rgba(13, 110, 253, 0.1); }
    .table > :not(caption) > * > * { padding: 1rem 0.75rem; }
    .page-link { width: 36px; height: 36px; display: flex; align-items: center; justify-content: center; padding: 0; margin: 0 3px; border-radius: 50% !important; font-size: 0.875rem; border: none; }
    .page-link:hover { background-color: var(--bs-primary); color: white; }
</style>
{% endblock content %}
```

- [ ] **Step 8: Add the sidebar nav link**

In `templates/includes/admin_nav.html`, the Membership dropdown block currently reads:

```html
            <li class="nav-item dropdown {% if section == 'members' %} active {%endif%}">
                <a class="nav-link dropdown-toggle" href="#" id="navbarDropdown" role="" data-toggle="dropdown" aria-haspopup="true" aria-expanded="false" style="outline: none;">
                    <span class="sidebar-icon"><span class="fas fa-users"></span></span> <span>Membership</span>
                </a>
                <div class="dropdown-menu" aria-labelledby="navbarDropdown">
                    <a class="dropdown-item" href="{% url 'members:admin_member_list' %}">Members</a>
                    <a class="dropdown-item" href="{% url 'members:admin_application_list' %}">Members Application</a>
                </div>
            </li>

            <li class="nav-item {% if section == 'payments' %} active {%endif%}">
                <a href="{% url 'mono:mono_connect' %}" class="nav-link">
```

Insert a new `<li>` between the Membership dropdown's closing `</li>` and the Mono Connect item:

```html
            </li>

            <li class="nav-item {% if section == 'audit' %} active {%endif%}">
                <a href="{% url 'audit:admin_audit_log_list' %}" class="nav-link">
                    <span class="sidebar-icon"><span class="fas fa-clipboard-list"></span></span> <span>Audit Log</span>
                </a>
            </li>

            <li class="nav-item {% if section == 'payments' %} active {%endif%}">
                <a href="{% url 'mono:mono_connect' %}" class="nav-link">
```

- [ ] **Step 9: Run the tests to verify they pass**

```bash
python manage.py test audit -v 2
```

Expected: PASS (11 tests total in `audit`).

- [ ] **Step 10: Manual smoke check in the browser**

```bash
python manage.py runserver
```

Log in as an admin user and visit `/audit/admin/log/` — confirm the sidebar now shows "Audit Log" and the page renders (empty state is fine at this point, since no approval views are instrumented yet).

- [ ] **Step 11: Commit**

```bash
git add audit/views.py audit/urls.py templates/audit templates/includes/admin_nav.html help_lifeplus/urls.py audit/tests.py
git commit -m "feat(audit): add admin audit log list view, URL, template, and nav link"
```

---

## Task 4: Instrument guarantor verification

**Files:**
- Modify: `loans/views.py` (imports ~line 1-24; `VerifyGuarantorView.post` ~line 809-823)
- Test: `loans/tests.py` (append)

**Interfaces:**
- Consumes: `audit.services.log_action`, `audit.services.log_status_transition` (Task 2) — this task imports both since Tasks 7-8 (later, same file) rely on the import already being present.

- [ ] **Step 1: Write the failing test**

Append to `loans/tests.py` (reuses `make_user`/`make_application` helpers already defined near the top of that file):

```python
from audit.models import AuditLog


class VerifyGuarantorAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('guarantor_audit_admin@example.com', role=User.ADMIN, is_staff=True)
        self.borrower = make_user('guarantor_audit_borrower@example.com')
        self.application = make_application(self.borrower)
        self.guarantor = Guarantor.objects.create(
            full_name='Audit Guarantor', email='audit.g@example.com', phone_number='+2348011111112',
            relationship='Sister', occupation='Trader', address='addr',
            loan_application=self.application,
        )

    def test_verifying_a_guarantor_creates_an_audit_log_entry(self):
        self.client.force_login(self.admin)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        self.client.post(url)

        entry = AuditLog.objects.get(action='guarantor_verified')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn('Audit Guarantor', entry.target_repr)

    def test_reverifying_does_not_create_a_second_entry(self):
        self.client.force_login(self.admin)
        url = reverse('loans:admin_verify_guarantor', args=[self.guarantor.pk])
        self.client.post(url)
        self.client.post(url)

        self.assertEqual(AuditLog.objects.filter(action='guarantor_verified').count(), 1)
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
python manage.py test loans.tests.VerifyGuarantorAuditLogTests -v 2
```

Expected: FAIL — `AuditLog.DoesNotExist` (no entry created yet).

- [ ] **Step 3: Add the import**

In `loans/views.py`, the import block currently ends with:

```python
from .forms import (
    LoanApplicationForm, GuarantorForm, GuarantorFormSet, LoanRepaymentForm,
    LoanApplicationForm2, LoanForm, LoanTransactionForm
)

logger = logging.getLogger(__name__)
```

Add one line before `logger = ...`:

```python
from .forms import (
    LoanApplicationForm, GuarantorForm, GuarantorFormSet, LoanRepaymentForm,
    LoanApplicationForm2, LoanForm, LoanTransactionForm
)
from audit.services import log_action, log_status_transition

logger = logging.getLogger(__name__)
```

- [ ] **Step 4: Instrument `VerifyGuarantorView.post`**

Current code:

```python
    def post(self, request, pk):
        guarantor = get_object_or_404(Guarantor, pk=pk)
        if not guarantor.has_verified:
            guarantor.has_verified = True
            guarantor.verification_date = timezone.now()
            guarantor.verified_by = request.user
            guarantor.save()
            messages.success(request, f'{guarantor.full_name} has been verified.')
        else:
            messages.info(request, f'{guarantor.full_name} was already verified.')
        return redirect('loans:admin_application_detail', pk=guarantor.loan_application_id)
```

New code:

```python
    def post(self, request, pk):
        guarantor = get_object_or_404(Guarantor, pk=pk)
        if not guarantor.has_verified:
            guarantor.has_verified = True
            guarantor.verification_date = timezone.now()
            guarantor.verified_by = request.user
            guarantor.save()
            log_action(
                request.user, 'guarantor_verified', guarantor,
                description=f'Guarantor for loan application #{guarantor.loan_application_id}',
            )
            messages.success(request, f'{guarantor.full_name} has been verified.')
        else:
            messages.info(request, f'{guarantor.full_name} was already verified.')
        return redirect('loans:admin_application_detail', pk=guarantor.loan_application_id)
```

- [ ] **Step 5: Run the test to verify it passes**

```bash
python manage.py test loans.tests.VerifyGuarantorAuditLogTests loans.tests.VerifyGuarantorViewTests -v 2
```

Expected: PASS (5 tests: 2 new + 3 pre-existing, confirming this change didn't regress the existing guarantor-verification behavior).

- [ ] **Step 6: Commit**

```bash
git add loans/views.py loans/tests.py
git commit -m "feat(audit): log guarantor verification to the audit trail"
```

---

## Task 5: Instrument membership application approve/reject

**Files:**
- Modify: `members/views.py` (imports ~line 1-20; `review_application` ~line 167-209)
- Test: `members/tests.py` (append)

**Interfaces:**
- Consumes: `audit.services.log_action` (Task 2).

- [ ] **Step 1: Write the failing tests**

Append to `members/tests.py`:

```python
from audit.models import AuditLog


class ReviewApplicationAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('audit_review_admin@example.com', role=User.ADMIN, is_staff=True)
        self.applicant = make_user('audit_review_applicant@example.com')
        self.application = make_application(self.applicant)
        PaymentVerification.objects.create(
            application=self.application, payment_type='REGISTRATION', amount=Decimal('1000'),
            payment_proof=make_image('reg.png'), verified=False,
        )
        PaymentVerification.objects.create(
            application=self.application, payment_type='WELFARE', amount=Decimal('1000'),
            payment_proof=make_image('welfare.png'), verified=False,
        )

    def test_approving_logs_action_with_payment_verification_summary(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        self.client.post(url, {'action': 'approve'})

        entry = AuditLog.objects.get(action='membership_application_approved')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn(self.application.application_number, entry.target_repr)
        self.assertIn('2 payment(s) verified', entry.description)
        self.assertIn('REGISTRATION', entry.description)
        self.assertIn('WELFARE', entry.description)

    def test_rejecting_logs_action_with_reason(self):
        self.client.force_login(self.admin)
        url = reverse('members:review_application', args=[self.application.id])
        self.client.post(url, {'action': 'reject', 'rejection_reason': 'Incomplete documents'})

        entry = AuditLog.objects.get(action='membership_application_rejected')
        self.assertEqual(entry.actor, self.admin)
        self.assertIn('Incomplete documents', entry.description)
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python manage.py test members.tests.ReviewApplicationAuditLogTests -v 2
```

Expected: FAIL — `AuditLog.DoesNotExist`.

- [ ] **Step 3: Add the import**

In `members/views.py`, the import block currently starts:

```python
from django.http import HttpResponse, JsonResponse
from django.db import IntegrityError, models
from django.core.paginator import Paginator
from django.shortcuts import render, get_object_or_404, redirect
from django.views.generic import DetailView, CreateView
from django.urls import reverse_lazy
from .models import Member, MembershipApplication, PaymentVerification
```

Add one line after the `.models` import:

```python
from .models import Member, MembershipApplication, PaymentVerification
from audit.services import log_action
```

- [ ] **Step 4: Instrument `review_application`**

Current code (the `POST` branch):

```python
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'approve':
            # Verify any payment proofs still awaiting verification (e.g.
            # entered via the admin inline) before approving.
            for payment in PaymentVerification.objects.filter(application=application, verified=False):
                payment.verified = True
                payment.verified_by = request.user
                payment.verification_date = timezone.now()
                payment.verification_notes = payment.verification_notes or 'Verified during application approval'
                payment.save()

            # Each payment.save() above may have updated payment_completed
            # via the post_save signal; reload before overwriting the row.
            application.refresh_from_db()

            # Update application status
            application.status = 'APPROVED'
            application.approval_date = timezone.now()
            application.save()

            # The Member object will be created by the signal handler
            # No need to create it here

            messages.success(request, 'Application approved, payments verified, and member profile created.')
        elif action == 'reject':
            application.status = 'REJECTED'
            application.rejection_reason = request.POST.get('rejection_reason', '')
            application.save()
            messages.success(request, 'Application rejected.')

        return redirect('members:review_applications')
```

New code:

```python
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'approve':
            verified_payment_types = list(
                PaymentVerification.objects.filter(application=application, verified=False)
                .values_list('payment_type', flat=True)
            )

            # Verify any payment proofs still awaiting verification (e.g.
            # entered via the admin inline) before approving.
            for payment in PaymentVerification.objects.filter(application=application, verified=False):
                payment.verified = True
                payment.verified_by = request.user
                payment.verification_date = timezone.now()
                payment.verification_notes = payment.verification_notes or 'Verified during application approval'
                payment.save()

            # Each payment.save() above may have updated payment_completed
            # via the post_save signal; reload before overwriting the row.
            application.refresh_from_db()

            # Update application status
            application.status = 'APPROVED'
            application.approval_date = timezone.now()
            application.save()

            # The Member object will be created by the signal handler
            # No need to create it here

            description = f'Membership application {application.application_number} for {application.full_name}'
            if verified_payment_types:
                description += f'; {len(verified_payment_types)} payment(s) verified: ' + ', '.join(verified_payment_types)
            log_action(request.user, 'membership_application_approved', application, description=description)

            messages.success(request, 'Application approved, payments verified, and member profile created.')
        elif action == 'reject':
            application.status = 'REJECTED'
            application.rejection_reason = request.POST.get('rejection_reason', '')
            application.save()
            log_action(
                request.user, 'membership_application_rejected', application,
                description=f'Membership application {application.application_number} for {application.full_name}: {application.rejection_reason}',
            )
            messages.success(request, 'Application rejected.')

        return redirect('members:review_applications')
```

- [ ] **Step 5: Run the tests to verify they pass**

```bash
python manage.py test members.tests.ReviewApplicationAuditLogTests members.tests.ReviewApplicationApprovalTests -v 2
```

Expected: PASS (4 tests: 2 new + 2 pre-existing).

- [ ] **Step 6: Commit**

```bash
git add members/views.py members/tests.py
git commit -m "feat(audit): log membership application approve/reject to the audit trail"
```

---

## Task 6: Instrument savings transaction approve/reject

**Files:**
- Modify: `savings/views.py` (imports ~line 1-22; `AdminTransactionUpdateView.form_valid` ~line 524-541)
- Test: `savings/tests.py` (append)

**Interfaces:**
- Consumes: `audit.services.log_status_transition` (Task 2).

- [ ] **Step 1: Write the failing tests**

Append to `savings/tests.py`:

```python
from audit.models import AuditLog


class AdminTransactionUpdateAuditLogTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            first_name='Admin', last_name='User', username='savings_audit_admin',
            email='savings_audit_admin@example.com', password='pw12345', is_staff=True,
        )
        self.member = get_user_model().objects.create_user(
            first_name='Test', last_name='Member', username='savings_audit_member',
            email='savings_audit_member@example.com', password='password',
        )
        account = PaymentAccount.objects.create(
            plan_type='Special', account_name='Help-LifePlus',
            account_number='0123456780', bank_name='Test Bank'
        )
        self.plan = SavingsPlan.objects.create(
            user=self.member, plan_type='Special', payment_account=account
        )
        self.transaction = SavingsTransaction.objects.create(
            savings_plan=self.plan, transaction_type='deposit',
            amount=Decimal('100.00'), reference_number='AUDIT-DEP-1',
        )
        self.client.force_login(self.admin)

    def test_approving_a_transaction_logs_an_audit_entry(self):
        url = reverse('savings:admin_transaction_update', args=[self.transaction.pk])
        self.client.post(url, {'status': 'approved', 'description': 'ok'})

        entry = AuditLog.objects.get(action='savings_transaction_approved')
        self.assertIn('AUDIT-DEP-1', entry.target_repr)

    def test_rejecting_a_transaction_logs_an_audit_entry(self):
        url = reverse('savings:admin_transaction_update', args=[self.transaction.pk])
        self.client.post(url, {'status': 'rejected', 'description': 'no'})

        self.assertTrue(AuditLog.objects.filter(action='savings_transaction_rejected').exists())

    def test_editing_description_without_changing_status_does_not_log(self):
        url = reverse('savings:admin_transaction_update', args=[self.transaction.pk])
        self.client.post(url, {'status': 'pending', 'description': 'still pending'})

        self.assertFalse(AuditLog.objects.exists())
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python manage.py test savings.tests.AdminTransactionUpdateAuditLogTests -v 2
```

Expected: FAIL — `AuditLog.DoesNotExist` for the first two tests.

- [ ] **Step 3: Add the import**

In `savings/views.py`, the import block currently ends with:

```python
from .utils import generate_savings_receipt_pdf
from django.contrib.auth.mixins import UserPassesTestMixin

# Set up logger
```

Add one line before `# Set up logger`:

```python
from .utils import generate_savings_receipt_pdf
from django.contrib.auth.mixins import UserPassesTestMixin
from audit.services import log_status_transition

# Set up logger
```

- [ ] **Step 4: Instrument `AdminTransactionUpdateView.form_valid`**

Current code:

```python
    def form_valid(self, form):
        response = super().form_valid(form)
        if self.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'message': self.success_message
            })
        messages.success(self.request, self.success_message)
        return response
```

New code:

```python
    def form_valid(self, form):
        previous_status = SavingsTransaction.objects.filter(pk=self.object.pk).values_list(
            'status', flat=True
        ).first()
        response = super().form_valid(form)
        log_status_transition(
            self.request.user, previous_status, self.object,
            approved_action='savings_transaction_approved',
            rejected_action='savings_transaction_rejected',
            description=f'{self.object.get_transaction_type_display()} of ₦{self.object.amount} for {self.object.savings_plan.user.get_full_name()}',
        )
        if self.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'message': self.success_message
            })
        messages.success(self.request, self.success_message)
        return response
```

Note: `SavingsTransaction` is already available in this file via the `from .models import *` import at the top — no new model import needed.

- [ ] **Step 5: Run the tests to verify they pass**

```bash
python manage.py test savings.tests -v 2
```

Expected: PASS (all tests in `savings.tests`, including the pre-existing `SavingsTransactionTests` and `PaystackCallbackViewTests`, confirming no regression).

- [ ] **Step 6: Commit**

```bash
git add savings/views.py savings/tests.py
git commit -m "feat(audit): log savings transaction approve/reject to the audit trail"
```

---

## Task 7: Instrument loan transaction (disbursement/repayment) approve/reject

**Files:**
- Modify: `loans/views.py` (`AdminLoanTransactionUpdateView.form_valid` ~line 865-883)
- Test: `loans/tests.py` (append)

**Interfaces:**
- Consumes: `audit.services.log_status_transition` (already imported into `loans/views.py` in Task 4).

- [ ] **Step 1: Write the failing tests**

Append to `loans/tests.py`:

```python
class AdminLoanTransactionUpdateAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('loantx_audit_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('loantx_audit_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.loan = Loan.objects.create(
            user=self.user, application=self.application, loan_plan=self.loan_plan,
            loan_amount=Decimal('20000'), monthly_payment=Decimal('1000'),
            total_payable=Decimal('22000'), final_payment_date='2027-01-01',
        )
        self.transaction = LoanTransaction.objects.create(
            loan=self.loan, transaction_type='repayment', amount=Decimal('1000'),
            reference_number='AUDIT-REPAY-1',
        )
        self.client.force_login(self.admin)

    def test_approving_a_loan_transaction_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_transaction_update', args=[self.loan.pk, self.transaction.pk])
        data = {
            'transaction_type': 'repayment', 'amount': '1000', 'payment_method': 'bank_transfer',
            'reference_number': self.transaction.reference_number, 'description': '', 'status': 'approved',
        }
        self.client.post(url, data)

        entry = AuditLog.objects.get(action='loan_transaction_approved')
        self.assertIn('AUDIT-REPAY-1', entry.target_repr)

    def test_rejecting_a_loan_transaction_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_transaction_update', args=[self.loan.pk, self.transaction.pk])
        data = {
            'transaction_type': 'repayment', 'amount': '1000', 'payment_method': 'bank_transfer',
            'reference_number': self.transaction.reference_number, 'description': '', 'status': 'rejected',
        }
        self.client.post(url, data)

        self.assertTrue(AuditLog.objects.filter(action='loan_transaction_rejected').exists())
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python manage.py test loans.tests.AdminLoanTransactionUpdateAuditLogTests -v 2
```

Expected: FAIL — `AuditLog.DoesNotExist`.

- [ ] **Step 3: Instrument `AdminLoanTransactionUpdateView.form_valid`**

Current code:

```python
    def form_valid(self, form):
        if form.instance.status == 'approved' and not form.instance.approved_by:
            form.instance.approved_by = self.request.user
        response = super().form_valid(form)
        if is_ajax_request(self.request):
            return JsonResponse({'success': True})
        return response
```

New code:

```python
    def form_valid(self, form):
        if form.instance.status == 'approved' and not form.instance.approved_by:
            form.instance.approved_by = self.request.user
        previous_status = LoanTransaction.objects.filter(pk=self.object.pk).values_list(
            'status', flat=True
        ).first()
        response = super().form_valid(form)
        log_status_transition(
            self.request.user, previous_status, self.object,
            approved_action='loan_transaction_approved',
            rejected_action='loan_transaction_rejected',
            description=f'{self.object.get_transaction_type_display()} of ₦{self.object.amount} for {self.object.loan.user.get_full_name()}',
        )
        if is_ajax_request(self.request):
            return JsonResponse({'success': True})
        return response
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
python manage.py test loans.tests.AdminLoanTransactionUpdateAuditLogTests loans.tests.AdminUpdateViewAjaxTests -v 2
```

Expected: PASS (all tests in both classes, confirming no regression on the existing AJAX update behavior).

- [ ] **Step 5: Commit**

```bash
git add loans/views.py loans/tests.py
git commit -m "feat(audit): log loan transaction approve/reject to the audit trail"
```

---

## Task 8: Instrument loan application approve/reject

**Files:**
- Modify: `loans/views.py` (`AdminLoanApplicationUpdateView.form_valid` ~line 826-845)
- Test: `loans/tests.py` (append)

**Interfaces:**
- Consumes: `audit.services.log_status_transition` (already imported into `loans/views.py` in Task 4).

- [ ] **Step 1: Write the failing tests**

Append to `loans/tests.py`:

```python
class AdminLoanApplicationUpdateAuditLogTests(TestCase):
    def setUp(self):
        self.admin = make_user('loanapp_audit_admin@example.com', role=User.ADMIN, is_staff=True)
        self.user = make_user('loanapp_audit_borrower@example.com')
        self.tenure = make_tenure()
        self.loan_plan = make_loan_plan(self.user, tenure=self.tenure)
        self.application = make_application(self.user, loan_plan=self.loan_plan, tenure=self.tenure)
        self.client.force_login(self.admin)

    def test_approving_a_loan_application_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'approved', 'review_notes': '',
        }
        self.client.post(url, data)

        entry = AuditLog.objects.get(action='loan_application_approved')
        self.assertEqual(entry.actor, self.admin)

    def test_rejecting_a_loan_application_logs_an_audit_entry(self):
        url = reverse('loans:admin_loan_update', args=[self.application.pk])
        data = {
            'loan_plan': self.loan_plan.pk, 'loan_amount': '20000', 'tenure': self.tenure.pk,
            'purpose': 'business', 'status': 'rejected', 'review_notes': 'insufficient collateral',
        }
        self.client.post(url, data)

        self.assertTrue(AuditLog.objects.filter(action='loan_application_rejected').exists())
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python manage.py test loans.tests.AdminLoanApplicationUpdateAuditLogTests -v 2
```

Expected: FAIL — `AuditLog.DoesNotExist`.

- [ ] **Step 3: Instrument `AdminLoanApplicationUpdateView.form_valid`**

Current code:

```python
    def form_valid(self, form):
        form.instance.reviewed_by = self.request.user
        response = super().form_valid(form)
        if is_ajax_request(self.request):
            return JsonResponse({'success': True})
        return response
```

New code:

```python
    def form_valid(self, form):
        form.instance.reviewed_by = self.request.user
        previous_status = LoanApplication.objects.filter(pk=self.object.pk).values_list(
            'status', flat=True
        ).first()
        response = super().form_valid(form)
        log_status_transition(
            self.request.user, previous_status, self.object,
            approved_action='loan_application_approved',
            rejected_action='loan_application_rejected',
            description=f'Loan application for ₦{self.object.loan_amount} by {self.object.user.get_full_name()}',
        )
        if is_ajax_request(self.request):
            return JsonResponse({'success': True})
        return response
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
python manage.py test loans.tests -v 2
```

Expected: PASS — the full `loans.tests` module, confirming every task in this plan that touched `loans/views.py` (Tasks 4, 7, 8) still passes together with all pre-existing tests in that file.

- [ ] **Step 5: Commit**

```bash
git add loans/views.py loans/tests.py
git commit -m "feat(audit): log loan application approve/reject to the audit trail"
```

---

## Task 9: Admin dashboard "Recent Activity" card

**Files:**
- Modify: `accounts/views.py` (imports ~line 1-20; `adminDashboard` context dict ~line 482-506)
- Modify: `templates/accounts/adminDashboard.html` (~line 200, right after the Charts Row closes)
- Test: `accounts/tests.py` (create if it doesn't exist as a real test module, or append — check first)

**Interfaces:**
- Consumes: `audit.models.AuditLog` (Task 1).

- [ ] **Step 1: Check whether `accounts/tests.py` already has real tests or is still Django's boilerplate**

```bash
cat accounts/tests.py
```

If it's the unedited `from django.test import TestCase  # Create your tests here.` boilerplate (per root `CLAUDE.md`, this is expected for `accounts`), replace its contents entirely in Step 2 rather than appending. If it already has real test classes, append instead.

- [ ] **Step 2: Write the failing test**

```python
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from audit.services import log_action

User = get_user_model()


class AdminDashboardRecentActivityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='dashboard_admin',
            email='dashboard_admin@example.com', password='pw12345',
        )
        self.admin.role = User.ADMIN
        self.admin.is_active = True
        self.admin.is_staff = True
        self.admin.save()
        log_action(self.admin, 'guarantor_verified', self.admin, description='seed entry')
        self.client.force_login(self.admin)

    def test_dashboard_context_includes_recent_activity(self):
        response = self.client.get(reverse('adminDashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['recent_activity']), 1)
        self.assertContains(response, 'Recent Activity')

    def test_dashboard_renders_with_no_activity_yet(self):
        from audit.models import AuditLog
        AuditLog.objects.all().delete()
        response = self.client.get(reverse('adminDashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No activity recorded yet')
```

Confirm the URL name: `grep -n "name='adminDashboard'" accounts/urls.py members/urls.py` — this plan assumes it's `adminDashboard` (used throughout the templates already read, e.g. `{% url 'adminDashboard' %}` in `transaction_list.html`); if the grep shows a different registered name, use that name in the test instead.

- [ ] **Step 3: Run the test to verify it fails**

```bash
python manage.py test accounts.tests.AdminDashboardRecentActivityTests -v 2
```

Expected: FAIL — `KeyError: 'recent_activity'` (context var doesn't exist yet).

- [ ] **Step 4: Add the import**

In `accounts/views.py`, the import block currently includes:

```python
from members.models import Member, MembershipApplication
from savings.models import SavingsTransaction, SavingsPlan
from loans.models import LoanTransaction, Loan, LoanApplication
```

Add one line after it:

```python
from members.models import Member, MembershipApplication
from savings.models import SavingsTransaction, SavingsPlan
from loans.models import LoanTransaction, Loan, LoanApplication
from audit.models import AuditLog
```

- [ ] **Step 5: Add `recent_activity` to the dashboard context**

In `accounts/views.py`, the `adminDashboard` view's context dict currently reads:

```python
    context = {
        # Chart data
        'monthly_labels': json.dumps(months),
        'monthly_savings': json.dumps(savings_data),
        'monthly_loans': json.dumps(loans_data),
        'savings_types': json.dumps(savings_types),
        'savings_amounts': json.dumps([float(amount) for amount in savings_amounts]),
        'loan_paid': float(total_paid),
        'loan_remaining': float(loan_remaining),

        # Summary cards
        'total_savings': float(total_savings),
        'total_loans': float(total_loan_amount),
        'loan_balance': float(loan_remaining),

        # Member statistics
        'total_members': total_members,
        'active_members': active_members,
        'pending_applications': pending_applications,

        # Additional admin statistics
        'pending_withdrawals': pending_withdrawals,
        'pending_loans': pending_loans,

        'debug': True,
    }

    return render(request, 'accounts/adminDashboard.html', context)
```

Add `recent_activity` after the "Additional admin statistics" block:

```python
        # Additional admin statistics
        'pending_withdrawals': pending_withdrawals,
        'pending_loans': pending_loans,

        # Audit trail
        'recent_activity': AuditLog.objects.select_related('actor')[:8],

        'debug': True,
    }
```

- [ ] **Step 6: Add the "Recent Activity" card to the template**

In `templates/accounts/adminDashboard.html`, the Charts Row currently closes right before a `<style>` block:

```html
                            </div>
                        </div>
                    </div>
                </div>

                <style>
                    .content {
```

Insert a new row between the Charts Row's closing `</div>` and the `<style>` block:

```html
                            </div>
                        </div>
                    </div>
                </div>

                <!-- Recent Activity -->
                <div class="row g-4 mt-1">
                    <div class="col-12">
                        <div class="card border-0 shadow-sm">
                            <div class="card-header bg-white py-3 d-flex justify-content-between align-items-center">
                                <h5 class="mb-0">Recent Activity</h5>
                                <a href="{% url 'audit:admin_audit_log_list' %}" class="btn btn-sm btn-light">View All</a>
                            </div>
                            <div class="card-body p-0">
                                <div class="table-responsive">
                                    <table class="table table-hover mb-0">
                                        <thead class="bg-light">
                                            <tr>
                                                <th class="border-0 text-muted px-4">When</th>
                                                <th class="border-0 text-muted">Admin</th>
                                                <th class="border-0 text-muted">Action</th>
                                                <th class="border-0 text-muted">Details</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {% for entry in recent_activity %}
                                            <tr>
                                                <td class="px-4">{{ entry.timestamp|date:"M d, Y H:i" }}</td>
                                                <td>{{ entry.actor.get_full_name|default:"Unknown" }}</td>
                                                <td>{{ entry.get_action_display }}</td>
                                                <td class="text-muted">{{ entry.target_repr }}</td>
                                            </tr>
                                            {% empty %}
                                            <tr>
                                                <td colspan="4" class="text-center py-4 text-muted">No activity recorded yet</td>
                                            </tr>
                                            {% endfor %}
                                        </tbody>
                                    </table>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>

                <style>
                    .content {
```

- [ ] **Step 7: Run the test to verify it passes**

```bash
python manage.py test accounts.tests.AdminDashboardRecentActivityTests -v 2
```

Expected: PASS (2 tests).

- [ ] **Step 8: Run the full project test suite as a final regression check**

```bash
python manage.py test
```

Expected: every test across `accounts`, `members`, `savings`, `loans`, `audit` PASSES — this is the "end to back" confirmation that the whole feature (model, services, view, all 5 instrumented call sites, dashboard) works together without breaking existing behavior.

- [ ] **Step 9: Manual smoke check in the browser**

```bash
python manage.py runserver
```

As an admin: approve a pending savings transaction, approve/reject a loan transaction, approve/reject a loan application, verify a guarantor, and approve/reject a membership application. After each, confirm a new row appears in both the dashboard's "Recent Activity" card and `/audit/admin/log/`, with the correct actor, action label, and target.

- [ ] **Step 10: Commit**

```bash
git add accounts/views.py accounts/tests.py templates/accounts/adminDashboard.html
git commit -m "feat(audit): surface recent audit trail activity on the admin dashboard"
```

---

## After this plan

Once all 9 tasks are complete and `python manage.py test` passes in full, the audit trail feature is done, tested end to end, and wired into the admin dashboard/navigation. The next step (per the original request) is a UI/UX review pass over the broader Django templates — that is a separate, non-code-writing task and is out of scope for this plan.
