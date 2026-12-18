from itertools import islice

from django.contrib import messages
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, FormView, ListView, TemplateView

from apps.hlp_contributions.models import Contribution
from apps.hlp_contributions.selectors import eligible_fifo_queue
from apps.hlp_contributions.services import allocate_contribution
from apps.hlp_core.conf import contribution_amount
from apps.hlp_core.exceptions import HelpLifePlusError
from apps.hlp_core.services import has_management_permission, is_member_eligible
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.services import approve_payout, mark_payout_paid, reject_payout

from .forms import CreateLedgerForm, RecordContributionForm
from .models import Ledger
from .selectors import ledgers_for_user, management_analytics, member_dashboard_data
from .services import create_ledger


class MemberPageMixin(LoginRequiredMixin):
    extra_context = {"section": "help_lifeplus"}


class ManagementRequiredMixin(UserPassesTestMixin):
    extra_context = {"section": "help_lifeplus", "hlp_management_page": True}

    def test_func(self):
        return has_management_permission(self.request.user, action="view_management")

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "manual_enrollment_enabled": not getattr(settings, "HELP_LIFEPLUS_ENROLLMENT_REQUIRED", True)}


class LedgerListView(MemberPageMixin, ListView):
    template_name = "help_lifeplus/ledgers/list.html"
    context_object_name = "ledgers"
    paginate_by = 25

    def get_queryset(self):
        return ledgers_for_user(self.request.user)


class LedgerDetailView(MemberPageMixin, DetailView):
    template_name = "help_lifeplus/ledgers/detail.html"
    context_object_name = "ledger"

    def get_queryset(self):
        return ledgers_for_user(self.request.user).prefetch_related("stage_progress__stage", "payouts__stage")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["contributions"] = Contribution.objects.filter(
            Q(source_ledger=self.object) | Q(beneficiary_ledger=self.object)
        ).select_related("source_ledger", "beneficiary_ledger", "stage")[:10]
        context["credits"] = self.object.reserved_credits.select_related("stage", "contribution").order_by("ordinal")
        return context


class DashboardView(MemberPageMixin, TemplateView):
    template_name = "help_lifeplus/ledgers/dashboard.html"

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), **member_dashboard_data(self.request.user)}


class MemberContributionListView(MemberPageMixin, ListView):
    template_name = "help_lifeplus/ledgers/contributions.html"
    context_object_name = "contributions"
    paginate_by = 25

    def get_queryset(self):
        ledgers = ledgers_for_user(self.request.user)
        return Contribution.objects.filter(
            Q(source_ledger__in=ledgers) | Q(beneficiary_ledger__in=ledgers)
        ).select_related("source_ledger", "beneficiary_ledger__member", "stage").distinct()


class MemberPayoutListView(MemberPageMixin, ListView):
    template_name = "help_lifeplus/ledgers/payouts.html"
    context_object_name = "payouts"
    paginate_by = 25

    def get_queryset(self):
        return Payout.objects.filter(ledger__in=ledgers_for_user(self.request.user)).select_related("ledger__member__application", "stage")


class ManagementDashboardView(ManagementRequiredMixin, TemplateView):
    template_name = "help_lifeplus/management/dashboard.html"

    def get_context_data(self, **kwargs):
        from apps.hlp_contributions.models import EnrollmentCharge, ReservedCredit
        from apps.hlp_contributions.services.liquidity import admin_balances, programme_balances
        context = super().get_context_data(**kwargs)
        context["analytics"] = management_analytics()
        context["queue_count"] = eligible_fifo_queue().count()
        context["recent_contributions"] = Contribution.objects.select_related("source_ledger", "beneficiary_ledger")[:5]
        context["programme_balances"] = programme_balances()
        context["admin_balances"] = admin_balances()
        context["pending_credits"] = ReservedCredit.objects.filter(status=ReservedCredit.Status.PENDING).count()
        context["duplicate_charges"] = EnrollmentCharge.objects.filter(status=EnrollmentCharge.Status.DUPLICATE).count()
        return context


class ManagementQueueView(ManagementRequiredMixin, TemplateView):
    template_name = "help_lifeplus/management/queue.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["queue"] = list(islice(
            (progress for progress in eligible_fifo_queue().iterator(chunk_size=100)
             if is_member_eligible(progress.ledger.member)),
            100,
        ))
        return context


