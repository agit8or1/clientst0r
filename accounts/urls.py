"""
Accounts URL configuration
"""
from django.urls import path
from . import views
from . import access_group_views, authz_review_views, azure_link_review, roles_views
from . import quick_views
from . import shortcut_views
from . import oauth_views
from . import ldap_mapping_views
from . import identity_views
from . import passkey_views
from . import views_security_keys
from . import comanaged_views

app_name = 'accounts'

urlpatterns = [
    # Account lockout page (shown by django-axes after too many failed logins)
    path('locked/', views.lockout, name='lockout'),

    # LDAP group -> customer membership mappings (superuser only)
    path('ldap/group-mappings/', ldap_mapping_views.mapping_list, name='ldap_group_mappings'),
    path('ldap/group-mappings/<int:pk>/delete/', ldap_mapping_views.mapping_delete,
         name='ldap_group_mapping_delete'),

    # Azure AD OAuth
    path('auth/azure/login/', oauth_views.azure_login, name='azure_login'),
    path('auth/azure/callback/', oauth_views.azure_callback, name='azure_callback'),
    path('auth/azure/status/', oauth_views.azure_status, name='azure_status'),
    path('auth/azure/verify/', oauth_views.azure_verify, name='azure_verify'),
    path('auth/azure/link/', oauth_views.azure_link_start, name='azure_link_start'),
    path('auth/azure/unlink/', oauth_views.azure_unlink, name='azure_unlink'),
    path('users/<int:user_id>/azure-link/<int:request_id>/', oauth_views.azure_link_request_decide,
         name='azure_link_request_decide'),
    path('users/<int:user_id>/azure-unlink/', oauth_views.azure_admin_unlink, name='azure_admin_unlink'),
    path('users/older-microsoft-links/', azure_link_review.azure_link_review, name='azure_link_review'),
    path('users/older-microsoft-links/action/', azure_link_review.azure_link_review_action,
         name='azure_link_review_action'),

    path('switch/<int:org_id>/', views.switch_organization, name='switch_organization'),
    path('switch-global/', views.switch_to_global_view, name='switch_to_global_view'),
    path('access-management/', views.access_management, name='access_management'),

    # Quick Add
    path('quick/', quick_views.quick_add_menu, name='quick_add_menu'),
    path('quick/user/', quick_views.quick_user_add, name='quick_user_add'),
    path('profile/', views.profile, name='profile'),
    path('profile/edit/', views.profile_edit, name='profile_edit'),
    path('profile/email/<str:token>/', views.email_change_confirm, name='email_change_confirm'),
    path('profile/workspace-layout/', views.workspace_layout_set, name='workspace_layout'),
    # v3.17.230 — editable dashboard Quick Actions.
    path('profile/quick-actions/', views.quick_actions_edit, name='quick_actions_edit'),
    # Navbar shortcut strip (up to three pinned pages, MSP staff only).
    path('profile/shortcuts/', shortcut_views.shortcut_pins_edit, name='shortcut_pins_edit'),
    path('profile/toggle-theme/', views.toggle_theme, name='toggle_theme'),
    path('profile/password/', views.password_change, name='password_change'),
    path('profile/2fa/', views.two_factor_setup, name='two_factor_setup'),
    # Passkeys (WebAuthn, Phase 111.1): manage, sign-in second factor, step-up.
    path('profile/passkeys/', passkey_views.passkey_list, name='passkeys'),
    path('profile/passkeys/confirm/', passkey_views.passkey_confirm, name='passkey_confirm'),
    path('profile/passkeys/register/options/', passkey_views.passkey_register_options,
         name='passkey_register_options'),
    path('profile/passkeys/register/', passkey_views.passkey_register, name='passkey_register'),
    path('profile/passkeys/<int:pk>/delete/', passkey_views.passkey_delete, name='passkey_delete'),
    path('profile/passkeys/step-up/', passkey_views.passkey_step_up, name='passkey_step_up'),
    path('profile/passkeys/step-up/options/', passkey_views.passkey_step_up_options,
         name='passkey_step_up_options'),
    path('profile/passkeys/step-up/finish/', passkey_views.passkey_step_up_finish,
         name='passkey_step_up_finish'),
    # Security keys (151.11)
    path('profile/security-keys/', views_security_keys.security_keys_mine, name='security_keys_mine'),
    path('profile/security-keys/register/options/', views_security_keys.security_key_register_options,
         name='security_key_register_options'),
    path('profile/security-keys/register/', views_security_keys.security_key_register,
         name='security_key_register'),
    path('profile/security-keys/<int:pk>/revoke/', views_security_keys.security_key_revoke,
         name='security_key_revoke'),
    path('security-keys/', views_security_keys.security_keys_admin, name='security_keys_admin'),
    path('passkey/verify/', passkey_views.passkey_verify, name='passkey_verify'),
    path('passkey/verify/options/', passkey_views.passkey_verify_options, name='passkey_verify_options'),
    path('passkey/verify/finish/', passkey_views.passkey_verify_finish, name='passkey_verify_finish'),
    path('profile/mobile-sessions/revoke/', views.mobile_sessions_revoke, name='mobile_sessions_revoke'),
    path('profile/sessions/sign-out/', views.sessions_sign_out, name='sessions_sign_out'),

    # Organization Management
    path('organizations/', views.organization_list, name='organization_list'),
    path('organizations/create/', views.organization_create, name='organization_create'),
    path('organizations/merge/', views.organization_merge, name='organization_merge'),
    path('organizations/<int:org_id>/', views.organization_detail, name='organization_detail'),
    path('organizations/<int:org_id>/edit/', views.organization_edit, name='organization_edit'),
    # 77.10: co-managed IT access for the customer (switch + who holds the role).
    path('organizations/<int:org_id>/co-managed/', comanaged_views.comanaged_manage, name='comanaged_manage'),
    path('organizations/<int:org_id>/delete/', views.organization_delete, name='organization_delete'),
    path('organizations/<int:org_id>/sla/', views.organization_sla_overrides, name='organization_sla_overrides'),
    path('organizations/<int:org_id>/support-rating/', views.organization_support_rating, name='organization_support_rating'),
    path('organizations/<int:org_id>/service/<slug:service_slug>/', views.organization_service_info, name='organization_service_info'),

    # Member Management
    path('organizations/<int:org_id>/transfer-ownership/', views.ownership_transfer, name='ownership_transfer'),
    path('organizations/<int:org_id>/members/add/', views.member_add, name='member_add'),
    path('organizations/<int:org_id>/members/<int:member_id>/edit/', views.member_edit, name='member_edit'),
    path('organizations/<int:org_id>/members/<int:member_id>/remove/', views.member_remove, name='member_remove'),

    # User Management (Superuser Only)
    path('users/', views.user_list, name='user_list'),
    path('users/create/', views.user_create, name='user_create'),
    path('users/<int:user_id>/', views.user_detail, name='user_detail'),
    path('users/<int:user_id>/edit/', views.user_edit, name='user_edit'),
    path('users/<int:user_id>/add-membership/', views.user_add_membership, name='user_add_membership'),
    path('users/<int:user_id>/password/', views.user_password_reset, name='user_password_reset'),
    path('users/<int:user_id>/mobile-sessions/revoke/', views.mobile_sessions_revoke, name='user_mobile_sessions_revoke'),
    path('users/<int:user_id>/sessions/sign-out/', views.user_sessions_sign_out, name='user_sessions_sign_out'),
    path('users/<int:user_id>/delete/', views.user_delete, name='user_delete'),
    # Identity lifecycle (roadmap 111.2-111.4)
    path('users/<int:user_id>/offboard/', identity_views.offboard, name='offboard'),
    path('offboarding/<int:pk>/', identity_views.offboarding_record, name='offboarding_record'),
    path('users/<int:user_id>/break-glass/', identity_views.break_glass_set, name='break_glass_set'),
    path('break-glass/', identity_views.break_glass_list, name='break_glass'),
    path('break-glass/<int:pk>/acknowledge/', identity_views.break_glass_acknowledge,
         name='break_glass_acknowledge'),
    path('rotation-queue/', identity_views.rotation_queue, name='rotation_queue'),
    path('rotation-queue/<int:pk>/resolve/', identity_views.rotation_resolve, name='rotation_resolve'),
    path('access-reviews/', identity_views.access_review_list, name='access_review_list'),
    path('access-reviews/open/<int:org_id>/', identity_views.access_review_open, name='access_review_open'),
    path('access-reviews/schedule/<int:org_id>/', identity_views.access_review_schedule,
         name='access_review_schedule'),
    path('access-reviews/<int:pk>/', identity_views.access_review_detail, name='access_review_detail'),
    path('access-reviews/<int:pk>/items/<int:item_pk>/decide/', identity_views.access_review_decide,
         name='access_review_decide'),
    path('access-reviews/<int:pk>/complete/', identity_views.access_review_complete,
         name='access_review_complete'),

    # Role Management (RBAC)
    path('roles/', roles_views.role_list, name='role_list'),
    path('roles/create/', roles_views.role_create, name='role_create'),
    path('roles/<int:pk>/edit/', roles_views.role_edit, name='role_edit'),
    path('roles/<int:pk>/delete/', roles_views.role_delete, name='role_delete'),
    path('roles/<int:pk>/', roles_views.role_detail, name='role_detail'),
    path('roles/<int:pk>/clone/', roles_views.role_clone, name='role_clone'),
    path('roles/<int:pk>/archive/', roles_views.role_archive, name='role_archive'),
    path('roles/compare/', roles_views.role_compare, name='role_compare'),
    path('roles/why/', roles_views.access_explain, name='access_explain'),
    path('roles/catalog/', roles_views.permission_catalog, name='permission_catalog'),
    path('roles/review/', roles_views.review_list, name='role_review'),
    path('roles/authorization-review/', authz_review_views.authorization_review, name='authorization_review'),
    path('roles/authorization-review/action/', authz_review_views.authorization_review_action,
         name='authorization_review_action'),
    path('roles/portal-access/', roles_views.portal_access, name='portal_access'),
    path('roles/portal-access/<int:membership_id>/locations/', roles_views.portal_member_locations,
         name='portal_member_locations'),
    path('roles/access-groups/', access_group_views.access_group_list, name='access_group_list'),
    path('roles/access-groups/new/', access_group_views.access_group_edit, name='access_group_create'),
    path('roles/access-groups/<int:pk>/', access_group_views.access_group_edit, name='access_group_edit'),
    path('roles/access-groups/<int:pk>/reset-defaults/', access_group_views.access_group_reset_defaults,
         name='access_group_reset_defaults'),
    path('roles/access-groups/<int:pk>/delete/', access_group_views.access_group_delete,
         name='access_group_delete'),
    path('members/', views.member_list, name='member_list'),
    path('members/<int:user_id>/assign-role/', roles_views.member_role_assign, name='member_role_assign'),
    path('members/<int:member_id>/suspend/', views.member_suspend, name='member_suspend'),
    path('members/<int:member_id>/reactivate/', views.member_reactivate, name='member_reactivate'),
    # Portal user invite — consume the tokenized password-set link.
    path('portal/set-password/<uidb64>/<token>/', views.portal_set_password, name='portal_set_password'),
]
