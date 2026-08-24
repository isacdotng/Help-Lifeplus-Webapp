from django.urls import path

from . import views

app_name = 'audit'

urlpatterns = [
    path('admin/log/', views.AdminAuditLogListView.as_view(), name='admin_audit_log_list'),
]