class ManagementLedgerListView(ManagementRequiredMixin, ListView):
    template_name = "help_lifeplus/management/ledgers.html"
    context_object_name = "ledgers"
    paginate_by = 25

    def get_queryset(self):
        queryset = Ledger.objects.select_related("member__user", "current_stage")
        query = self.request.GET.get("q", "").strip()[:100]
        if query:
            queryset = queryset.filter(
                Q(ledger_number__icontains=query) | Q(member__membership_number__icontains=query)
            )
        return queryset

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "query": self.request.GET.get("q", "").strip()[:100]}


class ManagementLedgerDetailView(ManagementRequiredMixin, LedgerDetailView):
    def get_queryset(self):
        return Ledger.objects.select_related("member__user", "current_stage").prefetch_related(
            "stage_progress__stage", "payouts__stage",
        )


class CreateLedgerView(ManagementRequiredMixin, FormView):
    template_name = "help_lifeplus/management/create_ledger.html"
    form_class = CreateLedgerForm

    def dispatch(self, request, *args, **kwargs):
        if getattr(settings, "HELP_LIFEPLUS_ENROLLMENT_REQUIRED", True):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        if not has_management_permission(self.request.user, action="create_ledger"):
            raise PermissionDenied
        try:
            ledger = create_ledger(form.cleaned_data["member"], actor=self.request.user)
        except (HelpLifePlusError, ValueError) as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Ledger {ledger.ledger_number} created.")
        return redirect("hlp_ledgers:manage_ledger_detail", pk=ledger.pk)


class ManagementContributionListView(ManagementRequiredMixin, ListView):
    template_name = "help_lifeplus/management/contributions.html"
    context_object_name = "contributions"
    paginate_by = 25

    def get_queryset(self):
        return Contribution.objects.select_related("source_ledger", "beneficiary_ledger", "stage", "reserved_credit")


class RecordContributionView(ManagementRequiredMixin, FormView):
    template_name = "help_lifeplus/management/record_contribution.html"
    form_class = RecordContributionForm

    def dispatch(self, request, *args, **kwargs):
        if getattr(settings, "HELP_LIFEPLUS_ENROLLMENT_REQUIRED", True):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        try:
            context["configured_amount"] = contribution_amount()
        except HelpLifePlusError as exc:
            context["configuration_error"] = str(exc)
        return context

    def form_valid(self, form):
        payment_reference = form.cleaned_data["payment_reference"]
        try:
            contribution = allocate_contribution(
                form.cleaned_data["source_ledger"],
                payment_reference=payment_reference,
                idempotency_key=payment_reference,
                actor=self.request.user,
            )
        except PermissionError as exc:
            raise PermissionDenied from exc
        except (HelpLifePlusError, ValueError) as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        messages.success(self.request, f"Contribution {contribution.reference} recorded for {contribution.beneficiary_ledger}.")
        return redirect("hlp_ledgers:manage_contributions")


class ManagementPayoutListView(ManagementRequiredMixin, ListView):
    template_name = "help_lifeplus/management/payouts.html"
    context_object_name = "payouts"
    paginate_by = 25

    def get_queryset(self):
        queryset = Payout.objects.select_related("ledger__member__user", "ledger__member__application", "stage")
        status = self.request.GET.get("status", "")
        if status in Payout.Status.values:
            queryset = queryset.filter(status=status)
        return queryset

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "selected_status": self.request.GET.get("status", "")}


@login_required
@require_POST
def payout_action(request, pk, action):
    if not has_management_permission(request.user, action="view_management"):
        raise PermissionDenied
    payout = get_object_or_404(Payout, pk=pk)
    try:
        if action == "approve":
            approve_payout(payout, request.user)
        elif action == "reject":
            reject_payout(payout, request.user)
        elif action == "mark-paid":
            mark_payout_paid(payout, request.user, payment_reference=request.POST.get("payment_reference", ""))
    except PermissionError as exc:
        raise PermissionDenied from exc
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Payout {payout.reference} updated.")
    return redirect("hlp_ledgers:manage_payouts")
