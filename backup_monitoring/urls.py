from django.urls import path

from . import views, views_recovery

app_name = 'backup_monitoring'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('customer/<int:org_id>/', views.customer_detail, name='customer_detail'),
    path('jobs/<int:pk>/', views.job_detail, name='job_detail'),
    path('alerts/', views.alert_list, name='alert_list'),
    path('alerts/<int:pk>/decide/', views.alert_decide, name='alert_decide'),
    path('restore-tests/', views.restore_test_list, name='restore_test_list'),
    path('restore-tests/new/', views.restore_test_form, name='restore_test_create'),
    path('connections/', views.connection_list, name='connection_list'),
    path('connections/new/', views.connection_create, name='connection_create'),
    path('connections/<slug:provider>/new/', views.connection_provider_new, name='connection_provider_new'),
    path('connections/<int:pk>/edit/', views.connection_form, name='connection_edit'),
    path('connections/<int:pk>/test/', views.connection_test, name='connection_test'),
    path('connections/<int:pk>/poll/', views.connection_poll, name='connection_poll'),
    path('connections/<int:pk>/delete/', views.connection_delete, name='connection_delete'),
    path('systems/new/', views.system_create, name='system_create'),
    path('systems/<int:pk>/edit/', views.system_edit, name='system_edit'),
    path('policy/<int:org_id>/', views.policy_edit, name='policy_edit'),
    path('ingest/<uuid:ingest_id>/', views.ingest, name='ingest'),
    path('overview/', views.overview, name='overview'),
    path('coverage/review/', views.coverage_review, name='coverage_review'),
    path('coverage/asset/<int:asset_id>/', views.asset_coverage, name='asset_coverage'),
    path('connections/<int:pk>/accounts/', views.connection_groups, name='connection_groups'),
    path('customer/<int:org_id>/report/', views.customer_report, name='customer_report'),
    # 74.11: recovery points, restore requests, restore test evidence.
    path('systems/<int:pk>/', views_recovery.system_detail, name='system_detail'),
    path('restore-requests/', views_recovery.restore_request_list, name='restore_request_list'),
    path('restore-requests/new/', views_recovery.restore_request_create, name='restore_request_create'),
    path('restore-requests/<int:pk>/', views_recovery.restore_request_detail, name='restore_request_detail'),
    path('restore-requests/<int:pk>/decide/', views_recovery.restore_request_decide, name='restore_request_decide'),
    path('restore-requests/<int:pk>/progress/', views_recovery.restore_request_advance,
         name='restore_request_advance'),
    path('restore-tests/<int:pk>/evidence/<int:attachment_id>/', views_recovery.restore_test_evidence,
         name='restore_test_evidence'),
]

# Settings → Modules: every route 404s while the module is off
# (core/feature_gates.py).
from core.feature_gates import gate_patterns  # noqa: E402

gate_patterns(urlpatterns, 'backup_monitoring_enabled')
