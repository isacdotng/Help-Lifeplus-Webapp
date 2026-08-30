from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import ListView

from audit.services import log_action
from .client import MonoClient, MonoAPIError
from .models import LinkedBankAccount
from . import services


class AdminOnly(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        u = self.request.user
        return u.is_authenticated and getattr(u, "role", None) == 2


class LinkedAccountListView(AdminOnly, ListView):
    model = LinkedBankAccount
    template_name = "mono/accounts_list.html"
    context_object_name = "accounts"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["mono_public_key"] = settings.MONO_PUBLIC_KEY
        ctx["purpose_choices"] = LinkedBankAccount._meta.get_field("purpose").choices
        ctx["section"] = "payments"
        return ctx


class ConnectAccountView(AdminOnly, View):
    def post(self, request):
        code = request.POST.get("code")
        label = request.POST.get("label", "").strip()
        purpose = request.POST.get("purpose")
        if not (code and label and purpose):
            messages.error(request, "Code, label and purpose are required.")
            return redirect("mono:accounts")
        client = MonoClient()
        try:
            account_id = client.exchange_code(code)
            info = client.get_account(account_id).get("account", {})
        except MonoAPIError as exc:
            messages.error(request, f"Mono could not link the account: {exc.message}")
            return redirect("mono:accounts")
        number = str(info.get("accountNumber") or "")
        acc = LinkedBankAccount.objects.create(
            label=label, purpose=purpose, mono_account_id=account_id,
            institution_name=(info.get("institution") or {}).get("name", ""),
            account_name=info.get("name", ""),
            account_number_masked=("*" * max(0, len(number) - 4) + number[-4:]),
            connected_by=request.user,
        )
        log_action(request.user, "bank_account_linked", acc)
        messages.success(request, f"Linked {acc.label}.")
        return redirect("mono:accounts")


class RefreshSnapshotView(AdminOnly, View):
    def post(self, request, pk):
        acc = get_object_or_404(LinkedBankAccount, pk=pk)
        force = request.POST.get("force") or request.GET.get("force")
        snap = services.refresh_snapshot(acc, force=bool(force), actor=request.user)
        if snap.status == "ready":
            messages.success(request, f"Statement refreshed ({snap.transactions and len(snap.transactions) or 0} rows).")
        else:
            messages.error(request, f"Refresh failed: {snap.error}")
        return redirect("mono:accounts")


class ReauthView(AdminOnly, View):
    def get(self, request, pk):
        get_object_or_404(LinkedBankAccount, pk=pk)
        # Re-run the Connect widget for this account (same template as connect).
        return redirect("mono:accounts")  # widget handled client-side; see accounts_list.html


class RemoveAccountView(AdminOnly, View):
    def post(self, request, pk):
        acc = get_object_or_404(LinkedBankAccount, pk=pk)
        acc.snapshots.all().delete()
        acc.is_active = False
        acc.save(update_fields=["is_active"])
        log_action(request.user, "bank_account_removed", acc)
        messages.success(request, f"Removed {acc.label}.")
        return redirect("mono:accounts")


class CheckTransactionView(AdminOnly, View):
    def post(self, request, pk, model):
        if model == "savings":
            from savings.models import SavingsTransaction as M
        else:
            from loans.models import LoanTransaction as M
        txn = get_object_or_404(M, pk=pk)
        chk = services.run_bank_check(txn, actor=request.user)
        return JsonResponse({
            "result": chk.result,
            "lines": chk.matched_lines,
            "run_at": chk.run_at.isoformat(),
            "run_by": request.user.get_full_name() or request.user.email,
        })
