from django.urls import include, path

from . import resolution_views, views

from .quality_urls import urlpatterns as _quality_urlpatterns  # 115.11

from . import communication_views as comm_views

app_name = 'service_intelligence'

urlpatterns = [
    path('settings/', views.settings_view, name='settings'),
    path('ticket/<str:ticket_number>/panel/', views.ticket_panel, name='ticket_panel'),  # 115.15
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
]
urlpatterns += _quality_urlpatterns  # 115.11
