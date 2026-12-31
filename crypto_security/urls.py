"""/crypto-security/. Every route is a 404 while the module is off."""
from django.urls import path

from core.feature_gates import gate_patterns

from . import views, views_import

app_name = 'crypto_security'

urlpatterns = gate_patterns([
    path('', views.overview, name='overview'),
    path('settings/', views.settings_view, name='settings'),
    path('settings/emergency-stop/', views.emergency_stop, name='emergency_stop'),
    path('<int:org_id>/', views.customer, name='customer'),
    path('<int:org_id>/switch/', views.customer_switch, name='customer_switch'),
    path('<int:org_id>/inventory/', views.inventory, name='inventory'),
    path('<int:org_id>/inventory/export/', views_import.export, name='export'),
    path('<int:org_id>/import/', views_import.upload, name='import'),
    path('<int:org_id>/import/template/', views_import.template, name='import_template'),
    path('<int:org_id>/import/<int:pk>/', views_import.run_detail, name='import_run'),
    path('<int:org_id>/authorizations/', views.scope_list, name='scope_list'),
    path('<int:org_id>/authorizations/new/', views.scope_new, name='scope_new'),
    path('<int:org_id>/authorizations/<int:pk>/', views.scope_detail, name='scope_detail'),
    path('<int:org_id>/authorizations/<int:pk>/decide/', views.scope_decide, name='scope_decide'),
], 'crypto_security_enabled')
