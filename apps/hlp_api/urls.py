from django.urls import path
from . import views

app_name = "hlp_api"
urlpatterns = [
    path("ledgers/", views.ledgers, name="ledgers"),
    path("ledgers/<int:pk>/", views.ledger_detail, name="ledger_detail"),
    path("ledgers/<int:pk>/progress/", views.ledger_progress, name="ledger_progress"),
    path("ledgers/<int:pk>/contributions/", views.ledger_contributions, name="ledger_contributions"),
    path("payouts/", views.payouts, name="payouts"),
    path("payouts/<int:pk>/", views.payout_detail, name="payout_detail"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("stages/", views.stages, name="stages"),
    path("admin/dashboard/", views.admin_dashboard, name="admin_dashboard"),
    path("admin/ledgers/", views.admin_ledgers, name="admin_ledgers"),
    path("admin/ledgers/create/", views.admin_create_ledger, name="admin_create_ledger"),
    path("admin/contributions/", views.admin_contributions, name="admin_contributions"),
    path("admin/contributions/record/", views.admin_record_contribution, name="admin_record_contribution"),
    path("admin/payouts/", views.admin_payouts, name="admin_payouts"),
    path("admin/payouts/<int:pk>/<str:action>/", views.payout_action, name="payout_action"),
]
