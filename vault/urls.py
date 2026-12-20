"""
Vault URL configuration
"""
from django.urls import path
from . import views, extension_views
from . import views_classification
from . import views_access
from . import views_keys
from . import views_migration
from . import views_incidents
from . import views_lockdown
from . import views_copy_event
from . import views_dashboard
from . import views_setup
from . import views_hostproof
from . import views_metadata

app_name = 'vault'

urlpatterns = [
    # Browser extension API (Phase 28)
    # Token lifecycle — session-authed (used from Settings UI)
    path('api/extension/tokens/', extension_views.token_list, name='extension_token_list'),
    path('api/extension/tokens/issue/', extension_views.token_issue, name='extension_token_issue'),
    path('api/extension/tokens/<int:pk>/revoke/', extension_views.token_revoke, name='extension_token_revoke'),
    # Bearer-authed extension data endpoints (Phase 28 v3.17.328)
    path('api/extension/autofill/', extension_views.autofill, name='extension_autofill'),
    path('api/extension/sync/', extension_views.bulk_sync, name='extension_sync'),
    # TOTP / reveal / master-password verify (Phase 28 v3.17.329)
    path('api/extension/<int:pk>/totp/', extension_views.totp_code, name='extension_totp'),
    path('api/extension/<int:pk>/reveal/', extension_views.reveal, name='extension_reveal'),
    path('api/extension/verify-master/pair/', extension_views.verify_master_pair, name='extension_verify_master_pair'),
    path('api/extension/verify-master/nonce/', extension_views.verify_master_nonce, name='extension_verify_master_nonce'),
    path('api/extension/verify-master/', extension_views.verify_master, name='extension_verify_master'),
    # Strong-password generator (Phase 28 v3.17.330)
    path('api/extension/generate/', extension_views.generate, name='extension_generate'),
    path('', views.password_list, name='password_list'),
    path('datatables/', views.password_list_datatables, name='password_list_datatables'),
    path('create/', views.password_create, name='password_create'),
    path('<int:pk>/', views.password_detail, name='password_detail'),
    path('<int:pk>/edit/', views.password_edit, name='password_edit'),
    path('<int:pk>/delete/', views.password_delete, name='password_delete'),
    path('<int:pk>/reveal/', views.password_reveal, name='password_reveal'),
    path('<int:pk>/copied/', views_copy_event.copy_event, name='copy_event'),  # 151.13 rapid copy
    # Step-up re-authentication for entries whose access rule requires it (117.20).
    path('confirm-identity/', views.confirm_identity, name='confirm_identity'),
    # Phase 37 (v3.17.241) — Vault approval & break-glass workflow.
    path('<int:pk>/request-reveal/', views.password_request_reveal, name='password_request_reveal'),
    path('<int:pk>/break-glass/', views.password_break_glass, name='password_break_glass'),
    path('reveal-requests/', views.vault_reveal_request_list, name='reveal_request_list'),
    path('reveal-requests/<int:pk>/decide/', views.vault_reveal_request_decide, name='reveal_request_decide'),
    # Approvals, grants, checkouts, access review and offboarding (151.12).
    path('reveal-requests/<int:pk>/cancel/', views_access.reveal_request_cancel, name='reveal_request_cancel'),
    path('access/', views_access.access_overview, name='access_overview'),
    path('<int:pk>/grants/new/', views_access.password_grant_create, name='password_grant_create'),
    path('grants/<int:pk>/revoke/', views_access.grant_revoke, name='grant_revoke'),
    path('<int:pk>/checkout/', views_access.password_checkout, name='password_checkout'),
    path('checkouts/<int:pk>/check-in/', views_access.checkout_checkin, name='checkout_checkin'),
    path('access/review/', views_access.access_review, name='access_review'),
    path('access/offboarding/', views_access.offboarding_index, name='offboarding_index'),
    path('access/offboarding/<int:user_id>/', views_access.offboarding_report, name='offboarding_report'),
    path('<int:pk>/test-breach/', views.password_test_breach, name='password_test_breach'),
    path('<int:pk>/otp/', views.generate_otp_api, name='generate_otp'),
    path('<int:pk>/qrcode/', views.password_qrcode, name='password_qrcode'),

    # Utility APIs
    path('api/generate/', views.generate_password_api, name='generate_password_api'),
    path('api/strength/', views.check_password_strength_api, name='check_strength_api'),

    # Personal Vault (encrypted notes)
    path('personal/', views.personal_vault_list, name='personal_vault_list'),
    path('personal/create/', views.personal_vault_create, name='personal_vault_create'),
    path('personal/<int:pk>/', views.personal_vault_detail, name='personal_vault_detail'),
    path('personal/<int:pk>/edit/', views.personal_vault_edit, name='personal_vault_edit'),
    path('personal/<int:pk>/delete/', views.personal_vault_delete, name='personal_vault_delete'),

    # Access rules — GeoIP / IP / time-of-day gates (v3.17.163)
    path('access-rules/', views.access_rule_list, name='access_rule_list'),
    path('access-rules/new/', views.access_rule_form, name='access_rule_create'),
    path('access-rules/<int:pk>/edit/', views.access_rule_form, name='access_rule_edit'),
    path('access-rules/<int:pk>/delete/', views.access_rule_delete, name='access_rule_delete'),

    # Security classifications (151.7)
    path('classifications/', views_classification.classification_policy, name='classification_policy'),
    path('<int:pk>/classification/', views_classification.password_classification,
         name='password_classification'),
    # Key rotation jobs (151.10)
    path('security/', views_dashboard.security_dashboard, name='security_dashboard'),
    path('security/reuse-check/', views_dashboard.reuse_check, name='security_reuse_check'),  # 151.20
    path('security/setup/', views_setup.security_setup, name='security_setup'),
    path('security/setup/apply/', views_setup.security_setup_apply, name='security_setup_apply'),  # 151.22
    path('security/setup/validate/', views_setup.security_setup_validate, name='security_setup_validate'),
    path('security/keys/', views_keys.key_rotation, name='key_rotation'),
    path('security/migration/', views_migration.migration, name='migration'),  # 151.18
    # Suspicious access detection: incidents and rules (151.13)
    path('security/incidents/', views_incidents.incident_list, name='security_incidents'),
    path('security/incidents/<int:pk>/', views_incidents.incident_detail, name='security_incident_detail'),
    path('security/incidents/<int:pk>/action/', views_incidents.incident_action, name='security_incident_action'),
    path('security/detection/', views_incidents.detection_settings, name='security_detection'),

    # Emergency lockdown (151.14). Recovery is console-only (manage.py vault_lockdown recover).
    path('lockdown/', views_lockdown.lockdown_overview, name='lockdown_overview'),
    path('lockdown/activate/', views_lockdown.lockdown_activate, name='lockdown_activate'),
    path('lockdown/recovery-code/', views_lockdown.recovery_code, name='lockdown_recovery_code'),
    path('lockdown/<int:pk>/', views_lockdown.lockdown_detail, name='lockdown_detail'),
    path('lockdown/<int:pk>/review/', views_lockdown.lockdown_review_rebuild, name='lockdown_review_rebuild'),
    path('lockdown/<int:pk>/recover/', views_lockdown.lockdown_recover_ui, name='lockdown_recover_ui'),
    path('lockdown/web-recovery/', views_lockdown.lockdown_ui_recovery_setting, name='lockdown_ui_recovery_setting'),
    path('lockdown/tasks/<int:pk>/', views_lockdown.rotation_task_update, name='rotation_task_update'),
    # High-security (client-side encrypted) entries, 151.16 / 151.17 / 151.19. The unlock
    # state keeps its 151.14 name and lockdown answer.
    path('hp/state/', views_hostproof.state, name='hostproof_state'),
    path('hp/', views_hostproof.keys_page, name='hp_keys'),
    path('hp/enrol/', views_hostproof.enrol, name='hp_enrol'),
    path('hp/rewrap/', views_hostproof.rewrap, name='hp_rewrap'),
    path('hp/new/', views_hostproof.new_page, name='hp_new'),
    path('hp/new/create/', views_hostproof.entry_create, name='hp_create'),
    path('hp/new/recipients/', views_hostproof.new_entry_recipients, name='hp_new_recipients'),
    path('hp/entry/<int:pk>/', views_hostproof.entry_page, name='hp_entry'),
    path('hp/entry/<int:pk>/fetch/', views_hostproof.entry_fetch, name='hp_fetch'),
    path('hp/entry/<int:pk>/recipients/', views_hostproof.entry_recipients, name='hp_recipients'),
    path('hp/entry/<int:pk>/protect/', views_hostproof.entry_protect, name='hp_protect'),
    path('hp/entry/<int:pk>/confirm/', views_hostproof.entry_confirm, name='hp_confirm'),
    path('hp/entry/<int:pk>/write/', views_hostproof.entry_write, name='hp_write'),
    path('hp/entry/<int:pk>/share/', views_hostproof.entry_share, name='hp_share'),
    path('hp/entry/<int:pk>/unshare/', views_hostproof.entry_unshare, name='hp_unshare'),
    path('hp/recovery/', views_hostproof.recovery_page, name='hp_recovery'),
    path('hp/recovery/key/', views_hostproof.recovery_key_create, name='hp_recovery_key_create'),
    path('hp/recovery/key/retire/', views_hostproof.recovery_key_retire, name='hp_recovery_key_retire'),
    path('hp/recovery/user/<int:user_id>/', views_hostproof.recovery_user, name='hp_recovery_user'),
    path('security/metadata/', views_metadata.metadata_policy, name='metadata_policy'),  # 151.17
    # 151.19: personal recovery kit, pins, key-pair rotation, M-of-N recovery
    path('hp/kit/', views_hostproof.kit_set, name='hp_kit_set'),
    path('hp/kit/remove/', views_hostproof.kit_remove, name='hp_kit_remove'),
    path('hp/pins/', views_hostproof.pins_save, name='hp_pins'),
    path('hp/rotate/', views_hostproof.rotation_inventory, name='hp_rotation_inventory'),
    path('hp/rotate/start/', views_hostproof.rotation_start, name='hp_rotation_start'),
    path('hp/rotate/wraps/', views_hostproof.rotation_wraps, name='hp_rotation_wraps'),
    path('hp/rotate/finish/', views_hostproof.rotation_finish, name='hp_rotation_finish'),
    path('hp/rotate/cancel/', views_hostproof.rotation_cancel, name='hp_rotation_cancel'),
    path('hp/recovery/request/', views_hostproof.recovery_request_open, name='hp_recovery_request'),
    path('hp/recovery/request/<int:request_id>/material/', views_hostproof.recovery_request_material,
         name='hp_recovery_request_material'),
    path('hp/recovery/request/<int:request_id>/release/', views_hostproof.recovery_request_release,
         name='hp_recovery_request_release'),
    path('hp/recovery/request/<int:request_id>/collect/', views_hostproof.recovery_request_collect,
         name='hp_recovery_request_collect'),
    # 151.16: high-security My Vault items
    path('hp/personal/new/', views_hostproof.personal_new_page, name='hp_personal_new'),
    path('hp/personal/new/create/', views_hostproof.personal_create, name='hp_personal_create'),
    path('hp/personal/<int:pk>/', views_hostproof.personal_page, name='hp_personal'),
    path('hp/personal/<int:pk>/fetch/', views_hostproof.personal_fetch, name='hp_personal_fetch'),
    path('hp/personal/<int:pk>/protect/', views_hostproof.personal_protect, name='hp_personal_protect'),
    path('hp/personal/<int:pk>/confirm/', views_hostproof.personal_confirm, name='hp_personal_confirm'),
    path('hp/personal/<int:pk>/write/', views_hostproof.personal_write, name='hp_personal_write'),
]
