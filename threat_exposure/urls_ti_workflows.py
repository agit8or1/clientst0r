"""URLs of the Phase 119 workflow pages (119.16 gaps and verification queue,
119.17 alerts, 119.18 campaigns, 119.28 reports and exports), included by
threat_exposure.urls inside its module gate, before the area catch-all."""
from django.urls import path, re_path

from . import views_ti_workflows as v

urlpatterns = [
    path('intel/gaps/', v.gaps_overview, name='ti_gaps'),
    path('<int:org_id>/intel/gaps/', v.gaps_customer, name='ti_gaps_customer'),
    path('<int:org_id>/intel/gaps/detect/', v.gaps_detect, name='ti_gaps_detect'),
    re_path(r'^(?P<org_id>\d+)/intel/gaps/(?P<pk>\d+)/(?P<action>resolve|dismiss|task|ticket)/$', v.gap_action,
            name='ti_gap_action'),
    path('intel/verification/', v.verification_queue, name='ti_verification'),
    re_path(r'^intel/verification/(?P<pk>\d+)/(?P<action>start|complete|dismiss)/$', v.verification_action,
            name='ti_verification_action'),
    path('intel/alerts/', v.alert_list, name='ti_alerts'),
    path('intel/alerts/<int:pk>/ack/', v.alert_ack, name='ti_alert_ack'),
    path('intel/alerts/rules/', v.alert_rules, name='ti_alert_rules'),
    path('intel/alerts/rules/new/', v.alert_rule_edit, name='ti_alert_rule_new'),
    path('intel/alerts/rules/<int:pk>/', v.alert_rule_edit, name='ti_alert_rule_edit'),
    path('intel/alerts/channels/', v.alert_channels, name='ti_alert_channels'),
    path('intel/alerts/channels/new/', v.alert_channel_edit, name='ti_alert_channel_new'),
    path('intel/alerts/channels/<int:pk>/', v.alert_channel_edit, name='ti_alert_channel_edit'),
    path('intel/alerts/suppressions/', v.alert_suppressions, name='ti_alert_suppressions'),
    path('intel/alerts/suppressions/new/', v.alert_suppression_new, name='ti_alert_suppression_new'),
    path('intel/alerts/suppressions/<int:pk>/end/', v.alert_suppression_end, name='ti_alert_suppression_end'),
    path('intel/campaigns/', v.campaign_list, name='ti_campaigns'),
    path('intel/campaigns/new/', v.campaign_new, name='ti_campaign_new'),
    path('intel/campaigns/<int:pk>/', v.campaign_detail, name='ti_campaign'),
    re_path(r'^intel/campaigns/(?P<pk>\d+)/(?P<action>status|sync|tickets|projects)/$', v.campaign_action,
            name='ti_campaign_action'),
    re_path(r'^intel/campaigns/(?P<pk>\d+)/targets/(?P<tid>\d+)/(?P<action>[a-z]+)/$', v.campaign_target_action,
            name='ti_campaign_target_action'),
    path('intel/reports/', v.intel_reports, name='ti_reports'),
    path('intel/reports/export/', v.intel_reports_export, name='ti_reports_export'),
    path('<int:org_id>/intel/export/', v.intel_customer_export, name='ti_customer_export'),
]
