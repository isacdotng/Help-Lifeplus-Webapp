from django.contrib import admin

from .models import Payout


@admin.register(Payout)
class PayoutAdmin(admin.ModelAdmin):
    list_display = ("reference", "ledger", "stage", "net_amount", "status", "approved_by", "created_at")
    list_filter = ("status", "stage")
    search_fields = ("reference", "ledger__ledger_number", "payment_reference")
    date_hierarchy = "created_at"
    readonly_fields = (
        "reference", "ledger", "stage", "gross_amount", "programme_deduction",
        "net_amount", "status", "approved_by", "approved_at", "paid_at",
        "payment_reference", "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return bool(super().has_change_permission(request, obj) and (obj is None or obj.status not in (Payout.Status.PAID, Payout.Status.REJECTED)))

    def has_delete_permission(self, request, obj=None):
        return False
