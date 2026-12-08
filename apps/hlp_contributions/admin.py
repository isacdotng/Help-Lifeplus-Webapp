from django.contrib import admin

from .models import Contribution, EnrollmentCharge, ReservedCredit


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


@admin.register(EnrollmentCharge)
class EnrollmentChargeAdmin(admin.ModelAdmin):
    list_display = ("reference", "user", "amount", "admin_amount", "programme_amount", "provider_fee", "status", "ledger", "confirmed_at")
    list_filter = ("status",)
    search_fields = ("reference", "application_key", "user__email")
    readonly_fields = tuple(field.name for field in EnrollmentCharge._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReservedCredit)
class ReservedCreditAdmin(admin.ModelAdmin):
    list_display = ("ledger", "ordinal", "stage", "amount", "status", "contribution", "released_at")
    list_filter = ("status", "stage")
    search_fields = ("ledger__ledger_number", "contribution__reference")
    readonly_fields = tuple(field.name for field in ReservedCredit._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
