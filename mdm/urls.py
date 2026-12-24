from django.urls import path

from . import views, views_actions, views_policy

app_name = 'mdm'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('devices/', views.device_list, name='device_list'),
    path('devices/<int:pk>/', views.device_detail, name='device_detail'),
    path('devices/<int:pk>/match/', views.device_match, name='device_match'),
    # 106.4 approved device actions
    path('devices/<int:pk>/actions/new/', views_actions.action_new, name='device_action_new'),
    path('device-actions/<int:pk>/', views_actions.action_detail, name='device_action'),
    path('device-actions/<int:pk>/op/', views_actions.action_op, name='device_action_op'),
    path('connections/<int:pk>/actions-access/', views_actions.actions_access, name='actions_access'),
    path('compliance/', views.compliance, name='compliance'),
    path('alerts/<int:pk>/decide/', views.alert_decide, name='alert_decide'),
    path('report/', views.report, name='report'),
    path('connections/', views.connection_list, name='connection_list'),
    path('connections/new/', views.connection_create, name='connection_create'),
    path('connections/<slug:provider>/new/', views.connection_provider_new, name='connection_provider_new'),
    path('connections/<int:pk>/edit/', views.connection_form, name='connection_edit'),
    path('connections/<int:pk>/test/', views.connection_test, name='connection_test'),
    path('connections/<int:pk>/sync/', views.connection_sync, name='connection_sync'),
    path('connections/<int:pk>/delete/', views.connection_delete, name='connection_delete'),
    path('mappings/<int:pk>/', views.mapping_edit, name='mapping_edit'),
    path('policy/<int:org_id>/', views.policy_edit, name='policy_edit'),
    path('tickets/<str:ticket_number>/lifecycle/', views.lifecycle, name='lifecycle'),
    # 63.23 policy assignment requests
    path('policy-assignments/', views_policy.request_list, name='policy_list'),
    path('policy-assignments/new/', views_policy.request_new, name='policy_new'),
    path('policy-assignments/<int:pk>/', views_policy.request_detail, name='policy_detail'),
    path('policy-assignments/<int:pk>/action/', views_policy.request_action, name='policy_action'),
]

# Settings → Modules: every route 404s while the module is off.
from core.feature_gates import gate_patterns  # noqa: E402

gate_patterns(urlpatterns, 'mdm_enabled')
