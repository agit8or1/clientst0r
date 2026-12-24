"""
Integrations URL configuration
"""
from django.urls import path
from . import health_views, rem0te_views, status_strip_views, views
from . import validation_views
from .m365docs import views as m365docs_views
from .m365_tenant import views as m365_tenant_views
from .m365docs import views_edit as m365edit_views

app_name = 'integrations'

urlpatterns = [
    path('', views.integration_list, name='integration_list'),
    path('health/', health_views.health_page, name='health'),
    path('validation/', validation_views.register, name='validation_register'),
    path('validation/record/', validation_views.record, name='validation_record'),
    path('health/<slug:source>/<int:pk>/retry/', health_views.health_retry, name='health_retry'),
    # 152.13 dashboard integration status strip (stored health only) and 152.14 portal links.
    path('status-strip/', status_strip_views.strip_json, name='status_strip'),
    path('status-strip/preferences/', status_strip_views.strip_prefs, name='status_strip_prefs'),
    path('portal/<slug:source>/<int:pk>/', status_strip_views.portal_link_edit, name='portal_link_edit'),
    # 152.50: connected applications (connect.Connection) have UUID keys.
    path('portal/<slug:source>/<uuid:pk>/', status_strip_views.portal_link_edit, name='portal_link_edit'),
    path('create/', views.integration_create, name='integration_create'),
    path('psa/new/', views.psa_new, name='psa_new'),
    path('psa/<slug:provider>/new/', views.psa_provider_new, name='psa_provider_new'),
    path('<int:pk>/', views.integration_detail, name='integration_detail'),
    path('<int:pk>/edit/', views.integration_edit, name='integration_edit'),
    path('<int:pk>/delete/', views.integration_delete, name='integration_delete'),
    path('<int:pk>/test/', views.integration_test, name='integration_test'),
    path('<int:pk>/sync/', views.integration_sync, name='integration_sync'),
    path('<str:type_key>/<int:pk>/make-platform/', views.make_platform_owned_view, name='make_platform_owned'),

    # PSA Data Views
    path('companies/', views.psa_companies, name='psa_companies'),
    path('companies/<int:pk>/', views.psa_company_detail, name='psa_company_detail'),
    path('contacts/', views.psa_contacts, name='psa_contacts'),
    path('contacts/<int:pk>/', views.psa_contact_detail, name='psa_contact_detail'),
    path('tickets/', views.psa_tickets, name='psa_tickets'),
    path('tickets/<int:pk>/', views.psa_ticket_detail, name='psa_ticket_detail'),

    # Organization Mapping
    path('<int:pk>/map-organizations/', views.psa_organization_mapping, name='psa_organization_mapping'),
    path('rmm/<int:pk>/map-organizations/', views.rmm_organization_mapping, name='rmm_organization_mapping'),

    # RMM Views
    path('rmm/create/', views.rmm_create, name='rmm_create'),
    path('rmm/new/', views.rmm_new, name='rmm_new'),
    path('rmm/<slug:provider>/new/', views.rmm_provider_new, name='rmm_provider_new'),
    path('rmm/rem0te/setup/', rem0te_views.rem0te_setup, name='rem0te_setup'),
    path('rmm/rem0te/setup/identity/', rem0te_views.rem0te_setup_identity, name='rem0te_setup_identity'),
    path('rmm/rem0te/setup/<int:pk>/test/', rem0te_views.rem0te_setup_test, name='rem0te_setup_test'),
    path('rmm/<int:pk>/', views.rmm_detail, name='rmm_detail'),
    path('rmm/<int:pk>/edit/', views.rmm_edit, name='rmm_edit'),
    path('rmm/<int:pk>/delete/', views.rmm_delete, name='rmm_delete'),
    path('rmm/<int:pk>/active/', views.rmm_set_active, name='rmm_set_active'),
    path('rmm/<int:pk>/sync/', views.rmm_trigger_sync, name='rmm_trigger_sync'),
    path('rmm/<int:pk>/pairing/check/', views.rmm_pairing_check, name='rmm_pairing_check'),
    path('rmm/<int:pk>/pairing/rem0te-identity/', views.rmm_rem0te_identity, name='rmm_rem0te_identity'),
    path('rmm/<int:pk>/import-clients/', views.rmm_import_clients, name='rmm_import_clients'),

    # RMM Data Views
    path('rmm/devices/', views.rmm_devices, name='rmm_devices'),
    path('rmm/devices/<int:pk>/', views.rmm_device_detail, name='rmm_device_detail'),
    path('rmm/devices/<int:pk>/delete/', views.rmm_device_delete, name='rmm_device_delete'),
    path('rmm/devices/<int:pk>/decide/', views.rmm_device_decide, name='rmm_device_decide'),
    path('rmm/devices/<int:pk>/open/', views.rmm_device_open, name='rmm_device_open'),
    path('rmm/<int:pk>/review/', views.rmm_review, name='rmm_review'),
    path('rmm/device-map-data/', views.rmm_device_map_data, name='rmm_device_map_data'),
    path('rmm/global-device-map-data/', views.global_rmm_device_map_data, name='global_rmm_device_map_data'),
    path('rmm/alerts/', views.rmm_alerts, name='rmm_alerts'),
    path('rmm/software/', views.rmm_software, name='rmm_software'),

    # UniFi
    path('unifi/create/', views.unifi_create, name='unifi_create'),
    path('unifi/<int:pk>/', views.unifi_detail, name='unifi_detail'),
    path('unifi/<int:pk>/edit/', views.unifi_edit, name='unifi_edit'),
    path('unifi/<int:pk>/delete/', views.unifi_delete, name='unifi_delete'),
    path('unifi/<int:pk>/test/', views.unifi_test, name='unifi_test'),
    path('unifi/<int:pk>/sync/', views.unifi_sync, name='unifi_sync'),
    path('unifi/<int:pk>/import-assets/', views.unifi_import_assets, name='unifi_import_assets'),
    path('unifi/<int:pk>/site-org/', views.unifi_site_org, name='unifi_site_org'),
    path('unifi/<int:pk>/placement/', views.unifi_placement_report, name='unifi_placement_report'),
    path('unifi/<int:pk>/placement/correct/', views.unifi_placement_correct, name='unifi_placement_correct'),

    # M365
    path('m365/create/', views.m365_create, name='m365_create'),
    path('m365/<int:pk>/', views.m365_detail, name='m365_detail'),
    path('m365/<int:pk>/edit/', views.m365_edit, name='m365_edit'),
    path('m365/<int:pk>/delete/', views.m365_delete, name='m365_delete'),
    path('m365/<int:pk>/test/', views.m365_test, name='m365_test'),
    path('m365/<int:pk>/sync/', views.m365_sync, name='m365_sync'),
    # 109.1-109.3 tenant inventory, reports, administrative access and proposals
    path('m365/<int:pk>/tenant/', m365_tenant_views.tenant_report, name='m365_tenant'),
    path('m365/<int:pk>/tenant/sync/', m365_tenant_views.tenant_sync, name='m365_tenant_sync'),
    path('m365/<int:pk>/admin-access/', m365_tenant_views.admin_access, name='m365_admin_access'),
    path('m365/proposals/ticket/<str:ticket_number>/', m365_tenant_views.proposal_new,
         name='m365_proposal_new'),
    path('m365/proposals/<int:pk>/', m365_tenant_views.proposal_detail, name='m365_proposal'),
    path('m365/proposals/<int:pk>/action/', m365_tenant_views.proposal_action, name='m365_proposal_action'),
    # M365 documents (SharePoint / OneDrive) — integrations/m365docs/
    path('m365/<int:pk>/documents/', m365docs_views.docs_settings, name='m365docs_settings'),
    path('m365/<int:pk>/documents/locations/add/', m365docs_views.location_add,
         name='m365docs_location_add'),
    path('m365/<int:pk>/documents/locations/<int:lid>/delete/', m365docs_views.location_delete,
         name='m365docs_location_delete'),
    path('m365/<int:pk>/documents/locations/pick/', m365docs_views.location_pick,
         name='m365docs_location_pick'),
    path('m365/<int:pk>/documents/connect/', m365docs_views.connect, name='m365docs_connect'),
    path('m365/<int:pk>/documents/disconnect/', m365docs_views.disconnect,
         name='m365docs_disconnect'),
    path('m365/<int:pk>/documents/browse/', m365docs_views.browse, name='m365docs_browse'),
    path('m365/<int:pk>/documents/link/', m365docs_views.link_item, name='m365docs_link'),
    path('m365/<int:pk>/documents/create/', m365docs_views.create_item, name='m365docs_create'),
    path('m365/<int:pk>/documents/import/', m365docs_views.import_item, name='m365docs_import'),
    path('m365/<int:pk>/documents/export/', m365docs_views.export_item, name='m365docs_export'),
    path('m365/<int:pk>/documents/edit-settings/', m365edit_views.edit_settings,
         name='m365edit_settings'),
    path('m365/documents/edit/start/<str:code>/<int:pk>/', m365edit_views.start,
         name='m365edit_start'),
    path('m365/documents/edit/<uuid:sid>/open/', m365edit_views.open_session,
         name='m365edit_open'),
    path('m365/documents/edit/<uuid:sid>/check/', m365edit_views.check, name='m365edit_check'),
    path('m365/documents/edit/<uuid:sid>/save/', m365edit_views.save, name='m365edit_save'),
    path('m365/documents/edit/<uuid:sid>/finish/', m365edit_views.finish,
         name='m365edit_finish'),
    path('m365/documents/', m365docs_views.home, name='m365docs_home'),
    path('m365/documents/callback/', m365docs_views.callback, name='m365docs_callback'),
    path('m365/documents/linked/<int:lid>/open/', m365docs_views.open_link,
         name='m365docs_open'),
    path('m365/documents/linked/<int:lid>/unlink/', m365docs_views.unlink_link,
         name='m365docs_unlink'),

    # Omada
    path('omada/create/', views.omada_create, name='omada_create'),
    path('omada/<int:pk>/', views.omada_detail, name='omada_detail'),
    path('omada/<int:pk>/edit/', views.omada_edit, name='omada_edit'),
    path('omada/<int:pk>/delete/', views.omada_delete, name='omada_delete'),
    path('omada/<int:pk>/test/', views.omada_test, name='omada_test'),
    path('omada/<int:pk>/sync/', views.omada_sync, name='omada_sync'),
    path('omada/<int:pk>/import-assets/', views.omada_import_assets, name='omada_import_assets'),
    path('omada/<int:pk>/site-org/', views.omada_site_org, name='omada_site_org'),

    # Grandstream
    path('grandstream/create/', views.grandstream_create, name='grandstream_create'),
    path('grandstream/<int:pk>/', views.grandstream_detail, name='grandstream_detail'),
    path('grandstream/<int:pk>/edit/', views.grandstream_edit, name='grandstream_edit'),
    path('grandstream/<int:pk>/delete/', views.grandstream_delete, name='grandstream_delete'),
    path('grandstream/<int:pk>/test/', views.grandstream_test, name='grandstream_test'),
    path('grandstream/<int:pk>/sync/', views.grandstream_sync, name='grandstream_sync'),
    path('grandstream/<int:pk>/import-assets/', views.grandstream_import_assets, name='grandstream_import_assets'),
    path('grandstream/<int:pk>/site-org/', views.grandstream_site_org, name='grandstream_site_org'),

    # Distributors (Workstream 8) — catalog/pricing/stock/order/webhook
    path('distributors/', views.distributor_list, name='distributor_list'),
    # 73.5: warranty lookups (single credential store).
    path('warranty/', views.warranty_list, name='warranty_list'),
    path('warranty/<slug:provider>/new/', views.warranty_provider_new, name='warranty_provider_new'),
    path('warranty/<int:pk>/edit/', views.warranty_edit, name='warranty_edit'),
    path('warranty/<int:pk>/delete/', views.warranty_delete, name='warranty_delete'),
    path('warranty/<int:pk>/test/', views.warranty_test, name='warranty_test'),
    path('distributors/create/', views.distributor_create, name='distributor_create'),
    path('distributors/<slug:provider>/new/', views.distributor_provider_new, name='distributor_provider_new'),
    path('distributors/<int:pk>/edit/', views.distributor_edit, name='distributor_edit'),
    path('distributors/<int:pk>/delete/', views.distributor_delete, name='distributor_delete'),
    path('distributors/<int:pk>/test/', views.distributor_test, name='distributor_test'),
    path('distributors/<int:pk>/pricing/', views.distributor_pricing, name='distributor_pricing'),
    # Phase 13 v10 (v3.17.272): cross-distributor stock check.
    path('distributors/stock-check/', views.distributor_stock_check,
         name='distributor_stock_check'),
    # Webhook receiver — opaque token in path, signature verified inside.
    path('distributors/webhooks/<str:token>/', views.distributor_webhook,
         name='distributor_webhook'),

    # Accounting (Workstream 5 — billing handoff)
    path('accounting/', views.accounting_list, name='accounting_list'),
    path('accounting/create/', views.accounting_create, name='accounting_create'),
    path('accounting/<slug:provider>/new/', views.accounting_provider_new, name='accounting_provider_new'),
    path('accounting/<int:pk>/edit/', views.accounting_edit, name='accounting_edit'),
    path('accounting/<int:pk>/delete/', views.accounting_delete, name='accounting_delete'),
    path('accounting/<int:pk>/test/', views.accounting_test, name='accounting_test'),
    path('accounting/<int:pk>/audit-log/', views.accounting_audit_log,
         name='accounting_audit_log'),
    # Roadmap 117.78: history of accounting connections that were deleted.
    path('accounting/removed-history/', views.accounting_removed_history,
         name='accounting_removed_history'),
    # Phase 44.3 (v3.17.531) — run the sync on demand.
    path('accounting/<int:pk>/sync/', views.accounting_sync_now,
         name='accounting_sync_now'),
    # Phase 44.1 (v3.17.531) — the customer mapping, now a real table.
    path('accounting/<int:pk>/customers/', views.accounting_customers,
         name='accounting_customers'),
    path('accounting/<int:pk>/customers/pull/', views.accounting_pull_customers,
         name='accounting_pull_customers'),
    path('accounting/<int:pk>/customers/<int:org_pk>/push/',
         views.accounting_push_customer, name='accounting_push_customer'),
    path('accounting/<int:pk>/connect/', views.accounting_connect, name='accounting_connect'),
    path('accounting/oauth/callback/', views.accounting_oauth_callback,
         name='accounting_oauth_callback'),
    # Phase 71.7 / 71.8 / 71.10
    path('accounting/webhooks/<str:provider_type>/<int:pk>/', views.accounting_webhook,
         name='accounting_webhook'),
    path('accounting/queue/', views.accounting_queue, name='accounting_queue'),
    path('accounting/queue/process/', views.accounting_queue_process,
         name='accounting_queue_process'),
    path('accounting/queue/<int:pk>/<str:action>/', views.accounting_job_action,
         name='accounting_job_action'),
]
