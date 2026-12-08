from django.contrib import admin
from django.conf import settings
from django.db import transaction

from apps.hlp_core.services import audit_event
from .models import Ledger, Stage, StageProgress
from .forms import LedgerAdminForm
from .services import create_ledger
from .locking import lock_workflow


@admin.register(Stage)
class StageAdmin(admin.ModelAdmin):
    list_display = ("number", "name", "required_contributions", "gross_amount", "programme_deduction", "net_payout", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        lock_workflow()
        super().save_model(request, obj, form, change)
        audit_event(request.user, "stage_configuration_changed", obj)


@admin.register(Ledger)
class LedgerAdmin(admin.ModelAdmin):
    form = LedgerAdminForm
    list_display = ("ledger_number", "member", "current_stage", "status", "created_at")
    list_filter = ("status", "current_stage")
    search_fields = ("ledger_number",)
    date_hierarchy = "created_at"
    readonly_fields = (
        "ledger_number", "current_stage", "status", "created_at",
        "activated_at", "completed_at",
    )

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + (("member",) if obj else ())

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return not getattr(settings, "HELP_LIFEPLUS_ENROLLMENT_REQUIRED", True) and super().has_add_permission(request)

    def save_model(self, request, obj, form, change):
        if change:
            # Existing ledgers are immutable in admin, including ownership.
            if obj.member_id != Ledger.objects.get(pk=obj.pk).member_id:
                raise ValueError("Ledger ownership cannot be changed")
            return
        ledger = create_ledger(obj.member, actor=request.user)
        obj.__dict__.update(ledger.__dict__)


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
