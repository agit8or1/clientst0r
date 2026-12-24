"""
Assets URL configuration
"""
from django.urls import path

from integrations import views as _warranty_views
from . import views
from . import relationship_views
from . import quick_views
from . import port_config_views
from . import port_views
from . import views_custom
from . import workspace_views
from . import workspace_refresh
from . import scan_views
from .views import history_pages

app_name = 'assets'

urlpatterns = [
    path('', views.asset_list, name='asset_list'),
    path('create/', views.asset_create, name='asset_create'),
    # Phase 21.3–21.5: scan a barcode / QR / NFC tag on the phone.
    path('scan/', scan_views.asset_scan, name='asset_scan'),
    path('scan/resolve/', scan_views.asset_scan_resolve, name='asset_scan_resolve'),
    path('quick/pc/', quick_views.quick_pc_add, name='quick_pc_add'),
    path('quick/server/', quick_views.quick_server_add, name='quick_server_add'),
    # 107.3: field history, compare, bulk edit (literal segments first).
    path('compare/', history_pages.asset_compare, name='asset_compare'),
    path('bulk/', history_pages.asset_bulk_edit, name='asset_bulk_edit'),
    path('<int:pk>/history/', history_pages.asset_history, name='asset_history'),
    path('<int:pk>/', views.asset_detail, name='asset_detail'),
    # 73.5: "Check warranty now" (the one warranty lookup path lives in integrations).
    path('<int:asset_id>/warranty/check/', _warranty_views.warranty_check_asset, name='warranty_check'),
    path('<int:pk>/workspace/', workspace_views.device_workspace, name='device_workspace'),
    path('workspace/', workspace_views.device_workspace_home, name='device_workspace_home'),
    path('<int:pk>/workspace/refresh/', workspace_refresh.refresh_from_rmm, name='device_workspace_refresh'),
    path('<int:pk>/edit/', views.asset_edit, name='asset_edit'),
    path('<int:pk>/delete/', views.asset_delete, name='asset_delete'),
    path('<int:pk>/generate-profile/', views.asset_generate_profile, name='asset_generate_profile'),
    path('<int:pk>/ai-doc/', views.asset_ai_doc, name='asset_ai_doc'),
    path('<int:pk>/ports/', port_views.asset_port_config, name='asset_port_config'),
    path('<int:pk>/ports/save/', port_views.asset_port_config_save, name='asset_port_config_save'),

    # API endpoints
    path('api/assets/<int:pk>/', views.asset_api_detail, name='asset_api_detail'),
    path('api/equipment-model/<int:pk>/', views.equipment_model_api, name='equipment_model_api'),
    path('api/equipment-models-by-vendor/<int:vendor_id>/', views.equipment_models_by_vendor_api, name='equipment_models_by_vendor_api'),

    path('contacts/', views.contact_list, name='contact_list'),
    path('contacts/create/', views.contact_create, name='contact_create'),
    path('contacts/<int:pk>/', views.contact_detail, name='contact_detail'),
    path('contacts/<int:pk>/edit/', views.contact_edit, name='contact_edit'),
    path('contacts/<int:pk>/delete/', views.contact_delete, name='contact_delete'),
    path('contacts/<int:pk>/rate/', views.contact_add_rating, name='contact_add_rating'),
    path('contacts/<int:pk>/notes/add/', views.contact_add_note, name='contact_add_note'),
    path('contacts/<int:pk>/notes/<int:note_id>/delete/', views.contact_delete_note, name='contact_delete_note'),

    # Relationships
    path('relationships/map/', relationship_views.relationship_map, name='relationship_map'),
    path('relationships/create/', relationship_views.relationship_create, name='relationship_create'),
    path('relationships/<int:pk>/delete/', relationship_views.relationship_delete, name='relationship_delete'),
    # Phase 16 v3 (v3.17.303) — topology JSON for external viz tools
    path('relationships/topology.json', relationship_views.topology_json,
         name='topology_json'),

    # Phase 13 v4 (v3.17.261) — RMA tracking
    path('rma/', views.rma_list, name='rma_list'),
    path('rma/create/', views.rma_create, name='rma_create'),
    path('rma/<int:pk>/', views.rma_detail, name='rma_detail'),
    path('rma/<int:pk>/transition/', views.rma_transition, name='rma_transition'),

    # Phase 13 — serial lifecycle history
    path('serials/', views.serial_search, name='serial_search'),
    path('<int:pk>/serial-events/add/', views.asset_serial_event_add, name='asset_serial_event_add'),

    # Custom fields and custom asset types (v3.17.621)
    path('custom-fields/', views_custom.custom_field_list, name='custom_field_list'),
    path('custom-fields/new/', views_custom.custom_field_form, name='custom_field_create'),
    path('custom-fields/<int:pk>/edit/', views_custom.custom_field_form, name='custom_field_edit'),
    path('custom-fields/<int:pk>/delete/', views_custom.custom_field_delete, name='custom_field_delete'),
    path('types/new/', views_custom.asset_type_form, name='asset_type_create'),
    path('types/<int:pk>/edit/', views_custom.asset_type_form, name='asset_type_edit'),
    path('types/<int:pk>/delete/', views_custom.asset_type_delete, name='asset_type_delete'),

    # Equipment Catalog
    path('vendors/', views.vendor_list, name='vendor_list'),
    path('vendors/create/', views.vendor_create, name='vendor_create'),
    path('vendors/<int:pk>/', views.vendor_detail, name='vendor_detail'),
    path('vendors/<int:pk>/edit/', views.vendor_edit, name='vendor_edit'),

    path('equipment-models/', views.equipment_model_list, name='equipment_model_list'),
    path('equipment-models/create/', views.equipment_model_create, name='equipment_model_create'),
    path('equipment-models/<int:pk>/', views.equipment_model_detail, name='equipment_model_detail'),
    path('equipment-models/<int:pk>/edit/', views.equipment_model_edit, name='equipment_model_edit'),

    # Port Configuration
    path('port-configs/', port_config_views.port_config_list, name='port_config_list'),
    path('port-configs/create/', port_config_views.port_config_create, name='port_config_create'),
    path('port-configs/<int:pk>/', port_config_views.port_config_detail, name='port_config_detail'),
    path('port-configs/<int:pk>/edit/', port_config_views.port_config_edit, name='port_config_edit'),
    path('port-configs/<int:pk>/delete/', port_config_views.port_config_delete, name='port_config_delete'),

    # Port Configuration API
    path('api/port-configs/<int:pk>/ports/', port_config_views.port_config_api_ports, name='port_config_api_ports'),
    path('api/equipment-model/<int:pk>/image/', port_config_views.equipment_model_image_api, name='equipment_model_image_api'),

    # Network Scan Import
    path('network-scan/', views.network_scan_import, name='network_scan_import'),
    path('network-scan/scanner.py', views.network_scanner_download, name='network_scanner_download'),
    path('network-scan/upload/', views.network_scan_upload, name='network_scan_upload'),
    path('network-scan/preview/', views.network_scan_preview, name='network_scan_preview'),
    path('network-scan/apply/', views.network_scan_apply, name='network_scan_apply'),
]
