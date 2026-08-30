from django.contrib import admin

from .models import Contribution


@admin.register(Contribution)
class ContributionAdmin(admin.ModelAdmin):
    list_display = ("reference", "source_ledger", "beneficiary_ledger", "stage", "amount", "status", "created_at")
    list_filter = ("status", "stage")
    search_fields = ("reference", "source_ledger__ledger_number", "beneficiary_ledger__ledger_number")
    date_hierarchy = "created_at"
    readonly_fields = tuple(field.name for field in Contribution._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
