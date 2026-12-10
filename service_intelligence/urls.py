from django.urls import include, path

from . import resolution_views, views

from .quality_urls import urlpatterns as _quality_urlpatterns  # 115.11

from . import communication_views as comm_views
from . import insights_views

app_name = 'service_intelligence'

urlpatterns = [
    path('settings/', views.settings_view, name='settings'),
    path('ticket/<str:ticket_number>/panel/', views.ticket_panel, name='ticket_panel'),  # 115.15
    path('ticket/<str:ticket_number>/applies/', views.ticket_policies, name='ticket_policies'),  # 115.19
    path('', include('service_intelligence.workflows_urls')),  # 115.7 / 115.8 Workflow Intelligence
    # Communication Intelligence (115.1 / 115.3)
    path('communication/rules/', comm_views.rules, name='communication_rules'),
    path('communication/rules/new/', comm_views.rule_edit, name='communication_rule_create'),
    path('communication/rules/contacts/', comm_views.rule_contacts, name='communication_rule_contacts'),
    path('communication/rules/<int:pk>/edit/', comm_views.rule_edit, name='communication_rule_edit'),
    path('communication/rules/<int:pk>/delete/', comm_views.rule_delete, name='communication_rule_delete'),
    path('communication/preferences/', comm_views.preferences, name='communication_preferences'),
    path('communication/preferences/<int:org_id>/', comm_views.preference_edit,
         name='communication_preference_edit'),
    path('communication/preview/', comm_views.preview, name='communication_preview'),
    path('communication/check/<str:ticket_number>/', comm_views.check, name='communication_check'),
    path('communication/review/<str:ticket_number>/', comm_views.response_review, name='response_review'),
    path('communication/rewrite/<str:ticket_number>/', comm_views.response_rewrite, name='response_rewrite'),
    path('communication/review/<str:ticket_number>/feedback/', comm_views.response_review_feedback,
         name='response_review_feedback'),
    path('communication/held/', comm_views.held_list, name='communication_held'),
    path('communication/held/<int:pk>/', comm_views.held_detail, name='communication_held_detail'),
    path('communication/held/<int:pk>/approve/', comm_views.held_approve, name='communication_held_approve'),
    path('communication/held/<int:pk>/reject/', comm_views.held_reject, name='communication_held_reject'),
    path('communication/held/<int:pk>/withdraw/', comm_views.held_withdraw,
         name='communication_held_withdraw'),
    # 115.5 / 115.6 Resolution Intelligence (OPTIONAL AI)
    path('resolution/<str:ticket_number>/generate/', resolution_views.generate, name='resolution_generate'),
    path('resolution/output/<int:pk>/accept/', resolution_views.accept, name='resolution_accept'),
    path('resolution/output/<int:pk>/dismiss/', resolution_views.dismiss, name='resolution_dismiss'),
    path('resolution/settings/', resolution_views.settings_view, name='resolution_settings'),
    path('', include('service_intelligence.field_urls')),  # 115.9 Field Service Intelligence
    # 115.17 product page; 115.4 / 115.12 insights; 115.7 subtasks; 115.10 workflow generation; 115.11 AI review
    path('', insights_views.overview, name='overview'),
    path('insights/communication/', insights_views.communication_report, name='communication_report'),
    path('insights/knowledge/', insights_views.knowledge, name='knowledge'),
    path('insights/output/<int:pk>/dismiss/', insights_views.knowledge_dismiss, name='insight_dismiss'),
    path('t/<str:ticket_number>/checklist/<int:item_pk>/subtasks/', insights_views.subtask,
         name='ticket_checklist_subtask'),
    path('t/<str:ticket_number>/workflow/propose/', insights_views.workflow_propose, name='workflow_propose'),
    path('t/<str:ticket_number>/workflow/<int:pk>/', insights_views.workflow_action, name='workflow_action'),
    path('quality/ticket/<str:ticket_number>/ai-review/', insights_views.closure_ai_review,
         name='closure_ai_review'),
]
urlpatterns += _quality_urlpatterns  # 115.11
