import csv

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import HttpResponse
from django.views import View

from apps.hlp_core.conf import currency
from apps.hlp_core.services import has_management_permission
from .selectors import contribution_report, ledger_report, payout_report


class ManagementReportMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return has_management_permission(self.request.user, action="view_reports")


class CSVReportView(ManagementReportMixin, View):
    report_type = None

    def get(self, request):
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="hlp_{self.report_type}_report.csv"'
        writer = csv.writer(response)
        if self.report_type == "ledgers":
            writer.writerow(("Ledger Number", "Member", "Current Stage", "Current Progress", "Status", "Date Created"))
            for item in ledger_report(request.GET):
                progress = next(
                    (record for record in item.report_stage_progress if record.stage_id == item.current_stage_id),
                    None,
                )
                writer.writerow((item.ledger_number, item.member, item.current_stage, f"{progress.current_count}/{progress.required_count}" if progress else "", item.status, item.created_at))
        elif self.report_type == "contributions":
            writer.writerow(("Reference", "Source Ledger", "Beneficiary Ledger", "Stage", f"Amount ({currency()})", "Status", "Date"))
            for item in contribution_report(request.GET):
                writer.writerow((item.reference, item.source_ledger, item.beneficiary_ledger, item.stage, item.amount, item.status, item.created_at))
        else:
            writer.writerow(("Reference", "Member", "Ledger", "Stage", f"Gross ({currency()})", f"Deduction ({currency()})", f"Net ({currency()})", "Status", "Date"))
            for item in payout_report(request.GET):
                writer.writerow((item.reference, item.ledger.member, item.ledger, item.stage, item.gross_amount, item.programme_deduction, item.net_amount, item.status, item.created_at))
        return response
