"""/crypto-security/. Every route is a 404 while the module is off."""
from django.urls import path

from core.feature_gates import gate_patterns

from . import (
    views,
    views_findings,
    views_import,
    views_plans,
    views_policies,
    views_snapshots,
    views_vendors,
)

app_name = 'crypto_security'

urlpatterns = gate_patterns([
    path('', views.overview, name='overview'),
    path('settings/', views.settings_view, name='settings'),
    path('settings/emergency-stop/', views.emergency_stop, name='emergency_stop'),
    path('<int:org_id>/', views.customer, name='customer'),
    path('<int:org_id>/switch/', views.customer_switch, name='customer_switch'),
    path('<int:org_id>/inventory/', views.inventory, name='inventory'),
    path('<int:org_id>/inventory/<int:pk>/', views.record, name='record'),
    path('<int:org_id>/inventory/export/', views_import.export, name='export'),
    path('vendors/', views_vendors.vendor_list, name='vendor_list'),
    path('vendors/new/', views_vendors.vendor_edit, name='vendor_new'),
    path('vendors/<int:pk>/', views_vendors.vendor_detail, name='vendor_detail'),
    path('vendors/<int:pk>/edit/', views_vendors.vendor_edit, name='vendor_edit'),
    path('settings/policies/', views_policies.policy_list, name='policies'),
    path('settings/policies/<int:pk>/', views_policies.policy_detail, name='policy_detail'),
    path('<int:org_id>/policy/', views_policies.customer_policy, name='customer_policy'),
    path('settings/weights/', views_findings.weights, name='weights'),
    path('<int:org_id>/findings/', views_findings.finding_list, name='finding_list'),
    path('<int:org_id>/findings/assess/', views_findings.assess_now, name='assess_now'),
    path('<int:org_id>/findings/<int:number>/', views_findings.finding_detail, name='finding_detail'),
    path('<int:org_id>/findings/<int:number>/status/', views_findings.finding_status, name='finding_status'),
    path('<int:org_id>/findings/<int:number>/exception/', views_findings.exception_new, name='exception_new'),
    path('<int:org_id>/exceptions/<int:pk>/decide/', views_findings.exception_decide, name='exception_decide'),
    path('<int:org_id>/history/', views_snapshots.history, name='history'),
    path('<int:org_id>/history/compare/', views_snapshots.compare, name='compare'),
    path('<int:org_id>/plans/', views_plans.plan_list, name='plan_list'),
    path('<int:org_id>/plans/new/', views_plans.plan_edit, name='plan_new'),
    path('<int:org_id>/plans/<int:pk>/', views_plans.plan_detail, name='plan_detail'),
    path('<int:org_id>/plans/<int:pk>/edit/', views_plans.plan_edit, name='plan_edit'),
    path('<int:org_id>/plans/<int:pk>/action/', views_plans.plan_action, name='plan_action'),
    path('<int:org_id>/tickets/', views_plans.make_tickets, name='make_tickets'),
    path('<int:org_id>/findings/<int:number>/estimate/', views_plans.estimate_edit, name='estimate'),
    path('<int:org_id>/readiness/', views_findings.readiness_page, name='readiness'),
    path('<int:org_id>/context/', views_findings.context_list, name='context_list'),
    path('<int:org_id>/context/<int:asset_id>/', views_findings.context_edit, name='context_edit'),
    path('<int:org_id>/import/', views_import.upload, name='import'),
    path('<int:org_id>/import/template/', views_import.template, name='import_template'),
    path('<int:org_id>/import/<int:pk>/', views_import.run_detail, name='import_run'),
    path('<int:org_id>/authorizations/', views.scope_list, name='scope_list'),
    path('<int:org_id>/authorizations/new/', views.scope_new, name='scope_new'),
    path('<int:org_id>/authorizations/<int:pk>/', views.scope_detail, name='scope_detail'),
    path('<int:org_id>/authorizations/<int:pk>/decide/', views.scope_decide, name='scope_decide'),
], 'crypto_security_enabled')
