"""Mounted at /api/crypto-security/v1/ (158)."""
from django.urls import path

from . import api

app_name = 'crypto_api'
urlpatterns = [
    path('', api.Root.as_view(), name='root'),
    path('customers/', api.Customers.as_view(), name='customers'),
    path('settings/', api.Settings.as_view(), name='settings'),
    path('customers/<int:org_id>/summary/', api.Summary.as_view(), name='summary'),
    path('customers/<int:org_id>/readiness/', api.Places.as_view(), name='readiness'),
    path('customers/<int:org_id>/cbom/', api.Cbom.as_view(), name='cbom'),
    path('customers/<int:org_id>/audit/', api.Audit.as_view(), name='audit'),
    path('customers/<int:org_id>/reports/', api.Reports.as_view(), name='reports'),
    path('customers/<int:org_id>/reports/<int:pk>/', api.Report.as_view(), name='report'),
    path('customers/<int:org_id>/evidence/', api.Evidence.as_view(), name='evidence'),
    path('customers/<int:org_id>/assess/', api.Assess.as_view(), name='assess'),
    path('customers/<int:org_id>/<slug:resource>/', api.List.as_view(), name='list'),
    path('<slug:resource>/', api.Install.as_view(), name='install'),
]
