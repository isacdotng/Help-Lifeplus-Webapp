from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView, ListView, TemplateView

from .models import Ledger
from .selectors import ledgers_for_user, member_dashboard_data


class LedgerListView(LoginRequiredMixin, ListView):
    template_name = "help_lifeplus/ledgers/list.html"
    context_object_name = "ledgers"

    def get_queryset(self):
        return ledgers_for_user(self.request.user)


class LedgerDetailView(LoginRequiredMixin, DetailView):
    template_name = "help_lifeplus/ledgers/detail.html"
    context_object_name = "ledger"

    def get_queryset(self):
        return ledgers_for_user(self.request.user).prefetch_related("stage_progress", "payouts")


class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = "help_lifeplus/ledgers/dashboard.html"

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **member_dashboard_data(self.request.user)}
