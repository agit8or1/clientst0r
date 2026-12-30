"""
Core URL configuration
"""
from django.urls import path
from . import views
from . import guides_views
from . import training_views
from . import search_views
from . import favorites_views
from . import securenotes_views
from . import dashboard_views
from . import settings_views
from . import tag_views
from . import firewall_views
from . import offline_views
from . import fail2ban_views
from . import webhook_views
from . import security_views
from . import security_center_views
from . import help_views
from . import client_switcher
from . import customer_ops_views
from . import modules_views
from . import portal_settings_views
from . import workspace
from . import palette_views
from . import settings_home_views
from . import setup_assistant_views
from . import offhost_backup_views
from . import showcase_views
from . import menu_link_views

app_name = 'core'

urlpatterns = [
    path('clients/switcher-search/', client_switcher.client_switcher_search, name='client_switcher_search'),
    path('dashboard/', dashboard_views.dashboard, name='dashboard'),
    # Phase 67 compact dashboard: one widget's body (gate re-checked), the
    # user's own layout and role default layouts. dashboard/variant/ was the
    # Classic switch (retired v3.17.885); it now just returns to the dashboard.
    path('dashboard/widget/<slug:key>/', dashboard_views.dashboard_widget, name='dashboard_widget'),
    # Phase 110.4: the records behind one dashboard figure (HTML, or CSV with
    # ?format=csv), from the figure's one definition (core/kpi_registry.py).
    path('dashboard/kpi/<slug:key>/', dashboard_views.kpi_records, name='kpi_records'),
    # Phase 152: one widget's options (saved without changing the layout)
    # and the figures row with the daily summary (refreshed every minute).
    path('dashboard/widget/<slug:key>/settings/', dashboard_views.dashboard_widget_settings,
         name='dashboard_widget_settings'),
    path('dashboard/kpis/', dashboard_views.dashboard_kpis, name='dashboard_kpis'),
    # 152.70: the shells of the widgets that can be added, fetched when editing starts
    path('dashboard/panels/', dashboard_views.dashboard_panel_templates, name='dashboard_panel_templates'),
    path('dashboard/layout/', dashboard_views.dashboard_layout_save, name='dashboard_layout_save'),
    path('dashboard/variant/', dashboard_views.dashboard_variant_save, name='dashboard_variant_save'),
    path('dashboard/roles/', dashboard_views.dashboard_role_settings, name='dashboard_role_settings'),
    path('dashboard/role-default/', dashboard_views.dashboard_role_default_save,
         name='dashboard_role_default_save'),
    # Technician workspace (core/workspace.py): open a device in its customer's
    # context, return from it, saved list views, recent devices.
    path('open/<slug:kind>/<int:pk>/', workspace.open_device, name='open_device'),
    path('context/return/', workspace.context_return, name='context_return'),
    path('views/save/', workspace.saved_view_save, name='saved_view_save'),
    path('views/<int:pk>/default/', workspace.saved_view_default, name='saved_view_default'),
    path('views/<int:pk>/delete/', workspace.saved_view_delete, name='saved_view_delete'),
    path('views/<int:pk>/share/', workspace.saved_view_share, name='saved_view_share'),
    path('recent-devices.json', workspace.recent_devices_json, name='recent_devices_json'),
    # Customer operations: SLA risks, uptime, renewals, overdue invoices,
    # aging assets for one customer (core/customer_ops.py).
    path('customers/operations/', customer_ops_views.customer_ops_current, name='customer_ops_current'),
    path('customers/<int:org_id>/operations/', customer_ops_views.customer_ops, name='customer_ops'),
    path('customers/<int:org_id>/operations/invoices/<int:invoice_id>/reminder/',
         customer_ops_views.invoice_reminder, name='customer_ops_invoice_reminder'),
    path('customers/<int:org_id>/operations/<slug:section>/', customer_ops_views.customer_ops_section,
         name='customer_ops_section'),
    path('global-dashboard/', dashboard_views.global_dashboard, name='global_dashboard'),
    path('documentation/', views.documentation, name='documentation'),
    path('about/', views.about, name='about'),
    path('roadmap/', views.roadmap, name='roadmap'),
    # Clientst0r Docs: docs/*.md read in the app (core/guides.py).
    path('docs/', guides_views.guides_index, name='guides'),
    path('docs/assets/<path:path>', guides_views.guide_asset, name='guide_asset'),
    path('docs/<slug:slug>/', guides_views.guide_detail, name='guide'),
    path('roadmap.json', views.roadmap_status_json, name='roadmap_status_json'),
    path('free-consult/', views.free_consult, name='free_consult'),
    path('free-consult/requests/', views.consult_requests, name='consult_requests'),
    path('install/', views.install_app, name='install_app'),

    # Help & Documentation
    path('help/', help_views.help_index, name='help_index'),
    # Training paths (113.11): per-role checklists of guide sections.
    path('help/training/', training_views.training_index, name='training_index'),
    path('help/training/<slug:key>/', training_views.training_path, name='training_path'),
    path('help/training/<slug:key>/reset/', training_views.training_reset, name='training_reset'),
    path('help/training/<slug:key>/<slug:step>/', training_views.training_step_toggle,
         name='training_step_toggle'),
    path('help/getting-started/', help_views.help_getting_started, name='help_getting_started'),
    path('help/features/', help_views.help_features, name='help_features'),
    path('help/assets/', help_views.help_assets, name='help_assets'),
    path('help/vehicles/', help_views.help_vehicles, name='help_vehicles'),
    path('help/vault/', help_views.help_vault, name='help_vault'),
    path('help/monitoring/', help_views.help_monitoring, name='help_monitoring'),
    path('help/security/', help_views.help_security, name='help_security'),
    path('help/api/', help_views.help_api, name='help_api'),
    path('help/reports/', help_views.help_reports, name='help_reports'),
    path('help/workflows/', help_views.help_workflows, name='help_workflows'),
    path('help/documentation/', help_views.help_documentation, name='help_documentation'),
    path('help/locations/', help_views.help_locations, name='help_locations'),
    path('help/search/', help_views.help_search, name='help_search'),

    path('search/', search_views.global_search, name='search'),
    path('report-bug/', views.report_bug, name='report_bug'),
    path('download-mobile-app/<str:app_type>/', views.download_mobile_app, name='download_mobile_app'),
    path('mobile-apps/', views.mobile_apps_admin, name='mobile_apps_admin'),
    path('ui/components/', showcase_views.component_showcase, name='component_showcase'),
    path('mobile-apps/build-progress/<str:app_type>/', views.mobile_app_build_progress, name='mobile_app_build_progress'),
    path('download-browser-extension/', views.download_browser_extension, name='download_browser_extension'),

    # Tags (admin only)
    path('tags/', tag_views.tag_list, name='tag_list'),
    path('tags/create/', tag_views.tag_create, name='tag_create'),
    path('tags/<int:pk>/edit/', tag_views.tag_edit, name='tag_edit'),
    path('tags/<int:pk>/delete/', tag_views.tag_delete, name='tag_delete'),

    # Favorites
    path('favorites/', favorites_views.favorite_list, name='favorite_list'),
    path('favorites/toggle/<int:content_type_id>/<int:object_id>/', favorites_views.favorite_toggle, name='favorite_toggle'),
    # Command palette + top-bar Favorites / Recent menus (core/palette.py).
    path('palette.json', palette_views.palette_home, name='palette_home'),
    path('palette/search.json', palette_views.palette_search, name='palette_search'),
    path('palette/favorite/', palette_views.palette_favorite, name='palette_favorite'),
    path('favorites/check/<int:content_type_id>/<int:object_id>/', favorites_views.favorite_check, name='favorite_check'),

    # Secure Notes
    path('secure-notes/', securenotes_views.secure_note_inbox, name='secure_note_inbox'),
    path('secure-notes/sent/', securenotes_views.secure_note_sent, name='secure_note_sent'),
    path('secure-notes/create/', securenotes_views.secure_note_create, name='secure_note_create'),
    path('secure-notes/<int:pk>/', securenotes_views.secure_note_detail, name='secure_note_detail'),
    path('secure-notes/<int:pk>/delete/', securenotes_views.secure_note_delete, name='secure_note_delete'),
    path('secure-notes/<int:pk>/link/', securenotes_views.secure_note_link_created, name='secure_note_link_created'),
    path('secure-notes/<int:pk>/link/regenerate/', securenotes_views.secure_note_regenerate_link, name='secure_note_regenerate_link'),
    path('secure-notes/<int:pk>/analytics/', securenotes_views.secure_note_analytics, name='secure_note_analytics'),
    path('secure-notes/links-dashboard/', securenotes_views.secure_note_links_dashboard, name='secure_note_links_dashboard'),
    path('secret/<str:token>/', securenotes_views.secure_note_view_link, name='secure_note_view_link'),

    # Security (superuser only)
    path('security/', settings_views.security_dashboard, name='security_dashboard'),
    # Security Center (docs/SECURITY_CENTER.md): superusers only, read-only checks.
    path('security/center/', security_center_views.security_center, name='security_center'),
    path('security/center/recheck/', security_center_views.security_center_recheck, name='security_center_recheck'),
    path('security/center/report/', security_center_views.security_center_report, name='security_center_report'),
    path('security/center/export.json', security_center_views.security_center_export, name='security_center_export'),
    path('security/center/exceptions/', security_center_views.security_center_exception_add,
         name='security_center_exception_add'),
    path('security/center/exceptions/<int:pk>/end/', security_center_views.security_center_exception_end,
         name='security_center_exception_end'),
    path('security/features/', settings_views.security_features, name='security_features'),
    path('security/vault-visibility/', settings_views.vault_visibility_report, name='vault_visibility'),

    # Package Scanner (staff only)
    path('security/package-scanner/', security_views.package_scanner_dashboard, name='package_scanner_dashboard'),
    path('security/package-scanner/run/', security_views.run_package_scan, name='run_package_scan'),
    path('security/package-scanner/update/', security_views.update_packages, name='update_packages'),
    path('security/package-scanner/scan/<int:pk>/', security_views.scan_detail, name='scan_detail'),
    path('api/security/package-scanner/widget/', security_views.get_dashboard_widget_data, name='package_scanner_widget_data'),

    # Python Dependency Scanner (staff only)
    path('security/python-scanner/', security_views.python_scanner_dashboard, name='python_scanner_dashboard'),
    path('security/python-scanner/run/', security_views.run_python_scan, name='run_python_scan'),
    path('security/python-scanner/remediate/', security_views.remediate_python_package, name='remediate_python_package'),
    path('security/python-scanner/scan/<int:pk>/', security_views.python_scan_detail, name='python_scan_detail'),
    path('api/security/python-scanner/widget/', security_views.get_python_scanner_widget_data, name='python_scanner_widget_data'),

    # Firewall (superuser only)
    path('settings/firewall/', firewall_views.firewall_settings, name='firewall_settings'),
    path('settings/firewall/ip-rules/', firewall_views.firewall_ip_rules, name='firewall_ip_rules'),
    path('settings/firewall/ip-rules/<int:pk>/delete/', firewall_views.firewall_ip_rule_delete, name='firewall_ip_rule_delete'),
    path('settings/firewall/ip-rules/<int:pk>/toggle/', firewall_views.firewall_ip_rule_toggle, name='firewall_ip_rule_toggle'),
    path('settings/firewall/country-rules/', firewall_views.firewall_country_rules, name='firewall_country_rules'),
    # v3.17.522 — GeoIP map backdrop (cosmetic; separate endpoint so it can never touch rules).
    path('settings/firewall/geoip-map-background/', firewall_views.geoip_map_background, name='geoip_map_background'),
    path('settings/firewall/country-rules/<int:pk>/delete/', firewall_views.firewall_country_rule_delete, name='firewall_country_rule_delete'),
    path('settings/firewall/country-rules/<int:pk>/toggle/', firewall_views.firewall_country_rule_toggle, name='firewall_country_rule_toggle'),
    path('settings/firewall/logs/', firewall_views.firewall_logs, name='firewall_logs'),
    path('settings/firewall/logs/clear/', firewall_views.firewall_logs_clear, name='firewall_logs_clear'),

    # Settings center: the Administration landing (core/navigation.py).
    path('settings/', settings_home_views.settings_home, name='settings_home'),
    # Settings → General → Menu Links (roadmap 113.37).
    path('settings/menu-links/', menu_link_views.menu_link_list, name='menu_link_list'),
    path('settings/menu-links/add/', menu_link_views.menu_link_create, name='menu_link_create'),
    path('settings/menu-links/<int:pk>/edit/', menu_link_views.menu_link_edit, name='menu_link_edit'),
    path('settings/menu-links/<int:pk>/delete/', menu_link_views.menu_link_delete, name='menu_link_delete'),
    path('settings/readiness/run/', settings_home_views.readiness_run, name='readiness_run'),
    path('settings/readiness/dismiss/', settings_home_views.readiness_dismiss, name='readiness_dismiss'),

    # Fail2ban (superuser only)
    path('settings/fail2ban/', fail2ban_views.fail2ban_status, name='fail2ban_status'),
    path('settings/fail2ban/install/', fail2ban_views.fail2ban_install, name='fail2ban_install'),
    path('settings/fail2ban/install-sudoers/', fail2ban_views.fail2ban_install_sudoers, name='fail2ban_install_sudoers'),
    path('settings/fail2ban/start/', fail2ban_views.fail2ban_start, name='fail2ban_start'),
    path('settings/fail2ban/unban/', fail2ban_views.fail2ban_unban_ip, name='fail2ban_unban_ip'),
    path('settings/fail2ban/unban-all/', fail2ban_views.fail2ban_unban_all, name='fail2ban_unban_all'),
    path('settings/fail2ban/check-ip/', fail2ban_views.fail2ban_check_ip, name='fail2ban_check_ip'),

    # Webhooks
    path('webhooks/', webhook_views.webhook_list, name='webhook_list'),
    path('webhooks/create/', webhook_views.webhook_create, name='webhook_create'),
    path('webhooks/<int:webhook_id>/edit/', webhook_views.webhook_edit, name='webhook_edit'),
    path('webhooks/<int:webhook_id>/delete/', webhook_views.webhook_delete, name='webhook_delete'),
    path('webhooks/<int:webhook_id>/test/', webhook_views.webhook_test, name='webhook_test'),
    path('webhooks/<int:webhook_id>/toggle/', webhook_views.webhook_toggle, name='webhook_toggle'),
    path('webhooks/<int:webhook_id>/deliveries/', webhook_views.webhook_deliveries, name='webhook_deliveries'),
    path('webhooks/deliveries/<int:delivery_id>/', webhook_views.webhook_delivery_detail, name='webhook_delivery_detail'),

    # Admin Settings (superuser only)
    # First-install Setup Assistant (core/setup_assistant.py); superusers only.
    path('settings/setup/', setup_assistant_views.setup_assistant, name='setup_assistant'),
    path('settings/setup/action/', setup_assistant_views.setup_assistant_action, name='setup_assistant_action'),
    path('settings/setup/<slug:key>/', setup_assistant_views.setup_assistant_step, name='setup_assistant_step'),
    path('settings/general/', settings_views.settings_general, name='settings_general'),
    path('settings/portal/', portal_settings_views.settings_portal, name='settings_portal'),
    path('settings/security/', settings_views.settings_security, name='settings_security'),
    path('settings/offline/', offline_views.settings_offline, name='settings_offline'),
    path('offline/check/', offline_views.offline_check, name='offline_check'),
    path('offline/device/request/', offline_views.device_request, name='offline_device_request'),
    path('settings/features/', settings_views.settings_features, name='settings_features'),
    path('settings/modules/', modules_views.settings_modules, name='settings_modules'),
    # PSA settings — view lives in psa.views; aliased here so it appears
    # under the same /core/settings/ tree as the rest of admin settings.
    path('settings/psa/', __import__('psa.views', fromlist=['psa_global_settings_view']).psa_global_settings_view, name='settings_psa'),
    # Phase 102.8: Settings → Billing (psa.billing_settings_views).
    path('settings/billing/', __import__('psa.billing_settings_views', fromlist=['settings_billing']).settings_billing, name='settings_billing'),
    path('settings/smtp/', settings_views.settings_smtp, name='settings_smtp'),
    path('settings/smtp/test/', settings_views.test_smtp_email, name='test_smtp_email'),
    path('settings/sms/', settings_views.settings_sms, name='settings_sms'),
    path('settings/sms/providers/<slug:provider>/', settings_views.settings_sms_provider,
         name='settings_sms_provider'),
    path('settings/scheduler/', settings_views.settings_scheduler, name='settings_scheduler'),
    path('settings/directory/', settings_views.settings_directory, name='settings_directory'),
    path('settings/directory/ldap-test/', settings_views.settings_directory_ldap_test, name='settings_directory_ldap_test'),
    path('settings/ai/', settings_views.settings_ai, name='settings_ai'),
    path('settings/ai/test/', settings_views.test_llm_connection, name='test_llm_connection'),
    path('settings/ai/providers/<slug:provider>/', settings_views.settings_ai_provider,
         name='settings_ai_provider'),
    path('settings/snyk/', settings_views.settings_snyk, name='settings_snyk'),
    path('settings/snyk/test/', settings_views.test_snyk_connection, name='test_snyk_connection'),
    path('settings/snyk/check-version/', settings_views.check_snyk_version, name='check_snyk_version'),
    path('settings/snyk/upgrade/', settings_views.upgrade_snyk_cli, name='upgrade_snyk_cli'),
    path('settings/snyk/install-nodejs/', settings_views.install_nodejs_npm, name='install_nodejs_npm'),
    path('settings/snyk/scans/', settings_views.snyk_scans, name='snyk_scans'),
    path('settings/snyk/scans/<int:scan_id>/', settings_views.snyk_scan_detail, name='snyk_scan_detail'),
    path('settings/snyk/scan/run/', settings_views.run_snyk_scan, name='run_snyk_scan'),
    path('settings/snyk/scan/status/<str:scan_id>/', settings_views.snyk_scan_status, name='snyk_scan_status'),
    path('settings/snyk/scan/cancel/<str:scan_id>/', settings_views.cancel_snyk_scan, name='cancel_snyk_scan'),
    path('security/scan/full/', settings_views.run_full_scan, name='run_full_scan'),
    path('security/scan/full/status/', settings_views.full_scan_status, name='full_scan_status'),
    path('security/scan/toggle-auto/', settings_views.toggle_security_scan, name='toggle_security_scan'),
    path('settings/snyk/remediate/', settings_views.apply_snyk_remediation, name='apply_snyk_remediation'),
    path('settings/snyk/fix-all/', settings_views.fix_all_snyk_vulnerabilities, name='fix_all_snyk_vulnerabilities'),
    path('settings/snyk/scans/cleanup/', settings_views.cleanup_old_snyk_scans, name='cleanup_old_snyk_scans'),
    path('settings/kb-import/', settings_views.settings_kb_import, name='settings_kb_import'),
    path('settings/kb-import/import/', settings_views.import_kb_articles, name='import_kb_articles'),
    path('settings/kb-import/delete/', settings_views.delete_global_kb_articles, name='delete_global_kb_articles'),
    path('settings/data-export/', settings_views.settings_data_export, name='settings_data_export'),
    path('settings/data-export/export/', settings_views.export_data, name='export_data'),
    path('settings/vault-import/', settings_views.vault_import, name='vault_import'),

    # API Key Validation
    path('settings/validate/anthropic/', settings_views.validate_anthropic_key, name='validate_anthropic_key'),
    path('settings/validate/google-maps/', settings_views.validate_google_maps_key, name='validate_google_maps_key'),
    path('settings/validate/twilio/', settings_views.validate_twilio_credentials, name='validate_twilio_credentials'),
    path('settings/validate/vonage/', settings_views.validate_vonage_credentials, name='validate_vonage_credentials'),

    path('settings/restart-app/', settings_views.restart_application, name='restart_application'),
    path('settings/system-status/', settings_views.system_status, name='system_status'),
    path('settings/maintenance/', settings_views.maintenance, name='maintenance'),
    path('settings/maintenance/offhost-backups/', offhost_backup_views.offhost_backup_settings, name='offhost_backup'),

    # Demo Data Import (superuser only)
    path('settings/demo-data/import/', settings_views.import_demo_data, name='import_demo_data'),

    # System Updates (staff only)
    path('settings/updates/', views.system_updates, name='system_updates'),
    path('settings/updates/check/', views.check_updates_now, name='check_updates_now'),
    path('settings/updates/apply/', views.apply_update, name='apply_update'),
    path('settings/updates/repair/', views.repair_update, name='repair_update'),
    path('settings/updates/channel/', views.set_update_channel, name='set_update_channel'),
    path('settings/updates/backups/settings/', views.upgrade_backup_settings, name='upgrade_backup_settings'),
    path('settings/updates/backups/cleanup/', views.upgrade_backups_prune, name='upgrade_backups_prune'),
    path('settings/updates/backups/delete/', views.upgrade_backup_delete, name='upgrade_backup_delete'),
    path('settings/updates/preflight/', views.upgrade_preflight_api, name='upgrade_preflight_api'),
    path('settings/updates/rehearse/', views.upgrade_rehearse, name='upgrade_rehearse'),
    path('settings/updates/rehearse/settings/', views.upgrade_rehearsal_settings, name='upgrade_rehearsal_settings'),
    path('settings/updates/review/', views.upgrade_review_api, name='upgrade_review_api'),
    path('settings/updates/root-helper/', views.root_helper_install, name='root_helper_install'),
    path('settings/updates/force-restart/', views.force_restart_services, name='force_restart_services'),
    path('api/version-diagnostic/', views.version_diagnostic, name='version_diagnostic'),
    path('emergency-restart/', views.emergency_restart_webhook, name='emergency_restart_webhook'),
    path('api/update-status/', views.update_status_api, name='update_status_api'),
    path('settings/updates/refresh/', views.update_refresh_api, name='update_refresh_api'),
    path('api/update-progress/', views.update_progress_api, name='update_progress_api'),
]

# Test endpoint for database connection
from core.test_db_view import test_database_connection
urlpatterns.append(path('test-db/', test_database_connection, name='test_database'))

# Debug version endpoint
from core.debug_version_view import debug_version
urlpatterns.append(path('debug-version/', debug_version, name='debug_version'))

# Settings → Features → Secure Notes: the notes pages 404 while it is off.
# The link view (`secret/<token>/`) is left open: ticket secure messages are
# SecureNotes read through it, and a recipient holding a link that was
# already sent can still open it until it expires.
from core.feature_gates import gate_patterns  # noqa: E402
gate_patterns(urlpatterns, 'secure_notes_enabled', only={
    'secure_note_inbox', 'secure_note_sent', 'secure_note_create', 'secure_note_detail',
    'secure_note_delete', 'secure_note_link_created', 'secure_note_regenerate_link',
    'secure_note_analytics', 'secure_note_links_dashboard',
})
