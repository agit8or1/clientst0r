"""URLs of Threat & Exposure Assessment (/threat-exposure/). Every route is
gated by the module switch (404 while it is off); the views check
permissions through threat_exposure.access."""
from django.urls import include, path

from core.feature_gates import gate_patterns

from . import views

app_name = 'threat_exposure'

urlpatterns = gate_patterns([
    path('settings/', views.settings_view, name='settings'),
    path('templates/', views.template_list, name='template_list'),
    path('templates/<int:pk>/', views.template_edit, name='template_edit'),
    path('', include('threat_exposure.urls_profile')),  # 118.4 / 118.5
    path('', include('threat_exposure.urls_network')),  # 118.6 / 118.9
    path('', include('threat_exposure.urls_resilience')),  # 118.12-118.14 backup, monitoring, governance
    path('', include('threat_exposure.urls_overview')),  # 118.16 Customer 360 risk overview
    path('', include('threat_exposure.urls_wizard')),  # 118.15 wizard / 118.26 OPTIONAL AI
    path('', include('threat_exposure.urls_findings')),  # 118.17 findings
    path('', include('threat_exposure.urls_history')),  # 118.18 snapshots and history
    path('', include('threat_exposure.urls_dashboard')),  # 118.19 MSP-wide dashboard
    path('', include('threat_exposure.urls_acceptance')),  # 118.22 risk acceptance and customer decisions
    path('', include('threat_exposure.urls_reports')),  # 118.23 customer-facing and technical reports
    path('', include('threat_exposure.urls_scenarios')),  # 118.20 scenarios / 118.21 planner
    path('', include('threat_exposure.urls_adapters')),  # 118.24 integration adapters and conflicts
    path('', include('threat_exposure.urls_intel')),  # 118.25 threat intelligence correlation
    path('', include('threat_exposure.urls_ti')),  # 119.13 / 119.14 / 119.19 Threat Intelligence area
    path('', include('threat_exposure.urls_ti_ops')),  # 119.29 health / 119.27 OPTIONAL AI assists
    path('', include('threat_exposure.urls_catalog')),  # 119.3 technology catalog and review queue
    path('', include('threat_exposure.urls_feeds')),  # 119.6 custom sources and run now
    path('', include('threat_exposure.urls_sources')),  # 119.4 intelligence sources and capability registry
    path('', include('threat_exposure.urls_inventory')),  # 119.5 technology inventory
    path('', include('threat_exposure.urls_connectors')),  # 119.20 import builder (file connectors)
    path('', include('threat_exposure.urls_connectors_rest')),  # 119.21 REST pull and webhook connectors
    path('', include('threat_exposure.urls_ti_workflows')),  # 119.16-119.18 / 119.28 workflows
    # Last: its <int:org_id>/<slug:area>/ routes would otherwise shadow the fixed area paths above.
    path('', include('threat_exposure.urls_identity')),  # 118.7 / 118.8 / 118.10 / 118.11
], 'threat_exposure_enabled')
