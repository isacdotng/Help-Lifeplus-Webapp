from django.urls import path
from . import views

app_name = "hlp_ledgers"
urlpatterns = [
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("ledgers/", views.LedgerListView.as_view(), name="ledger_list"),
    path("ledgers/<int:pk>/", views.LedgerDetailView.as_view(), name="ledger_detail"),
    path("contributions/", views.MemberContributionListView.as_view(), name="contribution_list"),
    path("payouts/", views.MemberPayoutListView.as_view(), name="payout_list"),
    path("manage/", views.ManagementDashboardView.as_view(), name="manage_dashboard"),
    path("manage/queue/", views.ManagementQueueView.as_view(), name="manage_queue"),
    path("manage/ledgers/", views.ManagementLedgerListView.as_view(), name="manage_ledgers"),
    path("manage/ledgers/create/", views.CreateLedgerView.as_view(), name="manage_ledger_create"),
    path("manage/ledgers/<int:pk>/", views.ManagementLedgerDetailView.as_view(), name="manage_ledger_detail"),
    path("manage/contributions/", views.ManagementContributionListView.as_view(), name="manage_contributions"),
    path("manage/contributions/record/", views.RecordContributionView.as_view(), name="manage_contribution_record"),
    path("manage/payouts/", views.ManagementPayoutListView.as_view(), name="manage_payouts"),
    path("manage/payouts/<int:pk>/approve/", views.payout_action, {"action": "approve"}, name="manage_payout_approve"),
    path("manage/payouts/<int:pk>/reject/", views.payout_action, {"action": "reject"}, name="manage_payout_reject"),
    path("manage/payouts/<int:pk>/mark-paid/", views.payout_action, {"action": "mark-paid"}, name="manage_payout_paid"),
]
