from django.urls import path
from . import views

app_name = "hlp_ledgers"
urlpatterns = [
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("ledgers/", views.LedgerListView.as_view(), name="ledger_list"),
    path("ledgers/<int:pk>/", views.LedgerDetailView.as_view(), name="ledger_detail"),
]
