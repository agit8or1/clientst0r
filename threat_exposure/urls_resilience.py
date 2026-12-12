"""URLs of the backup, monitoring and governance areas (118.12-118.14),
included by threat_exposure.urls (gated by the module switch there)."""
from django.urls import path, re_path

from . import views_backup, views_governance, views_monitoring, views_resilience

AREA = r'(?P<area>backup|monitoring|governance)'

urlpatterns = [
    path('<int:org_id>/backup/', views_backup.backup_home, name='backup_home'),
    path('<int:org_id>/backup/systems/new/', views_backup.backup_system_edit, name='backup_system_new'),
    path('<int:org_id>/backup/systems/<int:pk>/', views_backup.backup_system_edit, name='backup_system_edit'),
    path('<int:org_id>/monitoring/', views_monitoring.monitoring_home, name='monitoring_home'),
    path('<int:org_id>/monitoring/incidents/new/', views_monitoring.incident_edit, name='incident_new'),
    path('<int:org_id>/monitoring/incidents/<int:pk>/', views_monitoring.incident_detail, name='incident_detail'),
    path('<int:org_id>/monitoring/incidents/<int:pk>/edit/', views_monitoring.incident_edit, name='incident_edit'),
    path('<int:org_id>/monitoring/incidents/<int:pk>/timeline/new/', views_monitoring.timeline_event_edit,
         name='timeline_event_new'),
    path('<int:org_id>/monitoring/incidents/<int:pk>/timeline/<int:event_id>/', views_monitoring.timeline_event_edit,
         name='timeline_event_edit'),
    path('<int:org_id>/monitoring/incidents/<int:pk>/timeline/derive/', views_monitoring.timeline_derive,
         name='timeline_derive'),
    path('<int:org_id>/governance/', views_governance.governance_home, name='governance_home'),
    re_path(r'^(?P<org_id>\d+)/' + AREA + r'/control/(?P<key>[-a-z0-9]+)/$', views_resilience.control_edit,
            name='resilience_control_edit'),
    re_path(r'^(?P<org_id>\d+)/' + AREA + r'/prefill/$', views_resilience.prefill_apply,
            name='resilience_prefill'),
    re_path(r'^(?P<org_id>\d+)/' + AREA + r'/category/(?P<category>[a-z_]+)/not-applicable/$',
            views_resilience.category_na, name='resilience_category_na'),
]
