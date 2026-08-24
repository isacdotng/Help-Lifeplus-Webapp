from django.contrib.auth.mixins import UserPassesTestMixin
from django.views.generic import ListView

from accounts.models import User

from .models import AuditLog


class AdminRequiredMixin(UserPassesTestMixin):
    """Duplicated per-app on purpose -- matches the existing pattern in
    loans/views.py and members/views.py rather than introducing a shared
    mixin module (see root CLAUDE.md: payment/admin logic is intentionally
    duplicated per-app in this codebase)."""

    def test_func(self):
        return self.request.user.is_authenticated and self.request.user.role == User.ADMIN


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
