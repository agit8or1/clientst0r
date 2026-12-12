"""URLs of the MSP-wide Threat & Exposure dashboard (118.19). The literal
`dashboard/` prefix never collides with the per-customer `<int:org_id>/`
routes."""
from django.urls import path

from . import views_dashboard as v

urlpatterns = [
    path('dashboard/', v.dashboard_home, name='dashboard'),
    path('dashboard/customers/', v.dashboard_customers, name='dashboard_customers'),
    path('dashboard/customers/export.csv', v.dashboard_export, name='dashboard_export'),
]
