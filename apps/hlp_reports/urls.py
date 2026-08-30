from django.urls import path
from .views import CSVReportView

app_name = "hlp_reports"
urlpatterns = [
    path("ledgers.csv", CSVReportView.as_view(report_type="ledgers"), name="ledgers_csv"),
    path("contributions.csv", CSVReportView.as_view(report_type="contributions"), name="contributions_csv"),
    path("payouts.csv", CSVReportView.as_view(report_type="payouts"), name="payouts_csv"),
]
