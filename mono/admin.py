from django.contrib import admin
from .models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck


@admin.register(LinkedBankAccount)
class LinkedBankAccountAdmin(admin.ModelAdmin):
    list_display = ("label", "purpose", "institution_name", "account_number_masked",
                    "is_active", "token_status", "last_refreshed_at")
    list_filter = ("purpose", "is_active", "token_status")


@admin.register(BankStatementSnapshot)
class BankStatementSnapshotAdmin(admin.ModelAdmin):
    list_display = ("linked_account", "fetched_at", "status", "from_date", "to_date")
    list_filter = ("status", "linked_account")
    readonly_fields = ("transactions", "raw")


@admin.register(TransactionBankCheck)
class TransactionBankCheckAdmin(admin.ModelAdmin):
    list_display = ("content_type", "object_id", "result", "run_by", "run_at")
    list_filter = ("result",)
