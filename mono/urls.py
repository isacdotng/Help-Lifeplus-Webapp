from django.urls import path
from . import views

app_name = 'mono'
urlpatterns = [
    path('accounts/', views.LinkedAccountListView.as_view(), name='accounts'),
    path('accounts/connect/', views.ConnectAccountView.as_view(), name='connect'),
    path('accounts/<int:pk>/refresh/', views.RefreshSnapshotView.as_view(), name='refresh'),
    path('accounts/<int:pk>/reauth/', views.ReauthView.as_view(), name='reauth'),
    path('accounts/<int:pk>/remove/', views.RemoveAccountView.as_view(), name='remove'),
    path('check/savings/<int:pk>/', views.CheckTransactionView.as_view(),
         {'model': 'savings'}, name='check_savings'),
    path('check/loan/<int:pk>/', views.CheckTransactionView.as_view(),
         {'model': 'loan'}, name='check_loan'),
]
