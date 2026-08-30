from django.contrib import admin

from apps.hlp_core.services import audit_event
from .models import Ledger, Stage, StageProgress


@admin.register(Stage)
class StageAdmin(admin.ModelAdmin):
    list_display = ("number", "name", "required_contributions", "gross_amount", "programme_deduction", "net_payout", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        audit_event(request.user, "stage_configuration_changed", obj)


@admin.register(Ledger)
class LedgerAdmin(admin.ModelAdmin):
    list_display = ("ledger_number", "member", "current_stage", "status", "created_at")
    list_filter = ("status", "current_stage")
    search_fields = ("ledger_number",)
    date_hierarchy = "created_at"
    readonly_fields = (
        "ledger_number", "current_stage", "status", "created_at",
        "activated_at", "completed_at",
    )


@admin.register(StageProgress)
class StageProgressAdmin(admin.ModelAdmin):
    list_display = ("ledger", "stage", "current_count", "required_count", "status", "entered_at")
    list_filter = ("status", "stage")
    search_fields = ("ledger__ledger_number",)
    readonly_fields = ("ledger", "stage", "required_count", "current_count", "status", "entered_at", "completed_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
