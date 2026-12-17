"""
Accounts models - Memberships and Roles
"""
import contextlib
import threading

from django.db import models

from core.backgrounds import (
    DEFAULT_STARTING_PRESET, PRESET_CHOICES,
)
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver
from core.models import Organization, BaseModel


# Opt-in flag for the create_default_membership signal. By default the signal
# is OFF — silently auto-attaching every newly-created user to the first
# active org polluted org Members lists with users that were never invited.
# Enable it explicitly for code paths that legitimately want it (e.g. the
# self-signup flow on a single-tenant install) by wrapping the User.create
# call in `with _enable_auto_membership(): ...`.
_auto_membership_state = threading.local()


@contextlib.contextmanager
def _enable_auto_membership():
    prev = getattr(_auto_membership_state, 'enabled', False)
    _auto_membership_state.enabled = True
    try:
        yield
    finally:
        _auto_membership_state.enabled = prev


class Role(models.TextChoices):
    """
    Role definitions for RBAC.
    """
    ADMIN = 'admin', 'Admin'
    EDITOR = 'editor', 'Editor'
    OWNER = 'owner', 'Owner'
    READONLY = 'readonly', 'Read-Only'


class Membership(BaseModel):
    """
    User membership in an organization with a role.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='memberships')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='memberships')
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.READONLY)
    role_template = models.ForeignKey(
        'RoleTemplate',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='memberships',
        help_text='Granular role template (overrides simple role if set)'
    )
    is_active = models.BooleanField(default=True)
    is_org_admin = models.BooleanField(
        default=False,
        help_text='Org Admin: lets a portal user manage which other members of '
                  'the same organization can access vault items shared in '
                  '`org_admin_managed` mode. Independent of the staff Admin '
                  'role; only meaningful for client portal users.'
    )
    invited_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='invited_memberships')
    invited_at = models.DateTimeField(auto_now_add=True)
    # Set when the membership was created by an LDAP group mapping. Only
    # these memberships are ever changed by directory sign-ins; memberships
    # created by hand (this is null) are never touched by the mapping.
    ldap_group_mapping = models.ForeignKey(
        'LDAPGroupMapping', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='memberships',
        help_text='LDAP group mapping that manages this membership, if any')

    # Additional roles held in this same membership. Their permissions add to
    # the primary role's (additive grants, no deny); they share this
    # membership's organization and record scope, so they never carry a
    # permission into another organization or a wider scope.
    additional_roles = models.ManyToManyField(
        'RoleTemplate', blank=True, related_name='additional_memberships',
        help_text='Extra roles in this organization; permissions add up.')

    # Record scope: which of the organization's records the roles above
    # apply to (accounts.scope). 'organization' is every record, as before.
    SCOPE_ORGANIZATION, SCOPE_OWN, SCOPE_ASSIGNED = 'organization', 'own', 'assigned'
    RECORD_SCOPE_CHOICES = [
        (SCOPE_ORGANIZATION, 'Every record of the organization'),
        (SCOPE_ASSIGNED, 'Records assigned to the user'),
        (SCOPE_OWN, 'Records the user created or requested'),
    ]
    record_scope = models.CharField(max_length=20, choices=RECORD_SCOPE_CHOICES,
                                    default=SCOPE_ORGANIZATION,
                                    help_text='Which records of this organization the roles apply to.')

    class Meta:
        db_table = 'memberships'
        unique_together = [['user', 'organization']]
        ordering = ['-created_at']

    def __str__(self):
        if self.role_template:
            return f"{self.user.username} - {self.organization.name} ({self.role_template.name})"
        return f"{self.user.username} - {self.organization.name} ({self.get_role_display()})"

    def get_permissions(self):
        """Permissions object for this membership.

        The primary role (role template, or the built-in flags of the simple
        role when no template is set) plus any additional roles of this same
        membership, added together. Never anything from another membership.
        """
        primary = self._primary_permissions()
        extras = self._additional_role_list()
        if not extras:
            return primary
        from .permission_utils import CombinedPermissions
        return CombinedPermissions(primary, extras)

    def _additional_role_list(self):
        if not self.pk:
            return []
        cache = getattr(self, '_prefetched_objects_cache', {}) or {}
        if 'additional_roles' in cache:
            return list(cache['additional_roles'])
        if not hasattr(self, '_additional_roles_memo'):
            self._additional_roles_memo = list(self.additional_roles.all())
        return self._additional_roles_memo

    def is_owner(self):
        """Organization owner: a template with `org_owner`, or the simple
        Owner role when no template is set."""
        if not self.is_active:
            return False
        if self.role_template_id:
            return bool(self.role_template.org_owner)
        return self.role == Role.OWNER

    def _primary_permissions(self):
        if self.role_template:
            return self.role_template
        return derive_legacy_flags(self._legacy_namespace(), self.role)

    def _legacy_namespace(self):
        # Fall back to simple role - create temporary permission object
        from types import SimpleNamespace
        extra = LEGACY_ROLE_EXTRA_FLAGS.get(self.role, LEGACY_ROLE_EXTRA_FLAGS[Role.READONLY])
        if self.role == Role.OWNER:
            return SimpleNamespace(**extra,
                vault_view=True, vault_create=True, vault_edit=True, vault_delete=True,
                vault_export=True, vault_view_password=True,
                vault_manage_access_rules=True,
                vault_extension_use=True, vault_extension_offline_cache=True,
                assets_view=True, assets_create=True, assets_edit=True, assets_delete=True,
                docs_view=True, docs_create=True, docs_edit=True, docs_delete=True, docs_publish=True,
                files_view=True, files_upload=True, files_delete=True,
                monitoring_view=True, monitoring_create=True, monitoring_edit=True,
                monitoring_delete=True, monitoring_trigger=True,
                integrations_view=True, integrations_configure=True, integrations_sync=True,
                audit_view=True, audit_export=True,
                org_view_members=True, org_invite_members=True, org_manage_members=True,
                org_manage_settings=True,
                api_access=True, api_keys_manage=True,
                # KB
                kb_view_articles=True, kb_edit_articles=True, kb_move_articles=True,
                kb_manage_categories=True, kb_publish_articles=True,
                # Reports + financials (v3.17.145) — Owner: all True
                reports_view_dashboards=True, reports_view_financial=True, view_profitability=True,
                reports_view_sla=True, reports_view_capacity=True,
                reports_manage_dashboards=True, reports_manage_scheduled=True,
                resourcing_view_team=True, resourcing_manage_cost_rates=True,
                resourcing_approve_leave=True, resourcing_manage_holidays=True,
                billing_view_invoices=True, billing_send_invoices=True,
                billing_record_payments=True, billing_view_aging=True,
                # Procurement (Phase 4) — Owner: all True
                procurement_view=True, procurement_create_pr=True,
                procurement_approve_pr=True, procurement_create_po=True,
                procurement_send_po=True,
                # CRM (Phase 5) — Owner: all True
                crm_view=True, crm_create_lead=True,
                crm_manage_pipeline=True, crm_manage_campaigns=True,
                crm_view_forecast=True,
                # Change management (Phase 6.1) — Owner: all True
                change_view=True, change_create=True,
                change_approve_cab=True, change_implement=True,
                # Problem management (Phase 6.2) — Owner: all True
                problem_view=True, problem_create=True,
                problem_assign=True, problem_resolve=True,
                # Release + catalog governance (Phase 6.3) — Owner: all True
                release_view=True, release_manage=True, release_freeze=True,
                catalog_propose_change=True, catalog_approve_change=True,
                # PSA Tickets (v3.17.477) — Owner: all True
                tickets_view=True, tickets_create=True, tickets_edit=True,
                tickets_assign=True, tickets_view_all=True,
                tickets_close=True, tickets_delete=True,
            )
        elif self.role == Role.ADMIN:
            return SimpleNamespace(**extra,
                vault_view=True, vault_create=True, vault_edit=True, vault_delete=True,
                vault_export=True, vault_view_password=True,
                vault_manage_access_rules=True,
                vault_extension_use=True, vault_extension_offline_cache=True,
                assets_view=True, assets_create=True, assets_edit=True, assets_delete=True,
                docs_view=True, docs_create=True, docs_edit=True, docs_delete=True, docs_publish=True,
                files_view=True, files_upload=True, files_delete=True,
                monitoring_view=True, monitoring_create=True, monitoring_edit=True,
                monitoring_delete=True, monitoring_trigger=True,
                integrations_view=True, integrations_configure=True, integrations_sync=True,
                audit_view=True, audit_export=True,
                org_view_members=True, org_invite_members=True, org_manage_members=False,
                org_manage_settings=False,
                api_access=True, api_keys_manage=False,
                # KB
                kb_view_articles=True, kb_edit_articles=True, kb_move_articles=True,
                kb_manage_categories=True, kb_publish_articles=True,
                # Reports + financials (v3.17.145) — Admin: all True except
                # reports_manage_scheduled (admins typically delegate that).
                reports_view_dashboards=True, reports_view_financial=True, view_profitability=True,
                reports_view_sla=True, reports_view_capacity=True,
                reports_manage_dashboards=True, reports_manage_scheduled=False,
                resourcing_view_team=True, resourcing_manage_cost_rates=True,
                resourcing_approve_leave=True, resourcing_manage_holidays=True,
                billing_view_invoices=True, billing_send_invoices=True,
                billing_record_payments=True, billing_view_aging=True,
                # Procurement (Phase 4) — Admin: all True
                procurement_view=True, procurement_create_pr=True,
                procurement_approve_pr=True, procurement_create_po=True,
                procurement_send_po=True,
                # CRM (Phase 5) — Admin: all True
                crm_view=True, crm_create_lead=True,
                crm_manage_pipeline=True, crm_manage_campaigns=True,
                crm_view_forecast=True,
                # Change management (Phase 6.1) — Admin: all True
                change_view=True, change_create=True,
                change_approve_cab=True, change_implement=True,
                # Problem management (Phase 6.2) — Admin: all True
                problem_view=True, problem_create=True,
                problem_assign=True, problem_resolve=True,
                # Release + catalog governance (Phase 6.3) — Admin: all True
                release_view=True, release_manage=True, release_freeze=True,
                catalog_propose_change=True, catalog_approve_change=True,
                # PSA Tickets (v3.17.477) — Admin: all True
                tickets_view=True, tickets_create=True, tickets_edit=True,
                tickets_assign=True, tickets_view_all=True,
                tickets_close=True, tickets_delete=True,
            )
        elif self.role == Role.EDITOR:
            return SimpleNamespace(**extra,
                vault_view=True, vault_create=True, vault_edit=True, vault_delete=False,
                vault_export=False, vault_view_password=True,
                vault_manage_access_rules=False,
                vault_extension_use=True, vault_extension_offline_cache=False,
                assets_view=True, assets_create=True, assets_edit=True, assets_delete=False,
                docs_view=True, docs_create=True, docs_edit=True, docs_delete=False, docs_publish=False,
                files_view=True, files_upload=True, files_delete=False,
                monitoring_view=True, monitoring_create=True, monitoring_edit=True,
                monitoring_delete=False, monitoring_trigger=True,
                integrations_view=True, integrations_configure=False, integrations_sync=False,
                audit_view=False, audit_export=False,
                org_view_members=True, org_invite_members=False, org_manage_members=False,
                org_manage_settings=False,
                api_access=True, api_keys_manage=False,
                # KB — Editor can view/edit/move/publish, but NOT manage_categories
                kb_view_articles=True, kb_edit_articles=True, kb_move_articles=True,
                kb_manage_categories=False, kb_publish_articles=True,
                # Reports + financials (v3.17.145) — Editor (techs):
                # dashboards-only, no financial/sla/capacity/billing.
                reports_view_dashboards=True, reports_view_financial=False,
                reports_view_sla=False, reports_view_capacity=False,
                reports_manage_dashboards=False, reports_manage_scheduled=False,
                resourcing_view_team=False, resourcing_manage_cost_rates=False,
                resourcing_approve_leave=False, resourcing_manage_holidays=False,
                billing_view_invoices=False, billing_send_invoices=False,
                billing_record_payments=False, billing_view_aging=False,
                # Procurement (Phase 4) — Editor (techs):
                # can view + file PRs; cannot approve PRs or create/send POs.
                procurement_view=True, procurement_create_pr=True,
                procurement_approve_pr=False, procurement_create_po=False,
                procurement_send_po=False,
                # CRM (Phase 5) — Editor: view + create_lead + manage_pipeline,
                # campaigns + forecast off.
                crm_view=True, crm_create_lead=True,
                crm_manage_pipeline=True, crm_manage_campaigns=False,
                crm_view_forecast=False,
                # Change management (Phase 6.1) — Editor: view + create only.
                change_view=True, change_create=True,
                change_approve_cab=False, change_implement=False,
                # Problem management (Phase 6.2) — Editor: view + create only.
                problem_view=True, problem_create=True,
                problem_assign=False, problem_resolve=False,
                # Release + catalog governance (Phase 6.3) — Editor: view + propose.
                release_view=True, release_manage=False, release_freeze=False,
                catalog_propose_change=True, catalog_approve_change=False,
                # PSA Tickets (v3.17.477) — Editor (techs): file + work,
                # no reassign or hard-delete.
                tickets_view=True, tickets_create=True, tickets_edit=True,
                tickets_assign=False, tickets_view_all=False,
                tickets_close=True, tickets_delete=False,
            )
        else:  # READONLY
            return SimpleNamespace(**extra,
                vault_view=True, vault_create=False, vault_edit=False, vault_delete=False,
                vault_export=False, vault_view_password=False,
                vault_manage_access_rules=False,
                vault_extension_use=False, vault_extension_offline_cache=False,
                assets_view=True, assets_create=False, assets_edit=False, assets_delete=False,
                docs_view=True, docs_create=False, docs_edit=False, docs_delete=False, docs_publish=False,
                files_view=True, files_upload=False, files_delete=False,
                monitoring_view=True, monitoring_create=False, monitoring_edit=False,
                monitoring_delete=False, monitoring_trigger=False,
                integrations_view=True, integrations_configure=False, integrations_sync=False,
                audit_view=False, audit_export=False,
                org_view_members=True, org_invite_members=False, org_manage_members=False,
                org_manage_settings=False,
                api_access=False, api_keys_manage=False,
                # KB — read-only sees articles but cannot mutate
                kb_view_articles=True, kb_edit_articles=False, kb_move_articles=False,
                kb_manage_categories=False, kb_publish_articles=False,
                # Reports + financials (v3.17.145) — Read-Only:
                # dashboards only, nothing else.
                reports_view_dashboards=True, reports_view_financial=False,
                reports_view_sla=False, reports_view_capacity=False,
                reports_manage_dashboards=False, reports_manage_scheduled=False,
                resourcing_view_team=False, resourcing_manage_cost_rates=False,
                resourcing_approve_leave=False, resourcing_manage_holidays=False,
                billing_view_invoices=False, billing_send_invoices=False,
                billing_record_payments=False, billing_view_aging=False,
                # Procurement (Phase 4) — Read-Only: only view.
                procurement_view=True, procurement_create_pr=False,
                procurement_approve_pr=False, procurement_create_po=False,
                procurement_send_po=False,
                # CRM (Phase 5) — Read-Only: only crm_view.
                crm_view=True, crm_create_lead=False,
                crm_manage_pipeline=False, crm_manage_campaigns=False,
                crm_view_forecast=False,
                # Change management (Phase 6.1) — Read-Only: view only.
                change_view=True, change_create=False,
                change_approve_cab=False, change_implement=False,
                # Problem management (Phase 6.2) — Read-Only: view only.
                problem_view=True, problem_create=False,
                problem_assign=False, problem_resolve=False,
                # Release + catalog governance (Phase 6.3) — Read-Only: view only.
                release_view=True, release_manage=False, release_freeze=False,
                catalog_propose_change=False, catalog_approve_change=False,
                # PSA Tickets (v3.17.477) — Read-Only: view only.
                tickets_view=True, tickets_create=False, tickets_edit=False,
                tickets_assign=False, tickets_view_all=False,
                tickets_close=False, tickets_delete=False,
            )

    def can_read(self):
        return True  # All roles can read

    def can_write(self):
        """Generic write permission check."""
        perms = self.get_permissions()
        return any([
            perms.vault_create, perms.assets_create, perms.docs_create,
            perms.files_upload, perms.monitoring_create
        ])

    def can_admin(self):
        """Check if user has admin privileges (can manage roles and organization settings).

        The simple Owner / Admin role counts only when no role template is
        set: a template overrides the simple role (its help text always said
        so), so a membership saved as Owner with the Read-Only template is
        not an administrator.
        """
        if not self.role_template_id and self.role in [Role.OWNER, Role.ADMIN]:
            return True
        perms = self.get_permissions()
        return bool(getattr(perms, 'org_manage_settings', False) or getattr(perms, 'roles_manage', False))

    def can_manage_users(self):
        perms = self.get_permissions()
        return perms.org_manage_members

    def can_manage_integrations(self):
        perms = self.get_permissions()
        return perms.integrations_configure

    def has_permission(self, permission_name):
        """Check if user has a specific permission."""
        perms = self.get_permissions()
        return getattr(perms, permission_name, False)


# Permissions added by the roles & access program, for memberships without
# a role template (the simple Owner / Admin / Editor / Read-Only role). They
# keep what each simple role could already do once the new flags are
# checked: Owner and Admin managed roles (can_admin), Owner managed members
# and is the owner; every staff member saw internal notes; writers could
# work quotes. Contract and customer-portal extras (billing contact, contract
# reviewer / signer, request approver) stay off: they are new.
LEGACY_ROLE_EXTRA_FLAGS = {
    Role.OWNER: dict(org_owner=True, org_manage_privileged=True, roles_manage=True,
                     tickets_view_internal=True, quotes_view=True, quotes_edit=True, quotes_send=True,
                     quotes_approve_discount=True,
                     contracts_view=True, contracts_view_pricing=True, contracts_edit_draft=True,
                     contracts_manage_templates=True, contracts_submit_approval=True,
                     contracts_approve=True, contracts_send=True, contracts_manage_links=True,
                     contracts_countersign=True, contracts_void=True, contracts_download_signed=True,
                     contracts_view_audit=True, contracts_settings=True),
    Role.ADMIN: dict(roles_manage=True, tickets_view_internal=True, quotes_view=True, quotes_edit=True,
                     quotes_send=True, quotes_approve_discount=True),
    Role.EDITOR: dict(tickets_view_internal=True, quotes_view=True, quotes_edit=True, quotes_send=True),
    Role.READONLY: dict(tickets_view_internal=True, quotes_view=True),
}

# Customer-portal permissions of the simple roles (portal permissions program,
# accounts.portal_access). Nothing is implied any more: the simple Owner and
# Admin roles are the customer's administrators and keep every portal
# permission; Editor (who already edits the customer's documentation and
# assets) sees the organization's tickets and files / replies, but does not
# approve or see coworkers' agreement evidence; Read-Only (what the portal invite used to give on its own) holds none. Any
# other portal access is an explicit grant: a customer role, or one of the
# customer add-on roles (Ticket Contributor, Organization Ticket Viewer,
# Request Approver, Agreement Evidence Viewer) added to the membership.
# Before this change every simple role held all five; existing customer
# memberships were given explicit add-ons where their access is kept
# (accounts.portal_access, `manage.py portal_access_impact`).
PORTAL_ACCESS_FLAGS = ('portal_tickets_view_org', 'portal_tickets_create', 'portal_tickets_reply',
                       'portal_approve_requests', 'portal_agreements_view_org')
LEGACY_ROLE_PORTAL_FLAGS = {
    Role.OWNER: frozenset(PORTAL_ACCESS_FLAGS),
    Role.ADMIN: frozenset(PORTAL_ACCESS_FLAGS),
    Role.EDITOR: frozenset({'portal_tickets_view_org', 'portal_tickets_create', 'portal_tickets_reply'}),
    Role.READONLY: frozenset(),
}



THREAT_VIEW_KEYS = ('threat_view_scores', 'threat_view_details', 'threat_view_history',
                    'threat_view_recommendations', 'threat_view_intel')  # threat_view_intel: accounts 0081
THREAT_WORK_KEYS = ('threat_create_assessments', 'threat_edit_assessments', 'threat_manage_evidence',
                    'threat_manage_findings', 'threat_manage_watchlists')
THREAT_MANAGE_KEYS = ('threat_view_sensitive', 'threat_verify_controls', 'threat_resolve_findings',
                      'threat_approve_exceptions', 'threat_accept_risk', 'threat_manage_scoring',
                      'threat_manage_templates', 'threat_view_costs', 'threat_generate_reports',
                      'threat_publish_reports', 'threat_export', 'threat_view_global_dashboard',
                      'threat_confirm_ai', 'threat_ai_generate',
                      # accounts 0081 (Phase 119)
                      'threat_confirm_applicability', 'threat_mark_not_affected', 'threat_manage_campaigns',
                      'threat_run_sync')
THREAT_EXPLICIT_ONLY_KEYS = ('threat_manage_integrations', 'threat_manage_notifications',
                             'threat_approve_ai_adjustments',
                             'threat_manage_intel_sources', 'threat_manage_catalog')  # accounts 0081


def _threat_legacy_flags(owner, admin, writer):
    manage = owner or admin
    out = {k: True for k in THREAT_VIEW_KEYS}
    out.update({k: bool(manage or writer) for k in THREAT_WORK_KEYS})
    out.update({k: bool(manage) for k in THREAT_MANAGE_KEYS})
    out.update({k: False for k in THREAT_EXPLICIT_ONLY_KEYS})
    return out


def derive_legacy_flags(ns, role):
    """Permissions added after the simple roles were defined, derived from
    what the simple role could already do (same rule accounts 0046 applies to
    existing role templates), so simple-role members keep their access."""
    g = lambda k: bool(getattr(ns, k, False))  # noqa: E731
    owner = role == Role.OWNER
    writer = any(g(k) for k in ('vault_create', 'assets_create', 'docs_create', 'files_upload',
                                'monitoring_create'))
    derived = {
        # Customer portal: per simple role (LEGACY_ROLE_PORTAL_FLAGS).
        **{k: k in LEGACY_ROLE_PORTAL_FLAGS.get(role, frozenset()) for k in PORTAL_ACCESS_FLAGS},
        'billing_approve_invoices': g('billing_send_invoices'),
        'billing_issue_credit': g('billing_send_invoices'),
        'billing_manage_charges': g('billing_send_invoices'),
        # Sales tax configuration (tax app): whoever manages the
        # organization's settings.
        'manage_tax_settings': owner or g('org_manage_settings'),
        'crm_approve_commissions': g('crm_view_forecast'),
        'timesheets_approve': g('resourcing_approve_leave'),
        'reports_export': True,
        'vehicles_view': True,
        'vehicles_manage': writer,
        'scheduling_manage_wallboard': g('org_manage_settings'),
        'psa_manage_workflow_rules': g('org_manage_settings'),
        'resourcing_view_payroll': owner,
        'pricing_manage_price_books': owner,
        'pricing_manage_service_plans': owner,
        'pricing_manage_labor_rate_cards': owner,
        'pricing_approve_discounts': owner,
        'pricing_view_internal_cost_rates': owner or g('resourcing_view_team'),
        'vault_approve_reveal': g('vault_view_password'),
        'netconfig_view_configs': g('vault_view_password'),
        'integrations_view_synced_psa': g('integrations_view'),
        'docs_view_internal': False,
        # Edit in Microsoft 365: new, customer users only when explicitly
        # granted (MSP staff follow their edit permission on the file).
        'office_edit_in_m365': False,
        # Software licensing (staff only): managing follows settings admin.
        'manage_licensing': g('org_manage_settings'),
        # Single sign-on settings: new, never derived from a simple role.
        'manage_sso_settings': False,
        # Payment processing: new, never derived from an older permission.
        'process_refunds': False,
        'manage_payment_providers': False,
        # Customer onboarding wizard: owners and administrators keep what they
        # could already do (create clients, edit quotes and contracts).
        'manage_customer_onboarding': g('org_manage_settings'),
        # Cost / margin visibility split out of reports_view_financial
        # (accounts 0051): whoever could see financial reports keeps it.
        'view_profitability': g('reports_view_financial'),
        'manage_health_score_settings': g('org_manage_settings'),
        # Compliance evidence packs (accounts 0079, 117.43): every simple
        # role keeps what it reached before - MSP staff through any
        # membership, customer users only as Owner or Admin (compliance
        # checks the membership role as well).
        'compliance_evidence': True,
        # Vault security (accounts 0081, 151.2): new, explicit grants only.
        'vault_security_view': False,
        'vault_security_admin': False,
        # Pricing Advisor (accounts 0051): whoever could already send
        # invoices and read financial reports may act on recommendations.
        'act_on_pricing_recommendations': g('reports_view_financial') and g('billing_send_invoices'),
        # Threat & Exposure Assessment (accounts 0080, Phase 118): a new
        # module, so nothing to preserve. Simple roles: Owner / Admin
        # (organization settings) manage it, writers work assessments,
        # everyone reads scores and history. Customer users hold only the
        # customer-assignable keys and only while customer-facing risk
        # visibility is on (threat_exposure.access); AI adjustment approval,
        # integrations and notifications stay explicit grants.
        **_threat_legacy_flags(owner, g('org_manage_settings'), writer),
        # Shared event layer (accounts 0064): follows the security alert flags.
        'events_view': g('security_alerts_view'),
        'events_link': g('security_alerts_acknowledge'),
        'events_manage_ingestion': g('security_alerts_manage_connections'),
    }
    for k, v in derived.items():
        if not hasattr(ns, k):
            setattr(ns, k, v)
    return ns


class UserType(models.TextChoices):
    """
    User type definitions for MSP model.
    """
    ORG_USER = 'org_user', 'Organization User (Client)'
    STAFF = 'staff', 'Staff User (MSP Tech)'


class UserProfile(BaseModel):
    """
    Extended user profile with additional information.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')

    # User Type (MSP Model)
    user_type = models.CharField(
        max_length=20,
        choices=UserType.choices,
        default=UserType.ORG_USER,
        help_text='Staff users have global access across all organizations. Org users only see their assigned organizations.'
    )

    # Global Role Template (for Staff Users only)
    global_role_template = models.ForeignKey(
        'RoleTemplate',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='staff_users',
        help_text='For staff users: role template that applies globally across all organizations'
    )

    # Client scope (MSP staff only): which customers the global role reaches.
    # 'all' is every client, as before. 'assigned' is the customers where the
    # technician holds a live technician access assignment; 'selected' the
    # organizations listed in scope_organizations. Customer users are always
    # bounded by their memberships instead.
    CLIENT_SCOPE_ALL, CLIENT_SCOPE_ASSIGNED, CLIENT_SCOPE_SELECTED = 'all', 'assigned', 'selected'
    CLIENT_SCOPE_CHOICES = [
        (CLIENT_SCOPE_ALL, 'All clients'),
        (CLIENT_SCOPE_ASSIGNED, 'Clients with a technician access assignment'),
        (CLIENT_SCOPE_SELECTED, 'Selected organizations only'),
    ]
    client_scope = models.CharField(max_length=20, choices=CLIENT_SCOPE_CHOICES, default=CLIENT_SCOPE_ALL,
                                    help_text='MSP staff: which clients the global role applies to.')
    scope_organizations = models.ManyToManyField(
        'core.Organization', blank=True, related_name='+',
        help_text="MSP staff with 'Selected organizations only': the organizations they reach.")
    # Record scope of the global role (MSP staff), like Membership.record_scope.
    record_scope = models.CharField(max_length=20, choices=[
        ('organization', 'Every record of the clients in scope'),
        ('assigned', 'Records assigned to the user'),
        ('own', 'Records the user created'),
    ], default='organization', help_text='MSP staff: which records of in-scope clients the global role covers.')

    # Sign out everywhere (accounts.session_epoch): every web session issued
    # before this moment is ended on its next request. Null = never used.
    sessions_valid_after = models.DateTimeField(
        null=True, blank=True,
        help_text='Web sessions signed in before this time are signed out on their next request.')

    # Break-glass account (roadmap 111.4, accounts.break_glass): an emergency
    # local account. Every sign-in or key use by it raises an alert. Set and
    # cleared by a superuser only (with a fresh password confirmation); the
    # account itself can never clear its own flag.
    is_break_glass = models.BooleanField(
        default=False,
        help_text='Emergency (break-glass) account: every use alerts the administrators.')
    break_glass_set_at = models.DateTimeField(null=True, blank=True)
    break_glass_set_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='+')

    # Name fields
    phone = models.CharField(max_length=50, blank=True)
    title = models.CharField(max_length=100, blank=True, help_text='Job title')
    department = models.CharField(max_length=100, blank=True)
    
    # Avatar
    avatar = models.ImageField(upload_to='avatars/', null=True, blank=True)
    
    # Preferences
    timezone = models.CharField(max_length=50, default='UTC')
    time_format = models.CharField(max_length=2, default='24', choices=[
        ('12', '12-hour (AM/PM)'),
        ('24', '24-hour'),
    ])
    LOCALE_CHOICES = [
        ('en-us', 'English (US)'),
        ('es',    'Spanish'),
        ('fr',    'French'),
        ('de',    'German'),
        ('pt-br', 'Portuguese (Brazil)'),
    ]
    locale = models.CharField(max_length=10, default='en-us', choices=LOCALE_CHOICES)
    # v3.17.677 — new profiles start on Professional Dark; an existing profile
    # keeps the theme it already holds (a field default only fills new rows).
    theme = models.CharField(max_length=30, default='professional', choices=[
        ('professional', 'Professional Dark'),
        # 113.5: Default Blue or Professional Dark, whichever matches the
        # device's light/dark setting (static/js/theme_system.js).
        ('system', 'System (follows your device: light or dark)'),
        ('dark', 'Dark Mode'),
        ('default', 'Default Blue'),
        ('dracula', 'Dracula'),
        ('green', 'Forest Green'),
        ('gruvbox', 'Gruvbox'),
        ('monokai', 'Monokai'),
        ('nord', 'Nord (Arctic)'),
        ('ocean', 'Ocean Blue'),
        ('purple', 'Purple Haze'),
        ('solarized', 'Solarized Light'),
        ('sunset', 'Sunset Orange'),
    ])

    # Background Settings
    # v3.17.677 — a new profile starts with no wallpaper (the plain surface of
    # its theme); the presets, custom uploads and random images stay available
    # as options. Before that (v3.17.552) new profiles started on Navy Space.
    # Every control below stays the user's to change, and an existing profile
    # keeps whatever it already holds because a field default only applies to
    # a row that does not exist yet.
    background_mode = models.CharField(max_length=20, default='none', choices=[
        ('custom', 'Custom Upload'),
        ('none', 'No Background Image'),
        ('preset', 'Preset Abstract Backgrounds'),
        ('random', 'Random from Internet'),
        ('solid_color', 'Solid Color'),
    ])
    background_image = models.ImageField(
        upload_to='backgrounds/',
        null=True,
        blank=True,
        help_text='Custom background image for your profile'
    )
    background_color = models.CharField(
        max_length=7,
        default='#1a1a2e',
        blank=True,
        help_text='Solid background color (hex code)'
    )
    preset_background = models.CharField(
        max_length=50,
        default=DEFAULT_STARTING_PRESET,
        blank=True,
        # Was a hand-maintained copy of this list; the URLs lived separately in
        # the context processor and nothing kept the two in step.
        choices=PRESET_CHOICES,
        help_text='Select a preset abstract background'
    )

    # 2FA Settings
    two_factor_enabled = models.BooleanField(default=False)
    two_factor_method = models.CharField(max_length=20, choices=[
        ('totp', 'Authenticator App'),
        ('email', 'Email'),
        ('sms', 'SMS'),
    ], default='totp', blank=True)
    
    # Security
    last_login_ip = models.GenericIPAddressField(null=True, blank=True)
    failed_login_attempts = models.IntegerField(default=0)
    account_locked_until = models.DateTimeField(null=True, blank=True)
    
    # Notifications
    email_notifications = models.BooleanField(default=True)
    # Roadmap 52.25: realtime sends each notification e-mail as it happens;
    # hourly/daily/weekly queue them as EmailDigestItem rows that the
    # send_email_digests task sends as one e-mail (accounts/digests.py).
    notification_frequency = models.CharField(max_length=20, choices=[
        ('daily', 'Daily Digest'),
        ('hourly', 'Hourly Digest'),
        ('realtime', 'Real-time'),
        ('weekly', 'Weekly Digest'),
    ], default='realtime')

    # Tech notification preferences (PSA dispatch)
    notify_assigned_email = models.BooleanField(
        default=True,
        help_text='Send me an email when a PSA ticket is assigned to me.',
    )
    notify_assigned_sms = models.BooleanField(
        default=False,
        help_text='Text my UserProfile.phone when a PSA ticket is assigned to me. '
                  'Requires SMS to be configured globally and a phone number on '
                  'this profile.',
    )
    notify_scheduled_email = models.BooleanField(
        default=True,
        help_text='Send me an email when an assigned ticket gets a due date '
                  '(or a new one).',
    )
    notify_scheduled_sms = models.BooleanField(
        default=False,
        help_text='Text me when an assigned ticket gets a due date.',
    )

    # Organization Preferences
    preferred_organization = models.ForeignKey(
        'core.Organization',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
        help_text='Default organization to load on login'
    )
    # When this user last switched to Global View. Compared with their most
    # recent RecentClient row so a new session opens where they left off
    # (last client or Global View). Set by core.client_switcher.
    last_global_view_at = models.DateTimeField(null=True, blank=True)

    # UI Preferences
    tooltips_enabled = models.BooleanField(
        default=True,
        help_text='Show helpful tooltips throughout the interface'
    )

    # v3.17.230 — editable Quick Actions on the dashboard.
    # JSON list of action keys (from QUICK_ACTIONS_REGISTRY) in user-preferred
    # order. Empty list = use the registry defaults. Unknown keys are silently
    # ignored at render time so a removed registry entry doesn't break the page.
    quick_actions_config = models.JSONField(
        default=list, blank=True,
        help_text='Ordered list of quick-action keys the user wants on their '
                  'dashboard. Empty = use defaults.',
    )

    # Navbar shortcut strip (core/shortcut_strip.py): up to three keys from
    # SHORTCUT_REGISTRY. NULL = never chosen (defaults apply); [] = no pins.
    # Re-checked against permissions + feature flags on every request.
    shortcut_pins = models.JSONField(
        null=True, blank=True, default=None,
        help_text='Up to three shortcut-strip keys. Unset = defaults; empty list = none.',
    )

    # Phase 114: the dispatch board's view, filters and display settings
    # (psa.dispatch_board.PREF_KEYS), validated whenever read or written.
    dispatch_preferences = models.JSONField(
        default=dict, blank=True,
        help_text='Dispatch board view, filters and display settings.',
    )

    # v3.17.677 — interface density and the dashboard (core/dashboard_widgets.py).
    UI_DENSITY_CHOICES = [('compact', 'Compact'), ('comfortable', 'Comfortable')]
    ui_density = models.CharField(
        max_length=12, default='compact', choices=UI_DENSITY_CHOICES,
        help_text='Compact fits more on screen; Comfortable adds spacing.',
    )
    # 113.9: presentation only. Which panels and advanced controls start
    # expanded on the ticket page and My Work. Never changes what the user may
    # do (the server's permission checks do not read it).
    WORKSPACE_LEVEL_CHOICES = [
        ('essentials', 'Essentials (L1)'),
        ('standard', 'Standard (L2)'),
        ('advanced', 'Advanced (L3)'),
    ]
    workspace_level = models.CharField(
        max_length=12, default='standard', choices=WORKSPACE_LEVEL_CHOICES,
        help_text='Workspace layout: how much of the ticket page and My Work starts expanded. '
                  'Layout only; it never changes what you are allowed to do.',
    )
    # The Classic dashboard was retired in v3.17.885 (accounts migration
    # 0073 moved every saved 'classic' to 'modern'). Nothing reads this any
    # more; the column stays until a later cleanup release drops it.
    DASHBOARD_VARIANT_CHOICES = [('modern', 'Dashboard')]
    dashboard_variant = models.CharField(
        max_length=12, default='modern', choices=DASHBOARD_VARIANT_CHOICES,
        help_text='Retired: every user has the same dashboard.',
    )
    # {"order": [widget keys], "hidden": [keys], "sizes": {key: 1|2|3}}.
    # Empty = this user's role default (or the built-in preset). Unknown keys
    # are dropped and every widget's own permission check runs on each render.
    dashboard_layout = models.JSONField(
        default=dict, blank=True,
        help_text='Per-user dashboard widget order, hidden widgets and sizes.',
    )
    # v3.17.681: the same shape for Global View (no customer selected), kept
    # apart so the per-customer layout and the all-clients one don't mix.
    dashboard_global_layout = models.JSONField(
        default=dict, blank=True,
        help_text='Per-user Global View dashboard widget order, hidden widgets and sizes.',
    )
    # Phase 152.1: layout schema v2, both views in one document:
    # {"version": 2, "views": {"org": {...}, "global": {...}}}, each view
    # {"widgets": [{"key", "x", "y", "w", "h", "visible", "settings"}],
    #  "kpis": [keys in order], "hidden_kpis": [...], "toolbar": [...],
    #  "responsive": {...}} on a 24-column grid (core.dashboard_layout).
    # A view missing here is read from the v1 field above (upgraded in
    # memory, never rewritten until the user saves); the v1 fields are kept
    # as they were.
    dashboard_layout_v2 = models.JSONField(
        default=dict, blank=True,
        help_text='Per-user dashboard grid layouts (schema v2): positions, sizes, visibility, '
                  'widget settings and figure order for the customer and Global View dashboards.',
    )
    # 116.27: Customer 360 section keys this user keeps in the customer
    # page's "More" menu instead of the tab strip (still reachable there).
    workspace_tucked_tabs = models.JSONField(
        default=list, blank=True,
        help_text='Customer 360 sections shown under More on the customer page instead of as tabs.',
    )

    # v3.17.233 — Customer-portal notification preferences.
    portal_notify_ticket_reply = models.BooleanField(
        default=True,
        help_text='Send me an email when a staff member replies to one of my tickets.',
    )
    portal_notify_status_change = models.BooleanField(
        default=True,
        help_text='Send me an email when one of my tickets changes status.',
    )
    portal_notify_csat_invite = models.BooleanField(
        default=True,
        help_text='Email me a CSAT survey link when one of my tickets is resolved.',
    )
    portal_notify_sms_status_change = models.BooleanField(
        default=False,
        help_text='v3.17.238: text my profile phone when one of my tickets '
                  'changes status. Requires SMS to be enabled globally and a '
                  'phone number on file. Off by default since SMS often costs.',
    )

    # Authentication Source (for SSO tracking)
    auth_source = models.CharField(
        max_length=20,
        choices=[
            ('azure_ad', 'Azure AD / Microsoft Entra ID'),
            ('ldap', 'LDAP/Active Directory'),
            ('local', 'Local'),
            ('oidc', 'Single sign-on (OIDC)'),
        ],
        default='local',
        help_text='Authentication source for this user'
    )
    # When the background LDAP group sync (accounts.ldap_group_sync) last
    # re-checked this LDAP user's mapped groups; it works oldest-first.
    ldap_groups_checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Microsoft Entra ID identity this account is linked to (v3.17.688).
    # A Microsoft sign-in is matched on (tenant id, object id) only — never on
    # an e-mail address. Both are GUIDs from a verified ID token.
    azure_ad_oid = models.CharField(
        max_length=255,
        blank=True,
        default='',
        db_index=True,
        help_text='Microsoft Entra object ID (oid) this account is linked to'
    )
    azure_ad_tid = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text='Microsoft Entra tenant ID (tid) this account is linked to. '
                  'Empty on links made before v3.17.688; captured on the next sign-in.'
    )
    azure_ad_linked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When the Microsoft identity was explicitly linked (by the user after '
                  're-authenticating, or by an administrator). Empty for links made '
                  'automatically before v3.17.688.'
    )

    class Meta:
        db_table = 'user_profiles'

    def __str__(self):
        return f"{self.user.username}'s profile"

    # Written only by accounts.session_epoch (queryset update). A full save()
    # of a profile loaded earlier (save_user_profile on every User save, the
    # profile and 2FA views) must not write an older value back and undo a
    # sign-out, so it is left out unless named in update_fields.
    _EPOCH_FIELD = 'sessions_valid_after'

    def __init__(self, *args, **kwargs):
        # Whether the caller chose a timezone. Rows loaded from the database
        # come in as positional args, so this is only True for an explicit
        # UserProfile(timezone=...) / create(..., timezone=...).
        self._timezone_given = 'timezone' in kwargs
        super().__init__(*args, **kwargs)

    @staticmethod
    def install_default_timezone():
        """Settings → General → Default Timezone, or None when unset/invalid."""
        try:
            from core.models import SystemSetting
            name = (SystemSetting.get_settings_for_request().default_timezone or '').strip()
        except Exception:
            return None
        if not name:
            return None
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(name)
        except Exception:
            return None
        return name

    def save(self, *args, **kwargs):
        if self._state.adding and not self._timezone_given:
            # Every new profile (the User post_save signal, get_or_create in
            # views, imports, SSO) starts in the install's default timezone.
            # Existing profiles are never touched.
            tz = self.install_default_timezone()
            if tz:
                self.timezone = tz
            self._timezone_given = True
        if (not self._state.adding and self.pk and kwargs.get('update_fields') is None
                and not kwargs.get('force_insert') and not (args and args[0])):
            from django.db import DatabaseError
            fields = [f.name for f in self._meta.concrete_fields
                      if not f.primary_key and f.name != self._EPOCH_FIELD]
            try:
                return super().save(*args, **dict(kwargs, update_fields=fields))
            except DatabaseError:
                # Row gone (update matched nothing): fall back to a plain save.
                pass
        return super().save(*args, **kwargs)

    def is_staff_user(self):
        """Check if this is a staff user (MSP tech)."""
        return self.user_type == UserType.STAFF

    def is_org_user(self):
        """Check if this is an organization user (client)."""
        return self.user_type == UserType.ORG_USER

    def get_global_permissions(self):
        """Get global permissions for staff users."""
        if not self.is_staff_user():
            return None
        return self.global_role_template
    
    @property
    def full_name(self):
        """Get user's full name."""
        if self.user.first_name or self.user.last_name:
            return f"{self.user.first_name} {self.user.last_name}".strip()
        return self.user.username
    
    @property
    def is_locked(self):
        """Check if account is currently locked."""
        if not self.account_locked_until:
            return False
        from django.utils import timezone
        return timezone.now() < self.account_locked_until

    def is_working_now(self):
        """True if the user has an active WorkingHours window covering 'now'
        in their profile timezone. Returns True if no WorkingHours rows exist
        (no constraint = always working — backwards-compatible default).

        Used by capacity reporting (Phase 3) and GPS off-shift suppression
        (Phase 8.5)."""
        from django.utils import timezone
        import zoneinfo
        try:
            tz = zoneinfo.ZoneInfo(self.timezone or 'UTC')
        except Exception:
            tz = zoneinfo.ZoneInfo('UTC')
        now = timezone.now().astimezone(tz)
        weekday = now.weekday()
        # 153.11: a caller that prefetched the user's working hours
        # (prefetch_related('resourcing_working_hours')) is answered from
        # those rows, with the same rule, instead of two or three queries.
        prefetched = getattr(self.user, '_prefetched_objects_cache', {}).get('resourcing_working_hours')
        if prefetched is not None:
            all_rows = list(prefetched)
            rows = [r for r in all_rows if r.weekday == weekday and r.is_active]
            if not rows:
                return not all_rows
        else:
            rows = self.user.resourcing_working_hours.filter(weekday=weekday, is_active=True)
            if not rows.exists():
                # If the user has any WorkingHours at all (other days), assume they don't work today
                if self.user.resourcing_working_hours.exists():
                    return False
                return True  # No WorkingHours configured: backwards-compatible "always"
        t = now.time()
        return any(r.start_time <= t <= r.end_time for r in rows)


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    """Automatically create profile when user is created."""
    if created:
        UserProfile.objects.create(user=instance)


@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    """Save profile when user is saved.

    Not for a partial save (update_fields, e.g. update_last_login at sign-in):
    the profile cached on that User object may be older than the row, and a
    full save would write those old values back over newer ones.
    """
    if kwargs.get('update_fields'):
        return
    if hasattr(instance, 'profile'):
        instance.profile.save()


@receiver(post_save, sender=User)
def create_default_membership(sender, instance, created, **kwargs):
    """
    Auto-attach a newly-created user to the default org.

    Disabled by default — the previous behaviour silently bound every
    non-superuser to the first active org, polluting org "Members" lists with
    users that were never explicitly invited. The org-admin Add Member flow
    creates the Membership row itself, so the signal is no longer needed
    there. To re-enable for a specific code path, set the thread-local flag:
        from accounts.models import _enable_auto_membership
        with _enable_auto_membership():
            User.objects.create(...)
    """
    if not created or instance.is_superuser:
        return
    if not getattr(_auto_membership_state, 'enabled', False):
        return

    from core.models import Organization
    default_org = Organization.objects.filter(is_active=True).first()
    if not default_org:
        return
    if Membership.objects.filter(user=instance, organization=default_org).exists():
        return
    Membership.objects.create(
        user=instance,
        organization=default_org,
        role=Role.READONLY,
        is_active=True,
    )


class RoleTemplate(BaseModel):
    """
    Role template with granular permissions.
    Can be system-defined or custom per organization.
    """
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='role_templates',
        null=True,
        blank=True,
        help_text='If null, this is a system-wide template'
    )
    is_system_template = models.BooleanField(
        default=False,
        help_text='System templates cannot be deleted or modified by users'
    )

    # Vault Permissions
    vault_view = models.BooleanField(default=True, help_text='View passwords and secrets')
    vault_create = models.BooleanField(default=False, help_text='Create passwords and secrets')
    vault_edit = models.BooleanField(default=False, help_text='Edit passwords and secrets')
    vault_delete = models.BooleanField(default=False, help_text='Delete passwords and secrets')
    # Nothing checks this flag. Clientst0r has no bulk password export, so
    # it is stored, shown in the role editor as unimplemented, and grants
    # nothing. Kept rather than dropped so a role's stored intent survives
    # until the feature exists. help_text is left alone deliberately: changing
    # it would generate a migration for a cosmetic string.
    vault_export = models.BooleanField(default=False, help_text='Export passwords')
    # Off by default (v3.17.650): a new custom role reveals nothing until an
    # admin grants it. Built-in templates set it explicitly.
    vault_view_password = models.BooleanField(default=False, help_text='View actual password values')
    vault_manage_access_rules = models.BooleanField(
        default=False,
        help_text='Create / edit / delete vault GeoIP / IP / time access rules.',
    )
    # Phase 28 (v3.17.328) — browser-extension permissions
    vault_extension_use = models.BooleanField(
        default=False,
        help_text='Use the browser extension (autofill / TOTP / reveal '
                  'via Authorization: Bearer token).',
    )
    vault_extension_offline_cache = models.BooleanField(
        default=False,
        help_text='Allow the browser extension to bulk-sync the visible '
                  'vault as encrypted blobs for offline access.',
    )
    # Vault security (roadmap 151.2, accounts 0081): incidents, lockdowns and
    # the Vault Security dashboard. Off on every role; superusers hold them.
    vault_security_view = models.BooleanField(
        default=False,
        help_text='See vault security incidents, lockdowns and the Vault Security dashboard.')
    vault_security_admin = models.BooleanField(
        default=False,
        help_text='Act on vault security: incidents, suspensions, lockdowns and vault security settings.')

    # Assets Permissions
    assets_view = models.BooleanField(default=True, help_text='View assets')
    assets_create = models.BooleanField(default=False, help_text='Create assets')
    assets_edit = models.BooleanField(default=False, help_text='Edit assets')
    assets_delete = models.BooleanField(default=False, help_text='Delete assets')

    # Phase 32 (v3.17.556) — generating a discovery script hands somebody a
    # credential that can write assets into a client's records, so it is its
    # own permission rather than folded into assets_create.
    network_discovery_generate = models.BooleanField(
        default=False,
        help_text='Generate remote network discovery scripts and tokens')

    # Documents Permissions
    docs_view = models.BooleanField(default=True, help_text='View documents')
    docs_create = models.BooleanField(default=False, help_text='Create documents')
    docs_edit = models.BooleanField(default=False, help_text='Edit documents')
    docs_delete = models.BooleanField(default=False, help_text='Delete documents')
    docs_publish = models.BooleanField(default=False, help_text='Publish/unpublish documents')

    # Files Permissions
    files_view = models.BooleanField(default=True, help_text='View files')
    files_upload = models.BooleanField(default=False, help_text='Upload files')
    files_delete = models.BooleanField(default=False, help_text='Delete files')

    # Monitoring Permissions
    monitoring_view = models.BooleanField(default=True, help_text='View monitors')
    monitoring_create = models.BooleanField(default=False, help_text='Create monitors')
    monitoring_edit = models.BooleanField(default=False, help_text='Edit monitors')
    monitoring_delete = models.BooleanField(default=False, help_text='Delete monitors')
    monitoring_trigger = models.BooleanField(default=False, help_text='Manually trigger checks')

    # Integrations Permissions
    integrations_view = models.BooleanField(default=False, help_text='View integrations')
    integrations_configure = models.BooleanField(default=False, help_text='Configure integrations')
    integrations_sync = models.BooleanField(default=False, help_text='Trigger sync operations')
    view_app_connections = models.BooleanField(
        default=False, help_text='Agit8or Connect: see connected applications, their permissions, customer '
                                 'grants, key fingerprints and activity (never secrets).')
    manage_app_connections = models.BooleanField(
        default=False, help_text='Agit8or Connect: pair, approve, test, rotate, disconnect and revoke connected '
                                 'applications and use the emergency kill switch. High-risk grants also need '
                                 'a second administrator.')

    # Audit Permissions
    audit_view = models.BooleanField(default=False, help_text='View audit logs')
    audit_export = models.BooleanField(default=False, help_text='Export audit logs')

    # Organization Permissions
    org_view_members = models.BooleanField(default=True, help_text='View organization members')
    org_invite_members = models.BooleanField(default=False, help_text='Invite new members')
    org_manage_members = models.BooleanField(default=False, help_text='Edit/remove members')
    org_manage_settings = models.BooleanField(default=False, help_text='Change organization settings')

    # API Permissions
    api_access = models.BooleanField(default=False, help_text='Access API endpoints')
    api_keys_manage = models.BooleanField(default=False, help_text='Create/manage API keys')

    # PSA AI Permissions (Workstream 10)
    # Risk-tiered for replies and actions, plus admin/billing carve-outs.
    # Permission resolver: psa_ai/permissions.py
    psa_ai_view = models.BooleanField(default=True,
        help_text='View AI suggestions and the AI inbox')
    psa_ai_send_low_risk = models.BooleanField(default=False,
        help_text='Send low-risk AI replies as public ticket comments')
    psa_ai_send_high_risk = models.BooleanField(default=False,
        help_text='Send medium- or high-risk AI replies (requires admin in most orgs)')
    psa_ai_approve_reply = models.BooleanField(default=False,
        help_text='Approve another user\'s pending AI reply')
    psa_ai_apply_low_risk = models.BooleanField(default=False,
        help_text='Apply low-risk AI actions (e.g. set priority, add internal note)')
    psa_ai_apply_high_risk = models.BooleanField(default=False,
        help_text='Apply medium- or high-risk AI actions (state changes, assignment)')
    psa_ai_approve_action = models.BooleanField(default=False,
        help_text='Approve another user\'s pending AI action')
    psa_ai_run_script = models.BooleanField(default=False,
        help_text='Run an AI-suggested RMM script against an asset')
    psa_ai_create_workflow = models.BooleanField(default=False,
        help_text='Create or assign a workflow from an AI suggestion')
    psa_ai_billing = models.BooleanField(default=False,
        help_text='Modify financial fields (invoiced amount, contract usage) via AI')
    psa_ai_admin = models.BooleanField(default=False,
        help_text='Configure AI (model, threshold, allow/blocklist, voice)')
    psa_ai_request_triage = models.BooleanField(default=True,
        help_text='Request read-only AI triage guidance for a ticket (advisory output only)')

    # Knowledge Base (KB) Permissions — see psa.kb_browse + docs.global_kb_*
    kb_view_articles = models.BooleanField(default=True,
        help_text='View KB articles (browse the knowledge base)')
    kb_edit_articles = models.BooleanField(default=False,
        help_text='Create / edit / delete KB articles')
    kb_move_articles = models.BooleanField(default=False,
        help_text='Move KB articles between categories (bulk move)')
    kb_manage_categories = models.BooleanField(default=False,
        help_text='Create / edit / delete KB categories (global or org)')
    kb_publish_articles = models.BooleanField(default=False,
        help_text='Publish/unpublish KB articles (toggle is_published)')

    # --- Reports + financials (Phase 3 reports + dashboards) — v3.17.145 ---
    reports_view_dashboards = models.BooleanField(default=True)
    reports_view_financial = models.BooleanField(
        default=False,
        help_text='Profitability, effective hourly rate, revenue leakage, '
                  'margin analytics — surfaces revenue + cost numbers.',
    )
    view_profitability = models.BooleanField(
        default=False,
        help_text='MSP staff only: labour cost, margin and profitability '
                  '(profitability reports, margin analytics, effective rate, '
                  'contract / project margin). Never shown to customer users.',
    )
    act_on_pricing_recommendations = models.BooleanField(
        default=False,
        help_text='MSP staff only: accept or dismiss Pricing Advisor '
                  'recommendations. Accepting creates a draft quote or '
                  'contract amendment; nothing active is changed.',
    )
    reports_view_sla = models.BooleanField(default=False,
        help_text='SLA trend report. Defaults off because techs don\'t need it.')
    reports_view_capacity = models.BooleanField(default=False,
        help_text='Capacity / utilization report — exposes target hours + '
                  'realization % per tech across the team.')
    reports_manage_dashboards = models.BooleanField(default=False,
        help_text='Create / edit / delete dashboards + widgets.')
    reports_manage_scheduled = models.BooleanField(default=False,
        help_text='Configure scheduled reports.')

    # --- Resource management — v3.17.145 ---
    resourcing_view_team = models.BooleanField(default=False,
        help_text='See the staff tech roster + cost rates list.')
    resourcing_manage_cost_rates = models.BooleanField(default=False,
        help_text='Edit per-tech loaded $/hr rates. Drives all profitability math.')
    resourcing_approve_leave = models.BooleanField(default=False,
        help_text='Approve / deny LeaveRequest.')
    resourcing_manage_holidays = models.BooleanField(default=False)

    # --- Billing / financial — v3.17.145 ---
    billing_view_invoices = models.BooleanField(default=False)
    billing_send_invoices = models.BooleanField(default=False)
    billing_record_payments = models.BooleanField(default=False)
    billing_view_aging = models.BooleanField(default=False,
        help_text='See the cross-client aging report.')

    # --- Procurement (Phase 4) — v3.17.148 ---
    procurement_view = models.BooleanField(default=True,
        help_text='View Purchase Requisitions and Purchase Orders.')
    procurement_create_pr = models.BooleanField(default=True,
        help_text='Create / edit Purchase Requisitions (techs file these).')
    procurement_approve_pr = models.BooleanField(default=False,
        help_text='Approve / reject submitted Purchase Requisitions.')
    procurement_create_po = models.BooleanField(default=False,
        help_text='Create / edit Purchase Orders and convert PR to PO.')
    procurement_send_po = models.BooleanField(default=False,
        help_text='Email PO PDF to vendor and mark as sent.')

    # --- CRM (Phase 5) — v3.17.152 ---
    crm_view = models.BooleanField(default=False,
        help_text='View leads, opportunities, campaigns, and the pipeline.')
    crm_create_lead = models.BooleanField(default=False,
        help_text='Create / edit leads (file inbound prospects).')
    crm_manage_pipeline = models.BooleanField(default=False,
        help_text='Move opportunities through stages, convert leads, '
                  'create / edit opportunities.')
    crm_manage_campaigns = models.BooleanField(default=False,
        help_text='Create / edit marketing campaigns and view ROI.')
    crm_view_forecast = models.BooleanField(default=False,
        help_text='See $-weighted pipeline forecast (revenue projections).')

    # --- Change management (Phase 6.1) — v3.17.158 ---
    change_view = models.BooleanField(default=True)
    change_create = models.BooleanField(default=True,
        help_text='Submit a change request for CAB review.')
    change_approve_cab = models.BooleanField(default=False,
        help_text='Sit on the CAB and vote on changes.')
    change_implement = models.BooleanField(default=False,
        help_text='Move an approved change into Implementing.')

    # --- Problem management (Phase 6.2) — v3.17.160 ---
    problem_view = models.BooleanField(default=True)
    problem_create = models.BooleanField(default=True)
    problem_assign = models.BooleanField(default=False,
        help_text='Assign problems to investigators / reassign owners.')
    problem_resolve = models.BooleanField(default=False,
        help_text='Move a problem to resolved/closed status.')

    # --- Phase 6.3 release + catalog governance — v3.17.165 ---
    release_view = models.BooleanField(default=True)
    release_manage = models.BooleanField(default=False,
        help_text='Create / edit release windows + bundle changes.')
    release_freeze = models.BooleanField(default=False,
        help_text='Flip a release to frozen/completed/rolled_back.')
    catalog_propose_change = models.BooleanField(default=True,
        help_text='Propose edits to a service catalog item that requires approval.')
    catalog_approve_change = models.BooleanField(default=False,
        help_text='Approve / reject ServiceCatalogChange proposals.')

    # --- Phase 7 outsourcing — v3.17.166 ---
    outsourcing_share_tickets = models.BooleanField(default=False,
        help_text='Share a ticket with an outsourcing partner via HMAC-signed webhook.')

    # --- Phase 9 security alert ingestion — v3.17.168 ---
    security_alerts_view = models.BooleanField(default=True,
        help_text='View the security alert triage list and alert detail.')
    security_alerts_manage_connections = models.BooleanField(default=False,
        help_text='Create / edit / delete EDR / AV / firewall connections.')
    security_alerts_acknowledge = models.BooleanField(default=False,
        help_text='Acknowledge / dismiss / resolve alerts and convert to PSA tickets.')
    security_alerts_create_rules = models.BooleanField(default=False,
        help_text='Create / edit / delete auto-ticket rules + suppression windows.')

    # --- Shared event layer (Phase 82, v3.17.720) ---
    events_view = models.BooleanField(default=False,
        help_text='View the shared event list (every alert source) and ingestion health.')
    events_link = models.BooleanField(default=False,
        help_text='Link or unlink tickets and incidents on events.')
    events_manage_ingestion = models.BooleanField(default=False,
        help_text='Change event ingestion, retention and the storage quota; retry failed items.')

    # --- Backup monitoring ---
    view_backup_status = models.BooleanField(default=False,
        help_text='View backup monitoring: jobs, runs, repositories, alerts and restore tests.')
    manage_backup_integrations = models.BooleanField(default=False,
        help_text='Create / edit / delete backup connections and alert policies; record restore tests; '
                  'acknowledge backup alerts.')

    # --- PSA Tickets (v3.17.477) ---
    # Until v3.17.477 ticket actions in the PSA / mobile surfaces were
    # gated only by membership + assignment. Now that the mobile app can
    # reassign tickets to another user and file tickets without a client,
    # we surface explicit perm flags here so role templates can grant
    # them (or hold them back from rank-and-file).
    tickets_view = models.BooleanField(default=True,
        help_text='View tickets in the PSA / mobile surfaces.')
    tickets_create = models.BooleanField(default=True,
        help_text='File new tickets.')
    tickets_edit = models.BooleanField(default=True,
        help_text='Edit ticket subject / description / status / priority.')
    tickets_assign = models.BooleanField(default=False,
        help_text='Assign a ticket to another user (re-assignment).')
    tickets_view_all = models.BooleanField(default=False,
        help_text='View tickets across all organizations (not just '
                  'tickets in orgs the user is a member of).')
    tickets_close = models.BooleanField(default=True,
        help_text='Move a ticket to a terminal status (resolved / closed).')
    tickets_delete = models.BooleanField(default=False,
        help_text='Hard-delete a ticket.')

    # Ticket routing (optional, off by default). MSP technicians only; a
    # customer membership never grants these whatever its role says.
    routing_manage_rules = models.BooleanField(default=False,
        help_text='Ticket routing: change settings, customer overrides, rules and on-call shifts.')
    routing_test = models.BooleanField(default=False,
        help_text='Ticket routing: use Test routing (read-only dry run).')
    routing_override = models.BooleanField(default=False,
        help_text='Ticket routing: accept or reject routing suggestions.')

    # --- Roles & access program (accounts.permission_registry) ---------------
    # Every flag below defaults to False: a new custom role holds none of
    # them until an administrator ticks it. accounts 0046 gives existing
    # roles the ones that keep the access they already had.
    org_manage_privileged = models.BooleanField(default=False,
        help_text='Assign or remove privileged roles (user, role, security or platform administration).')
    roles_manage = models.BooleanField(default=False,
        help_text='Create, clone, edit and archive custom roles.')
    org_owner = models.BooleanField(default=False,
        help_text='Organization owner. Given only through the ownership transfer workflow.')
    tickets_view_internal = models.BooleanField(default=False,
        help_text='See internal ticket notes and internal-only attachments (MSP staff only).')
    quotes_view = models.BooleanField(default=False, help_text='View quotes and the priced service catalog.')
    quotes_edit = models.BooleanField(default=False, help_text='Create and edit draft quotes.')
    quotes_send = models.BooleanField(default=False, help_text='Send quotes to customers.')
    quotes_approve_discount = models.BooleanField(default=False,
        help_text='Approve discounts and pricing exceptions on quotes.')
    docs_view_internal = models.BooleanField(default=False,
        help_text='Customer users: see internal documentation.')
    office_edit_in_m365 = models.BooleanField(default=False,
        help_text='Customer users: edit Office files in Microsoft 365 (a working copy). '
                  'MSP staff follow their edit permission on the file.')
    manage_sso_settings = models.BooleanField(default=False,
        help_text='MSP staff (global role): configure single sign-on (OIDC) providers, mappings and '
                  'linked accounts.')
    manage_health_score_settings = models.BooleanField(default=False,
        help_text='Customer health score: change the dimension and signal weights and thresholds.')
    compliance_evidence = models.BooleanField(default=False,
        help_text='Compliance: generate and download evidence packs and manage the customer\'s compliance '
                  'frameworks, attestations and reports (customer users: owners and administrators only).')
    # Threat & Exposure Assessment (Phase 118, accounts 0080): see
    # accounts.permission_registry for the description of each.
    threat_view_scores = models.BooleanField(default=False)
    threat_view_details = models.BooleanField(default=False)
    threat_view_sensitive = models.BooleanField(default=False)
    threat_create_assessments = models.BooleanField(default=False)
    threat_edit_assessments = models.BooleanField(default=False)
    threat_verify_controls = models.BooleanField(default=False)
    threat_manage_evidence = models.BooleanField(default=False)
    threat_manage_findings = models.BooleanField(default=False)
    threat_resolve_findings = models.BooleanField(default=False)
    threat_approve_exceptions = models.BooleanField(default=False)
    threat_accept_risk = models.BooleanField(default=False)
    threat_manage_scoring = models.BooleanField(default=False)
    threat_manage_templates = models.BooleanField(default=False)
    threat_manage_integrations = models.BooleanField(default=False)
    threat_view_recommendations = models.BooleanField(default=False)
    threat_view_costs = models.BooleanField(default=False)
    threat_generate_reports = models.BooleanField(default=False)
    threat_publish_reports = models.BooleanField(default=False)
    threat_view_history = models.BooleanField(default=False)
    threat_manage_notifications = models.BooleanField(default=False)
    threat_export = models.BooleanField(default=False)
    threat_view_global_dashboard = models.BooleanField(default=False)
    threat_ai_generate = models.BooleanField(default=False)
    threat_confirm_ai = models.BooleanField(default=False)
    threat_approve_ai_adjustments = models.BooleanField(default=False)
    # Threat intelligence (Phase 119, 119.2, accounts 0081).
    threat_view_intel = models.BooleanField(default=False)
    threat_manage_intel_sources = models.BooleanField(default=False)
    threat_manage_catalog = models.BooleanField(default=False)
    threat_manage_watchlists = models.BooleanField(default=False)
    threat_confirm_applicability = models.BooleanField(default=False)
    threat_mark_not_affected = models.BooleanField(default=False)
    threat_manage_campaigns = models.BooleanField(default=False)
    threat_run_sync = models.BooleanField(default=False)
    manage_customer_onboarding = models.BooleanField(default=False,
        help_text='Run the customer onboarding and lifecycle change wizards (MSP staff only). Commercial '
                  'changes are drafts that still go through approval.')
    vault_approve_reveal = models.BooleanField(default=False,
        help_text="Approve another technician's password reveal request.")
    integrations_view_synced_psa = models.BooleanField(default=False,
        help_text='View synced PSA companies, contacts and tickets.')
    netconfig_view_configs = models.BooleanField(default=False,
        help_text='Read stored device configurations.')
    crm_approve_commissions = models.BooleanField(default=False, help_text='Decide and pay out commissions.')
    billing_approve_invoices = models.BooleanField(default=False, help_text='Approve invoices.')
    billing_issue_credit = models.BooleanField(default=False, help_text='Issue credit memos.')
    # Payment processing (payments app): refunds through the gateway, and the
    # gateway connections themselves (keys, webhook secrets, autopay policy).
    process_refunds = models.BooleanField(default=False,
        help_text='Refund card / bank payments through the payment provider.')
    manage_payment_providers = models.BooleanField(default=False,
        help_text='Configure payment provider connections, webhook secrets and autopay.')
    billing_manage_charges = models.BooleanField(default=False,
        help_text='Add charges, invoice tickets / projects, push invoices to accounting.')
    manage_tax_settings = models.BooleanField(default=False,
        help_text='Configure sales tax and apply audited manual tax overrides.')
    reports_export = models.BooleanField(default=False, help_text='Export reports and report files.')
    manage_licensing = models.BooleanField(default=False,
        help_text='Create / edit / delete software license subscriptions and assignments, and run license syncs.')
    vehicles_view = models.BooleanField(default=False, help_text='View fleet vehicles.')
    vehicles_manage = models.BooleanField(default=False, help_text='Create / edit / delete fleet records.')
    scheduling_manage_wallboard = models.BooleanField(default=False,
        help_text='Configure the scheduling wallboard.')
    psa_manage_workflow_rules = models.BooleanField(default=False,
        help_text='Manage workflow rules and templates.')
    timesheets_approve = models.BooleanField(default=False, help_text='Approve timesheets.')
    resourcing_view_payroll = models.BooleanField(default=False,
        help_text='Timeclock dashboard and payroll export.')
    # Pricing (price books, service plans, labor rate cards).
    pricing_manage_price_books = models.BooleanField(default=False,
        help_text='Create / edit price books, items, tiers, customer overrides and scheduled changes.')
    pricing_manage_service_plans = models.BooleanField(default=False,
        help_text='Create / edit service plans and customer plan subscriptions.')
    pricing_view_internal_cost_rates = models.BooleanField(default=False,
        help_text='See internal costs, margins and technician cost rates in pricing.')
    pricing_manage_labor_rate_cards = models.BooleanField(default=False,
        help_text='Create / edit labor roles, rate cards and billing rules.')
    pricing_approve_discounts = models.BooleanField(default=False,
        help_text='Approve customer prices below an item minimum price.')
    contracts_view = models.BooleanField(default=False, help_text='View contracts.')
    contracts_view_pricing = models.BooleanField(default=False, help_text='View contract pricing.')
    contracts_edit_draft = models.BooleanField(default=False, help_text='Create / edit contract drafts.')
    contracts_manage_templates = models.BooleanField(default=False,
        help_text='Manage contract templates and clauses.')
    contracts_submit_approval = models.BooleanField(default=False,
        help_text='Submit a contract for internal approval.')
    contracts_approve = models.BooleanField(default=False, help_text='Approve a contract version.')
    contracts_send = models.BooleanField(default=False, help_text='Send / resend signing invitations.')
    contracts_manage_links = models.BooleanField(default=False, help_text='Generate / revoke signing links.')
    contracts_countersign = models.BooleanField(default=False, help_text='Countersign contracts.')
    contracts_void = models.BooleanField(default=False, help_text='Void / supersede contracts.')
    contracts_download_signed = models.BooleanField(default=False, help_text='Download signed agreements.')
    contracts_view_audit = models.BooleanField(default=False, help_text='View signing audit evidence.')
    contracts_settings = models.BooleanField(default=False,
        help_text='Configure signing and contract notification settings.')
    portal_tickets_view_org = models.BooleanField(default=False,
        help_text="Portal: see every shared ticket of the customer, not only the user's own.")
    portal_tickets_create = models.BooleanField(default=False,
        help_text='Portal: file tickets and service requests.')
    portal_tickets_reply = models.BooleanField(default=False,
        help_text='Portal: reply, secure reply, escalate and vote on visible tickets.')
    portal_approve_requests = models.BooleanField(default=False,
        help_text='Portal: request approver (decide client approvals).')
    portal_agreements_view_org = models.BooleanField(default=False,
        help_text="Portal: see coworkers' agreement signatures and evidence.")
    portal_billing_contact = models.BooleanField(default=False,
        help_text='Portal: billing contact (invoices and billing notices).')
    portal_contract_review = models.BooleanField(default=False,
        help_text='Portal: contract reviewer.')
    portal_contract_sign = models.BooleanField(default=False,
        help_text='Portal: authorized contract signer.')

    # --- role lifecycle --------------------------------------------------------
    AUDIENCE_CHOICES = [('internal', 'Internal (MSP staff)'), ('customer', 'Customer portal'),
                        ('any', 'Any')]
    audience = models.CharField(max_length=10, choices=AUDIENCE_CHOICES, default='any',
        help_text='Who the role is meant for. Customer roles may hold customer-assignable permissions only.')
    seed_key = models.SlugField(max_length=40, blank=True, default='',
        help_text='Set on built-in templates: the stable key the seeder recognizes them by.')
    seed_version = models.PositiveIntegerField(default=0,
        help_text='Version of the built-in definition last applied.')
    seed_checksum = models.CharField(max_length=64, blank=True, default='',
        help_text='Checksum of the permissions as last seeded. Differs once the role is customized.')
    is_archived = models.BooleanField(default=False,
        help_text='Archived roles cannot be newly assigned; existing assignments keep working.')
    archived_at = models.DateTimeField(null=True, blank=True)
    cloned_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='clones')

    # RMM role tier (Phase 8). Read by rmm_permissions from a technician's
    # global role template only; '' (every pre-existing template) means
    # technician access and the flags above decide, exactly as before.
    # Not editable in the role editor: the built-in RMM templates carry it.
    rmm_tier = models.CharField(
        max_length=20, blank=True, default='',
        choices=[('', 'None'), ('l1', 'RMM L1'), ('l2', 'RMM L2'), ('l3', 'RMM L3'),
                 ('platform_admin', 'Platform Administrator')],
        help_text='RMM role tier, from the global role template only.')

    class Meta:
        db_table = 'role_templates'
        ordering = ['name']
        unique_together = [['name', 'organization']]

    def __str__(self):
        if self.organization:
            return f"{self.name} ({self.organization.name})"
        return f"{self.name} (System)"

    # Fields that are not permissions (excluded from checksums and copies).
    NON_PERMISSION_BOOLEANS = frozenset({'is_system_template', 'is_archived'})

    @classmethod
    def permission_field_names(cls):
        return [f.name for f in cls._meta.get_fields()
                if isinstance(f, models.BooleanField) and f.name not in cls.NON_PERMISSION_BOOLEANS]

    def permission_values(self):
        return {name: bool(getattr(self, name)) for name in self.permission_field_names()}

    def compute_checksum(self):
        from .role_seeds import checksum
        return checksum(self.permission_values(), self.rmm_tier)

    @property
    def is_builtin(self):
        return bool(self.seed_key) or self.is_system_template

    @property
    def is_customized(self):
        """A built-in whose permissions no longer match what was seeded."""
        if not self.seed_key or not self.seed_checksum:
            return False
        return self.compute_checksum() != self.seed_checksum

    @property
    def is_privileged(self):
        from .permission_registry import is_privileged_role
        return is_privileged_role(self)

    @classmethod
    def get_or_create_system_templates(cls):
        """Create default system role templates."""
        # Build "all booleans default False" base, then override per role.
        # When new RoleTemplate booleans are added later, they default to
        # False for these sample roles automatically — no maintenance.
        ALL_FALSE = {name: False for name in cls.permission_field_names()}

        def _build(name, description, **overrides):
            data = dict(ALL_FALSE)
            data['is_system_template'] = True
            data['name'] = name
            data['description'] = description
            data.update(overrides)
            return data

        templates = [
            {
                'name': 'Owner',
                'description': 'Full access to everything including user management and billing',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': True,
                'vault_edit': True,
                'vault_delete': True,
                'vault_export': True,
                'vault_view_password': True,
                'vault_manage_access_rules': True,
                'assets_view': True,
                'assets_create': True,
                'assets_edit': True,
                'assets_delete': True,
                'docs_view': True,
                'docs_create': True,
                'docs_edit': True,
                'docs_delete': True,
                'docs_publish': True,
                'files_view': True,
                'files_upload': True,
                'files_delete': True,
                'monitoring_view': True,
                'monitoring_create': True,
                'monitoring_edit': True,
                'monitoring_delete': True,
                'monitoring_trigger': True,
                'integrations_view': True,
                'integrations_configure': True,
                'integrations_sync': True,
                'audit_view': True,
                'audit_export': True,
                'org_view_members': True,
                'org_invite_members': True,
                'org_manage_members': True,
                'org_manage_settings': True,
                'manage_customer_onboarding': True,
                'api_access': True,
                'api_keys_manage': True,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': True,
                'psa_ai_send_high_risk': True,
                'psa_ai_approve_reply': True,
                'psa_ai_apply_low_risk': True,
                'psa_ai_apply_high_risk': True,
                'psa_ai_approve_action': True,
                'psa_ai_run_script': True,
                'psa_ai_create_workflow': True,
                'psa_ai_billing': True,
                'psa_ai_admin': True,
                # KB
                'kb_view_articles': True,
                'kb_edit_articles': True,
                'kb_move_articles': True,
                'kb_manage_categories': True,
                'kb_publish_articles': True,
                # Reports + financials (v3.17.145) — Owner: all True
                'reports_view_dashboards': True,
                'reports_view_financial': True,
                'view_profitability': True,
                'act_on_pricing_recommendations': True,
                'reports_view_sla': True,
                'reports_view_capacity': True,
                'reports_manage_dashboards': True,
                'reports_manage_scheduled': True,
                'resourcing_view_team': True,
                'resourcing_manage_cost_rates': True,
                'resourcing_approve_leave': True,
                'resourcing_manage_holidays': True,
                'billing_view_invoices': True,
                'billing_send_invoices': True,
                'billing_record_payments': True,
                'billing_view_aging': True,
                # Procurement (Phase 4) — Owner: all True
                'procurement_view': True,
                'procurement_create_pr': True,
                'procurement_approve_pr': True,
                'procurement_create_po': True,
                'procurement_send_po': True,
                # CRM (Phase 5) — Owner: all True
                'crm_view': True,
                'crm_create_lead': True,
                'crm_manage_pipeline': True,
                'crm_manage_campaigns': True,
                'crm_view_forecast': True,
                # Change management (Phase 6.1) — Owner: all True
                'change_view': True,
                'change_create': True,
                'change_approve_cab': True,
                'change_implement': True,
                # Problem management (Phase 6.2) — Owner: all True
                'problem_view': True,
                'problem_create': True,
                'problem_assign': True,
                'problem_resolve': True,
                # Release + catalog governance (Phase 6.3) — Owner: all True
                'release_view': True,
                'release_manage': True,
                'release_freeze': True,
                'catalog_propose_change': True,
                'catalog_approve_change': True,
                # Phase 7 outsourcing — Owner: True
                'outsourcing_share_tickets': True,
                # Phase 9 security alerts — Owner: all True
                'security_alerts_view': True,
                'security_alerts_manage_connections': True,
                'security_alerts_acknowledge': True,
                'security_alerts_create_rules': True,
                'events_view': True,
                'events_link': True,
                'events_manage_ingestion': True,
                # PSA Tickets (v3.17.477) — Owner: all True
                'tickets_view': True,
                'tickets_create': True,
                'tickets_edit': True,
                'tickets_assign': True,
                'tickets_view_all': True,
                'tickets_close': True,
                'tickets_delete': True,
                # Ticket routing — all True
                'routing_manage_rules': True,
                'routing_test': True,
                'routing_override': True,
            },
            {
                'name': 'Administrator',
                'description': 'Manage all content and settings, but cannot manage users or billing',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': True,
                'vault_edit': True,
                'vault_delete': True,
                'vault_export': True,
                'vault_view_password': True,
                'vault_manage_access_rules': True,
                'assets_view': True,
                'assets_create': True,
                'assets_edit': True,
                'assets_delete': True,
                'docs_view': True,
                'docs_create': True,
                'docs_edit': True,
                'docs_delete': True,
                'docs_publish': True,
                'files_view': True,
                'files_upload': True,
                'files_delete': True,
                'monitoring_view': True,
                'monitoring_create': True,
                'monitoring_edit': True,
                'monitoring_delete': True,
                'monitoring_trigger': True,
                'integrations_view': True,
                'integrations_configure': True,
                'integrations_sync': True,
                'audit_view': True,
                'audit_export': True,
                'org_view_members': True,
                'org_invite_members': True,
                'org_manage_members': False,
                'org_manage_settings': False,
                'api_access': True,
                'api_keys_manage': False,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': True,
                'psa_ai_send_high_risk': True,
                'psa_ai_approve_reply': True,
                'psa_ai_apply_low_risk': True,
                'psa_ai_apply_high_risk': True,
                'psa_ai_approve_action': True,
                'psa_ai_run_script': True,
                'psa_ai_create_workflow': True,
                'psa_ai_billing': True,
                'psa_ai_admin': False,
                # KB
                'kb_view_articles': True,
                'kb_edit_articles': True,
                'kb_move_articles': True,
                'kb_manage_categories': True,
                'kb_publish_articles': True,
                # Reports + financials (v3.17.145) — Administrator: all True
                # except reports_manage_scheduled (admins delegate that).
                'reports_view_dashboards': True,
                'reports_view_financial': True,
                'view_profitability': True,
                'reports_view_sla': True,
                'reports_view_capacity': True,
                'reports_manage_dashboards': True,
                'reports_manage_scheduled': False,
                'resourcing_view_team': True,
                'resourcing_manage_cost_rates': True,
                'resourcing_approve_leave': True,
                'resourcing_manage_holidays': True,
                'billing_view_invoices': True,
                'billing_send_invoices': True,
                'billing_record_payments': True,
                'billing_view_aging': True,
                # Procurement (Phase 4) — Administrator: all True
                'procurement_view': True,
                'procurement_create_pr': True,
                'procurement_approve_pr': True,
                'procurement_create_po': True,
                'procurement_send_po': True,
                # CRM (Phase 5) — Administrator: all True
                'crm_view': True,
                'crm_create_lead': True,
                'crm_manage_pipeline': True,
                'crm_manage_campaigns': True,
                'crm_view_forecast': True,
                # Change management (Phase 6.1) — Administrator: all True
                'change_view': True,
                'change_create': True,
                'change_approve_cab': True,
                'change_implement': True,
                # Problem management (Phase 6.2) — Administrator: all True
                'problem_view': True,
                'problem_create': True,
                'problem_assign': True,
                'problem_resolve': True,
                # Release + catalog governance (Phase 6.3) — Administrator: all True
                'release_view': True,
                'release_manage': True,
                'release_freeze': True,
                'catalog_propose_change': True,
                'catalog_approve_change': True,
                # Phase 7 outsourcing — Administrator: True
                'outsourcing_share_tickets': True,
                # Phase 9 security alerts — Administrator: all True
                'security_alerts_view': True,
                'security_alerts_manage_connections': True,
                'security_alerts_acknowledge': True,
                'security_alerts_create_rules': True,
                'events_view': True,
                'events_link': True,
                'events_manage_ingestion': True,
                # PSA Tickets (v3.17.477) — Administrator: all True
                'tickets_view': True,
                'tickets_create': True,
                'tickets_edit': True,
                'tickets_assign': True,
                'tickets_view_all': True,
                'tickets_close': True,
                'tickets_delete': True,
                # Ticket routing — all True
                'routing_manage_rules': True,
                'routing_test': True,
                'routing_override': True,
            },
            {
                'name': 'Editor',
                'description': 'Create and edit content, but cannot delete or manage settings',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': True,
                'vault_edit': True,
                'vault_delete': False,
                'vault_export': False,
                'vault_view_password': True,
                'vault_manage_access_rules': False,
                'assets_view': True,
                'assets_create': True,
                'assets_edit': True,
                'assets_delete': False,
                'docs_view': True,
                'docs_create': True,
                'docs_edit': True,
                'docs_delete': False,
                'docs_publish': False,
                'files_view': True,
                'files_upload': True,
                'files_delete': False,
                'monitoring_view': True,
                'monitoring_create': True,
                'monitoring_edit': True,
                'monitoring_delete': False,
                'monitoring_trigger': True,
                'integrations_view': True,
                'integrations_configure': False,
                'integrations_sync': False,
                'audit_view': False,
                'audit_export': False,
                'org_view_members': True,
                'org_invite_members': False,
                'org_manage_members': False,
                'org_manage_settings': False,
                'api_access': True,
                'api_keys_manage': False,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': True,
                'psa_ai_send_high_risk': True,
                'psa_ai_approve_reply': True,
                'psa_ai_apply_low_risk': True,
                'psa_ai_apply_high_risk': True,
                'psa_ai_approve_action': False,
                'psa_ai_run_script': True,
                'psa_ai_create_workflow': True,
                'psa_ai_billing': False,
                'psa_ai_admin': False,
                # KB — Editor: no manage_categories
                'kb_view_articles': True,
                'kb_edit_articles': True,
                'kb_move_articles': True,
                'kb_manage_categories': False,
                'kb_publish_articles': True,
                # Reports + financials (v3.17.145) — Editor (techs):
                # dashboards only, no financial/sla/capacity/billing.
                'reports_view_dashboards': True,
                'reports_view_financial': False,
                'reports_view_sla': False,
                'reports_view_capacity': False,
                'reports_manage_dashboards': False,
                'reports_manage_scheduled': False,
                'resourcing_view_team': False,
                'resourcing_manage_cost_rates': False,
                'resourcing_approve_leave': False,
                'resourcing_manage_holidays': False,
                'billing_view_invoices': False,
                'billing_send_invoices': False,
                'billing_record_payments': False,
                'billing_view_aging': False,
                # Procurement (Phase 4) — Editor (techs): can file PRs,
                # cannot approve PRs / create / send POs.
                'procurement_view': True,
                'procurement_create_pr': True,
                'procurement_approve_pr': False,
                'procurement_create_po': False,
                'procurement_send_po': False,
                # CRM (Phase 5) — Editor: view + create_lead + manage_pipeline.
                'crm_view': True,
                'crm_create_lead': True,
                'crm_manage_pipeline': True,
                'crm_manage_campaigns': False,
                'crm_view_forecast': False,
                # Change management (Phase 6.1) — Editor: view + create only.
                'change_view': True,
                'change_create': True,
                'change_approve_cab': False,
                'change_implement': False,
                # Problem management (Phase 6.2) — Editor: view + create only.
                'problem_view': True,
                'problem_create': True,
                'problem_assign': False,
                'problem_resolve': False,
                # Release + catalog governance (Phase 6.3) — Editor: view + propose.
                'release_view': True,
                'release_manage': False,
                'release_freeze': False,
                'catalog_propose_change': True,
                'catalog_approve_change': False,
                # Phase 9 security alerts — Editor: view + acknowledge.
                'security_alerts_view': True,
                'security_alerts_manage_connections': False,
                'security_alerts_acknowledge': True,
                'security_alerts_create_rules': False,
                'events_view': True,
                'events_link': True,
                'events_manage_ingestion': False,
                # PSA Tickets (v3.17.477) — Editor: file + work, can't reassign or hard-delete.
                'tickets_view': True,
                'tickets_create': True,
                'tickets_edit': True,
                'tickets_assign': False,
                'tickets_view_all': False,
                'tickets_close': True,
                'tickets_delete': False,
            },
            {
                'name': 'Help Desk',
                'description': 'View and create tickets, view passwords, cannot edit or delete',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': False,
                'vault_edit': False,
                'vault_delete': False,
                'vault_export': False,
                'vault_view_password': True,
                'vault_manage_access_rules': False,
                'assets_view': True,
                'assets_create': False,
                'assets_edit': False,
                'assets_delete': False,
                'docs_view': True,
                'docs_create': True,
                'docs_edit': False,
                'docs_delete': False,
                'docs_publish': False,
                'files_view': True,
                'files_upload': True,
                'files_delete': False,
                'monitoring_view': True,
                'monitoring_create': False,
                'monitoring_edit': False,
                'monitoring_delete': False,
                'monitoring_trigger': False,
                'integrations_view': True,
                'integrations_configure': False,
                'integrations_sync': False,
                'audit_view': False,
                'audit_export': False,
                'org_view_members': True,
                'org_invite_members': False,
                'org_manage_members': False,
                'org_manage_settings': False,
                'api_access': False,
                'api_keys_manage': False,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': True,
                'psa_ai_send_high_risk': False,
                'psa_ai_approve_reply': False,
                'psa_ai_apply_low_risk': True,
                'psa_ai_apply_high_risk': False,
                'psa_ai_approve_action': False,
                'psa_ai_run_script': False,
                'psa_ai_create_workflow': False,
                'psa_ai_billing': False,
                'psa_ai_admin': False,
                # KB — Help Desk: view + minimal edit (matches docs_create=True)
                'kb_view_articles': True,
                'kb_edit_articles': False,
                'kb_move_articles': False,
                'kb_manage_categories': False,
                'kb_publish_articles': False,
                # Reports + financials (v3.17.145) — Help Desk:
                # dashboards only.
                'reports_view_dashboards': True,
                'reports_view_financial': False,
                'reports_view_sla': False,
                'reports_view_capacity': False,
                'reports_manage_dashboards': False,
                'reports_manage_scheduled': False,
                'resourcing_view_team': False,
                'resourcing_manage_cost_rates': False,
                'resourcing_approve_leave': False,
                'resourcing_manage_holidays': False,
                'billing_view_invoices': False,
                'billing_send_invoices': False,
                'billing_record_payments': False,
                'billing_view_aging': False,
                # Procurement (Phase 4) — Help Desk: view + file PRs.
                'procurement_view': True,
                'procurement_create_pr': True,
                'procurement_approve_pr': False,
                'procurement_create_po': False,
                'procurement_send_po': False,
                # CRM (Phase 5) — Help Desk: view only (so they can see
                # leads/opps without manipulating pipeline).
                'crm_view': True,
                'crm_create_lead': False,
                'crm_manage_pipeline': False,
                'crm_manage_campaigns': False,
                'crm_view_forecast': False,
                # Change management (Phase 6.1) — Help Desk: view + create.
                'change_view': True,
                'change_create': True,
                'change_approve_cab': False,
                'change_implement': False,
                # Problem management (Phase 6.2) — Help Desk: view + create.
                'problem_view': True,
                'problem_create': True,
                'problem_assign': False,
                'problem_resolve': False,
                # Release + catalog governance (Phase 6.3) — Help Desk: view + propose.
                'release_view': True,
                'release_manage': False,
                'release_freeze': False,
                'catalog_propose_change': True,
                'catalog_approve_change': False,
                # Phase 9 security alerts — Help Desk: view + acknowledge.
                'security_alerts_view': True,
                'security_alerts_manage_connections': False,
                'security_alerts_acknowledge': True,
                'security_alerts_create_rules': False,
                'events_view': True,
                'events_link': True,
                'events_manage_ingestion': False,
                # PSA Tickets (v3.17.477) — Help Desk: file + work, no assign / delete.
                'tickets_view': True,
                'tickets_create': True,
                'tickets_edit': True,
                'tickets_assign': False,
                'tickets_view_all': False,
                'tickets_close': True,
                'tickets_delete': False,
            },
            {
                'name': 'IT Manager',
                'description': 'Manage assets, monitoring, and infrastructure but limited password access',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': False,
                'vault_edit': False,
                'vault_delete': False,
                'vault_export': False,
                'vault_view_password': False,
                'vault_manage_access_rules': False,
                'assets_view': True,
                'assets_create': True,
                'assets_edit': True,
                'assets_delete': True,
                'docs_view': True,
                'docs_create': True,
                'docs_edit': True,
                'docs_delete': False,
                'docs_publish': True,
                'files_view': True,
                'files_upload': True,
                'files_delete': True,
                'monitoring_view': True,
                'monitoring_create': True,
                'monitoring_edit': True,
                'monitoring_delete': True,
                'monitoring_trigger': True,
                'integrations_view': True,
                'integrations_configure': False,
                'integrations_sync': True,
                'audit_view': True,
                'audit_export': False,
                'org_view_members': True,
                'org_invite_members': True,
                'org_manage_members': False,
                'org_manage_settings': False,
                'api_access': True,
                'api_keys_manage': False,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': True,
                'psa_ai_send_high_risk': True,
                'psa_ai_approve_reply': True,
                'psa_ai_apply_low_risk': True,
                'psa_ai_apply_high_risk': True,
                'psa_ai_approve_action': False,
                'psa_ai_run_script': True,
                'psa_ai_create_workflow': True,
                'psa_ai_billing': False,
                'psa_ai_admin': False,
                # KB — IT Manager: full KB access
                'kb_view_articles': True,
                'kb_edit_articles': True,
                'kb_move_articles': True,
                'kb_manage_categories': True,
                'kb_publish_articles': True,
                # Reports + financials (v3.17.145) — IT Manager:
                # dashboards + financial + sla + capacity, but NOT
                # manage_cost_rates (owner-only).
                'reports_view_dashboards': True,
                'reports_view_financial': True,
                'view_profitability': True,
                'reports_view_sla': True,
                'reports_view_capacity': True,
                'reports_manage_dashboards': True,
                'reports_manage_scheduled': False,
                'resourcing_view_team': True,
                'resourcing_manage_cost_rates': False,
                'resourcing_approve_leave': True,
                'resourcing_manage_holidays': True,
                'billing_view_invoices': True,
                'billing_send_invoices': False,
                'billing_record_payments': False,
                'billing_view_aging': True,
                # Procurement (Phase 4) — IT Manager: full procurement.
                'procurement_view': True,
                'procurement_create_pr': True,
                'procurement_approve_pr': True,
                'procurement_create_po': True,
                'procurement_send_po': True,
                # CRM (Phase 5) — IT Manager: full pipeline + forecast,
                # but no campaign management (sales/marketing keeps that).
                'crm_view': True,
                'crm_create_lead': True,
                'crm_manage_pipeline': True,
                'crm_manage_campaigns': False,
                'crm_view_forecast': True,
                # Change management (Phase 6.1) — IT Manager: all four.
                'change_view': True,
                'change_create': True,
                'change_approve_cab': True,
                'change_implement': True,
                # Problem management (Phase 6.2) — IT Manager: all four.
                'problem_view': True,
                'problem_create': True,
                'problem_assign': True,
                'problem_resolve': True,
                # Release + catalog governance (Phase 6.3) — IT Manager: all True
                'release_view': True,
                'release_manage': True,
                'release_freeze': True,
                'catalog_propose_change': True,
                'catalog_approve_change': True,
                # Phase 9 security alerts — IT Manager: all True
                'security_alerts_view': True,
                'security_alerts_manage_connections': True,
                'security_alerts_acknowledge': True,
                'security_alerts_create_rules': True,
                'events_view': True,
                'events_link': True,
                'events_manage_ingestion': True,
                # PSA Tickets (v3.17.477) — IT Manager: all True
                'tickets_view': True,
                'tickets_create': True,
                'tickets_edit': True,
                'tickets_assign': True,
                'tickets_view_all': True,
                'tickets_close': True,
                'tickets_delete': True,
                # Ticket routing — all True
                'routing_manage_rules': True,
                'routing_test': True,
                'routing_override': True,
            },
            {
                'name': 'Documentation Writer',
                'description': 'Full access to documentation, read-only for everything else',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': False,
                'vault_edit': False,
                'vault_delete': False,
                'vault_export': False,
                'vault_view_password': False,
                'vault_manage_access_rules': False,
                'assets_view': True,
                'assets_create': False,
                'assets_edit': False,
                'assets_delete': False,
                'docs_view': True,
                'docs_create': True,
                'docs_edit': True,
                'docs_delete': True,
                'docs_publish': True,
                'files_view': True,
                'files_upload': True,
                'files_delete': True,
                'monitoring_view': True,
                'monitoring_create': False,
                'monitoring_edit': False,
                'monitoring_delete': False,
                'monitoring_trigger': False,
                'integrations_view': True,
                'integrations_configure': False,
                'integrations_sync': False,
                'audit_view': False,
                'audit_export': False,
                'org_view_members': True,
                'org_invite_members': False,
                'org_manage_members': False,
                'org_manage_settings': False,
                'api_access': False,
                'api_keys_manage': False,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': False,
                'psa_ai_send_high_risk': False,
                'psa_ai_approve_reply': False,
                'psa_ai_apply_low_risk': False,
                'psa_ai_apply_high_risk': False,
                'psa_ai_approve_action': False,
                'psa_ai_run_script': False,
                'psa_ai_create_workflow': False,
                'psa_ai_billing': False,
                'psa_ai_admin': False,
                # KB — Documentation Writer: full KB access
                'kb_view_articles': True,
                'kb_edit_articles': True,
                'kb_move_articles': True,
                'kb_manage_categories': True,
                'kb_publish_articles': True,
                # Reports + financials (v3.17.145) — Documentation Writer:
                # dashboards only.
                'reports_view_dashboards': True,
                'reports_view_financial': False,
                'reports_view_sla': False,
                'reports_view_capacity': False,
                'reports_manage_dashboards': False,
                'reports_manage_scheduled': False,
                'resourcing_view_team': False,
                'resourcing_manage_cost_rates': False,
                'resourcing_approve_leave': False,
                'resourcing_manage_holidays': False,
                'billing_view_invoices': False,
                'billing_send_invoices': False,
                'billing_record_payments': False,
                'billing_view_aging': False,
                # Procurement (Phase 4) — Documentation Writer: view only.
                'procurement_view': True,
                'procurement_create_pr': False,
                'procurement_approve_pr': False,
                'procurement_create_po': False,
                'procurement_send_po': False,
                # CRM (Phase 5) — Documentation Writer: no CRM access.
                'crm_view': False,
                'crm_create_lead': False,
                'crm_manage_pipeline': False,
                'crm_manage_campaigns': False,
                'crm_view_forecast': False,
                # Change management (Phase 6.1) — Documentation Writer: view only.
                'change_view': True,
                'change_create': False,
                'change_approve_cab': False,
                'change_implement': False,
                # Problem management (Phase 6.2) — Documentation Writer: view only.
                'problem_view': True,
                'problem_create': False,
                'problem_assign': False,
                'problem_resolve': False,
                # Release + catalog governance (Phase 6.3) — Documentation Writer: view only.
                'release_view': True,
                'release_manage': False,
                'release_freeze': False,
                'catalog_propose_change': False,
                'catalog_approve_change': False,
                # Phase 9 security alerts — Documentation Writer: view only.
                'security_alerts_view': True,
                'security_alerts_manage_connections': False,
                'security_alerts_acknowledge': False,
                'security_alerts_create_rules': False,
                'events_view': True,
                'events_link': False,
                'events_manage_ingestion': False,
                # PSA Tickets (v3.17.477) — Documentation Writer: view only.
                'tickets_view': True,
                'tickets_create': False,
                'tickets_edit': False,
                'tickets_assign': False,
                'tickets_view_all': False,
                'tickets_close': False,
                'tickets_delete': False,
            },
            {
                'name': 'Read-Only',
                'description': 'View-only access to all content, cannot make any changes',
                'is_system_template': True,
                'vault_view': True,
                'vault_create': False,
                'vault_edit': False,
                'vault_delete': False,
                'vault_export': False,
                'vault_view_password': False,
                'vault_manage_access_rules': False,
                'assets_view': True,
                'assets_create': False,
                'assets_edit': False,
                'assets_delete': False,
                'docs_view': True,
                'docs_create': False,
                'docs_edit': False,
                'docs_delete': False,
                'docs_publish': False,
                'files_view': True,
                'files_upload': False,
                'files_delete': False,
                'monitoring_view': True,
                'monitoring_create': False,
                'monitoring_edit': False,
                'monitoring_delete': False,
                'monitoring_trigger': False,
                'integrations_view': True,
                'integrations_configure': False,
                'integrations_sync': False,
                'audit_view': False,
                'audit_export': False,
                'org_view_members': True,
                'org_invite_members': False,
                'org_manage_members': False,
                'org_manage_settings': False,
                'api_access': False,
                'api_keys_manage': False,
                'psa_ai_view': True,
                'psa_ai_send_low_risk': False,
                'psa_ai_send_high_risk': False,
                'psa_ai_approve_reply': False,
                'psa_ai_apply_low_risk': False,
                'psa_ai_apply_high_risk': False,
                'psa_ai_approve_action': False,
                'psa_ai_run_script': False,
                'psa_ai_create_workflow': False,
                'psa_ai_billing': False,
                'psa_ai_admin': False,
                # KB — Read-Only: view only
                'kb_view_articles': True,
                'kb_edit_articles': False,
                'kb_move_articles': False,
                'kb_manage_categories': False,
                'kb_publish_articles': False,
                # Reports + financials (v3.17.145) — Read-Only:
                # dashboards only, no mutations.
                'reports_view_dashboards': True,
                'reports_view_financial': False,
                'reports_view_sla': False,
                'reports_view_capacity': False,
                'reports_manage_dashboards': False,
                'reports_manage_scheduled': False,
                'resourcing_view_team': False,
                'resourcing_manage_cost_rates': False,
                'resourcing_approve_leave': False,
                'resourcing_manage_holidays': False,
                'billing_view_invoices': False,
                'billing_send_invoices': False,
                'billing_record_payments': False,
                'billing_view_aging': False,
                # Procurement (Phase 4) — Read-Only: view only.
                'procurement_view': True,
                'procurement_create_pr': False,
                'procurement_approve_pr': False,
                'procurement_create_po': False,
                'procurement_send_po': False,
                # CRM (Phase 5) — Read-Only: only crm_view.
                'crm_view': True,
                'crm_create_lead': False,
                'crm_manage_pipeline': False,
                'crm_manage_campaigns': False,
                'crm_view_forecast': False,
                # Change management (Phase 6.1) — Read-Only: view only.
                'change_view': True,
                'change_create': False,
                'change_approve_cab': False,
                'change_implement': False,
                # Problem management (Phase 6.2) — Read-Only: view only.
                'problem_view': True,
                'problem_create': False,
                'problem_assign': False,
                'problem_resolve': False,
                # Release + catalog governance (Phase 6.3) — Read-Only: view only.
                'release_view': True,
                'release_manage': False,
                'release_freeze': False,
                'catalog_propose_change': False,
                'catalog_approve_change': False,
                # Phase 9 security alerts — Read-Only: view only.
                'security_alerts_view': True,
                'security_alerts_manage_connections': False,
                'security_alerts_acknowledge': False,
                'security_alerts_create_rules': False,
                'events_view': True,
                'events_link': False,
                'events_manage_ingestion': False,
                # PSA Tickets (v3.17.477) — Read-Only: view only.
                'tickets_view': True,
                'tickets_create': False,
                'tickets_edit': False,
                'tickets_assign': False,
                'tickets_view_all': False,
                'tickets_close': False,
                'tickets_delete': False,
            },
            # --- MSP-named sample roles (v3.17.164) -----------------------
            # Built via _build() so they only flip the listed perms; every
            # other RoleTemplate boolean defaults False, which means new
            # permission fields added later are safely off by default for
            # these sample roles. Users can edit them at /accounts/roles/
            # like any other role template — they're starting points.
            _build(
                'Client',
                'Customer portal user — files tickets and views items their org admin has shared.',
                vault_view=True,
                vault_view_password=True,
                assets_view=True,
                docs_view=True,
                files_view=True,
                kb_view_articles=True,
                change_view=True,
                procurement_view=True,
                # Phase 6.3 — view only
                release_view=True,
                # PSA Tickets (v3.17.477) — Client: file own tickets.
                tickets_view=True,
                tickets_create=True,
            ),
            _build(
                'Client Admin',
                "Customer org admin — manages who at their organization can see shared vault items + invite other portal users.",
                # Inherits Client's view perms
                vault_view=True,
                vault_view_password=True,
                assets_view=True,
                docs_view=True,
                files_view=True,
                kb_view_articles=True,
                change_view=True,
                procurement_view=True,
                # + own-org user/vault management
                vault_create=True,
                vault_edit=True,
                docs_create=True,
                docs_edit=True,
                org_view_members=True,
                org_invite_members=True,
                org_manage_members=True,
                # Phase 6.3 — view only
                release_view=True,
                # PSA Tickets (v3.17.477) — Client Admin: file + edit own-org tickets.
                tickets_view=True,
                tickets_create=True,
                tickets_edit=True,
                tickets_close=True,
            ),
            _build(
                'Technician',
                'Internal tech doing day-to-day support work — tickets, time, asset edits, KB contributions.',
                vault_view=True,
                vault_create=True,
                vault_edit=True,
                vault_view_password=True,
                assets_view=True,
                assets_create=True,
                assets_edit=True,
                docs_view=True,
                docs_create=True,
                docs_edit=True,
                files_view=True,
                files_upload=True,
                monitoring_view=True,
                monitoring_create=True,
                monitoring_edit=True,
                monitoring_trigger=True,
                integrations_view=True,
                org_view_members=True,
                kb_view_articles=True,
                kb_edit_articles=True,
                kb_move_articles=True,
                reports_view_dashboards=True,
                procurement_view=True,
                procurement_create_pr=True,
                change_view=True,
                change_create=True,
                problem_view=True,
                problem_create=True,
                psa_ai_request_triage=True,
                # Phase 6.3 — Technician: view + propose only
                release_view=True,
                catalog_propose_change=True,
                # Phase 9 — Technician: view + acknowledge
                security_alerts_view=True,
                security_alerts_acknowledge=True,
                # PSA Tickets (v3.17.477) — Technician: file + work, no reassign.
                tickets_view=True,
                tickets_create=True,
                tickets_edit=True,
                tickets_close=True,
            ),
            _build(
                'Tech Manager',
                'Supervises technicians — approves leave, dispatches work, approves change requests + procurement requisitions.',
                # Everything Technician has
                vault_view=True,
                vault_create=True,
                vault_edit=True,
                vault_view_password=True,
                assets_view=True,
                assets_create=True,
                assets_edit=True,
                docs_view=True,
                docs_create=True,
                docs_edit=True,
                files_view=True,
                files_upload=True,
                monitoring_view=True,
                monitoring_create=True,
                monitoring_edit=True,
                monitoring_trigger=True,
                integrations_view=True,
                org_view_members=True,
                kb_view_articles=True,
                kb_edit_articles=True,
                kb_move_articles=True,
                reports_view_dashboards=True,
                procurement_view=True,
                procurement_create_pr=True,
                change_view=True,
                change_create=True,
                problem_view=True,
                problem_create=True,
                psa_ai_request_triage=True,
                # + Tech Manager additions
                vault_delete=True,
                docs_delete=True,
                docs_publish=True,
                monitoring_delete=True,
                audit_view=True,
                org_invite_members=True,
                kb_publish_articles=True,
                kb_manage_categories=True,
                reports_view_capacity=True,
                reports_view_sla=True,
                resourcing_view_team=True,
                resourcing_approve_leave=True,
                procurement_approve_pr=True,
                change_approve_cab=True,
                change_implement=True,
                problem_assign=True,
                problem_resolve=True,
                # Phase 6.3 — Tech Manager: full release + catalog governance
                release_view=True,
                release_manage=True,
                release_freeze=True,
                catalog_propose_change=True,
                catalog_approve_change=True,
                # Phase 7 outsourcing — Tech Manager: True
                outsourcing_share_tickets=True,
                # Phase 9 — Tech Manager: full
                security_alerts_view=True,
                security_alerts_manage_connections=True,
                security_alerts_acknowledge=True,
                security_alerts_create_rules=True,
                # PSA Tickets (v3.17.477) — Tech Manager: full incl. assign.
                tickets_view=True,
                tickets_create=True,
                tickets_edit=True,
                tickets_assign=True,
                tickets_view_all=True,
                tickets_close=True,
            ),
            _build(
                'Office Manager',
                'Financial + operations — sends invoices, records payments, sees aging, manages cost rates + CRM pipeline.',
                # Everything Tech Manager has
                vault_view=True,
                vault_create=True,
                vault_edit=True,
                vault_view_password=True,
                assets_view=True,
                assets_create=True,
                assets_edit=True,
                docs_view=True,
                docs_create=True,
                docs_edit=True,
                files_view=True,
                files_upload=True,
                monitoring_view=True,
                monitoring_create=True,
                monitoring_edit=True,
                monitoring_trigger=True,
                integrations_view=True,
                org_view_members=True,
                kb_view_articles=True,
                kb_edit_articles=True,
                kb_move_articles=True,
                reports_view_dashboards=True,
                procurement_view=True,
                procurement_create_pr=True,
                change_view=True,
                change_create=True,
                problem_view=True,
                problem_create=True,
                psa_ai_request_triage=True,
                vault_delete=True,
                docs_delete=True,
                docs_publish=True,
                monitoring_delete=True,
                audit_view=True,
                org_invite_members=True,
                kb_publish_articles=True,
                kb_manage_categories=True,
                reports_view_capacity=True,
                reports_view_sla=True,
                resourcing_view_team=True,
                resourcing_approve_leave=True,
                procurement_approve_pr=True,
                change_approve_cab=True,
                change_implement=True,
                problem_assign=True,
                problem_resolve=True,
                # + Office Manager additions
                vault_export=True,
                vault_manage_access_rules=True,
                integrations_configure=True,
                integrations_sync=True,
                audit_export=True,
                api_access=True,
                billing_view_invoices=True,
                billing_send_invoices=True,
                billing_record_payments=True,
                billing_view_aging=True,
                reports_view_financial=True, view_profitability=True,
                reports_manage_dashboards=True,
                reports_manage_scheduled=True,
                resourcing_manage_cost_rates=True,
                resourcing_manage_holidays=True,
                procurement_create_po=True,
                procurement_send_po=True,
                crm_view=True,
                crm_create_lead=True,
                crm_manage_pipeline=True,
                crm_manage_campaigns=True,
                crm_view_forecast=True,
                # Phase 6.3 — Office Manager: full release + catalog governance
                release_view=True,
                release_manage=True,
                release_freeze=True,
                catalog_propose_change=True,
                catalog_approve_change=True,
                # Phase 7 outsourcing — Office Manager: True
                outsourcing_share_tickets=True,
                # Phase 9 — Office Manager: full
                security_alerts_view=True,
                security_alerts_manage_connections=True,
                security_alerts_acknowledge=True,
                security_alerts_create_rules=True,
                # PSA Tickets (v3.17.477) — Office Manager: full incl. assign / delete.
                tickets_view=True,
                tickets_create=True,
                tickets_edit=True,
                tickets_assign=True,
                tickets_view_all=True,
                tickets_close=True,
                tickets_delete=True,
            ),
            _build(
                'Full Admin',
                'Full access to everything (alias for Owner).',
                **{k: True for k in ALL_FALSE.keys()},
            ),
        ]

        # Phase 8 RMM tiers: L1, L2, L3, Platform Administrator.
        from .rmm_role_templates import template_rows
        for name, defaults in template_rows(ALL_FALSE.keys()):
            # The L1/L2/L3 tier templates are adopted by the built-in roles
            # and renamed ("RMM L1 — Help Desk" -> "L1 Tech"): look them up
            # by tier, so a renamed one is not created again under its old name.
            if cls.objects.filter(organization=None, is_system_template=True,
                                  rmm_tier=defaults['rmm_tier']).exists():
                continue
            templates.append(dict(defaults, name=name))

        for template_data in templates:
            template, created = cls.objects.get_or_create(
                name=template_data['name'],
                organization=None,
                defaults=template_data
            )
            if created:
                print(f"Created system role template: {template.name}")

        # The roles & access program's built-in internal and customer roles
        # (accounts.role_seeds): created when missing, upgraded only while
        # never customized.
        from .role_seeds import seed_builtin_roles
        seed_builtin_roles(cls)


def normalize_group_dn(dn):
    """Directory DNs compare case-insensitively; whitespace around the
    comma-separated parts is not significant."""
    return ','.join(part.strip() for part in (dn or '').split(',')).strip().lower()


class LDAPGroupMapping(BaseModel):
    """Directory group -> customer membership with a role.

    On every LDAP sign-in the user's mapped groups are checked: a membership
    is created (or re-activated / re-roled) in `organization` for each mapped
    group the user is in, and memberships created by a mapping are
    deactivated when the user is no longer in any mapped group for that
    customer. Memberships not created by a mapping are never touched.
    """
    group_dn = models.CharField(max_length=500, help_text='Distinguished name of the directory group')
    # 500 chars keeps the unique index within MariaDB's utf8mb4 key limit.
    group_dn_normalized = models.CharField(max_length=500, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name='ldap_group_mappings')
    role_template = models.ForeignKey('RoleTemplate', on_delete=models.PROTECT,
                                      related_name='ldap_group_mappings')
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        db_table = 'ldap_group_mappings'
        ordering = ['organization__name', 'group_dn']
        unique_together = [['group_dn_normalized', 'organization']]

    def __str__(self):
        return f"{self.group_dn} -> {self.organization} ({self.role_template.name})"

    def role_allowed(self):
        """System / global roles, or the customer's own custom roles."""
        rt = self.role_template
        return rt is not None and rt.organization_id in (None, self.organization_id)

    def save(self, *args, **kwargs):
        self.group_dn = (self.group_dn or '').strip()
        self.group_dn_normalized = normalize_group_dn(self.group_dn)
        super().save(*args, **kwargs)


class RoleReviewItem(models.Model):
    """An assignment an administrator should look at: found by the roles &
    access migration (accounts 0046) or by a later reseed. Listing one
    changes nothing; it is a to-do, not a decision.

    Shown at Access Management -> Roles -> Review and by
    `manage.py roles_migration_report`."""
    REASONS = [
        ('staff_no_global_role', 'MSP staff without a global role (reach decided by memberships)'),
        ('legacy_owner_role', 'Owner role without a template'),
        ('legacy_admin_role', 'Admin role without a template'),
        ('customer_internal_role', 'Customer user holds a role with internal-only permissions'),
        ('customer_legacy_write_role', 'Customer user on a simple Editor / Admin / Owner role'),
        ('template_overrides_role', 'Role template set together with a different simple role'),
        ('no_active_owner', 'Organization without an active owner'),
        ('builtin_customized', 'Built-in role customized; newer definition not applied'),
        ('superuser_membership', 'Superuser with organization memberships'),
        ('inactive_user_owner', 'Inactive user is an organization owner'),
        ('authz_staff_memberships', 'MSP staff without a global role: memberships no longer apply at every client'),
        ('authz_staff_no_sources', 'MSP staff with no role, membership or access group: no longer reaches every client'),
        ('authz_django_staff', 'Django staff account without a staff profile: no longer reaches every customer'),
        ('authz_restricted_scope', 'Assigned / own record scope: no longer widened to the whole customer'),
        ('other', 'Other'),
    ]
    OPEN, RESOLVED, DISMISSED = 'open', 'resolved', 'dismissed'
    STATUSES = [(OPEN, 'Open'), (RESOLVED, 'Resolved'), (DISMISSED, 'Dismissed')]

    reason = models.CharField(max_length=40, choices=REASONS)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    membership = models.ForeignKey(Membership, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    role_template = models.ForeignKey(RoleTemplate, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')
    detail = models.TextField(blank=True)
    source = models.CharField(max_length=40, default='migration_0046')
    status = models.CharField(max_length=12, choices=STATUSES, default=OPEN)
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'role_review_items'
        ordering = ['status', 'reason', 'pk']

    def __str__(self):
        return f'{self.get_reason_display()}: {self.detail[:60]}'


class AuthorizationRestore(models.Model):
    """One explicit grant an administrator created on the Authorization review
    screen or with `manage.py authz_impact --restore` for an account whose
    access changed when inherited / implicit access was removed (117.1,
    117.3; accounts.authz_review).

    Durable record of who restored what for whom (the role audit trail
    carries the same event); `--revert` / the review screen undoes exactly
    what is recorded here, never anything given by hand."""
    RESTORE_PREVIOUS = 'restore_previous'
    ASSIGN_GLOBAL_ROLE = 'assign_global_role'
    MAKE_STAFF = 'make_staff'
    ACTIONS = [
        (RESTORE_PREVIOUS, 'Restored the previous reach as an explicit access group'),
        (ASSIGN_GLOBAL_ROLE, 'Assigned a global role'),
        (MAKE_STAFF, 'Made the account MSP staff with a global role'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    action = models.CharField(max_length=30, choices=ACTIONS)
    role_template = models.ForeignKey('RoleTemplate', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')
    created_role = models.BooleanField(default=False, help_text='The role template was created by the restore.')
    access_group_id = models.IntegerField(null=True, blank=True,
                                          help_text='tech_access.TechnicianGroup created by the restore.')
    previous_global_role = models.ForeignKey('RoleTemplate', on_delete=models.SET_NULL, null=True, blank=True,
                                             related_name='+')
    previous_user_type = models.CharField(max_length=20, blank=True, default='')
    previous_client_scope = models.CharField(max_length=20, blank=True, default='')
    previous_scope_org_ids = models.JSONField(null=True, blank=True)
    permissions = models.JSONField(default=list, blank=True, help_text='Permission keys the restore granted.')
    organization_ids = models.JSONField(null=True, blank=True,
                                        help_text='Customers the grant covers; null = every customer.')
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    source = models.CharField(max_length=40, default='review_screen')
    created_at = models.DateTimeField(auto_now_add=True)
    reverted_at = models.DateTimeField(null=True, blank=True)
    reverted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        db_table = 'accounts_authorization_restores'
        ordering = ['-created_at', '-pk']

    def __str__(self):
        return f'{self.user_id}: {self.action}'


class PortalAccessGrant(models.Model):
    """One customer add-on role the portal permissions migration (or
    `manage.py portal_access_impact --apply / --restore`) added to a
    membership to keep access it already had (accounts.portal_access).

    The record is what makes the change reversible: reversing the migration,
    or `portal_access_impact --revert`, removes exactly the add-ons recorded
    here and nothing an administrator added by hand."""
    REASONS = [
        ('portal_user', 'Existing portal user: keeps filing and replying to tickets'),
        ('org_admin', 'Customer administrator (portal admin): keeps organization-wide access'),
        ('named_approver', 'Named approver of a request type at this customer'),
        ('restore', 'Restored by an administrator (portal_access_impact --restore)'),
    ]
    membership = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name='portal_access_grants')
    role_template = models.ForeignKey(RoleTemplate, on_delete=models.CASCADE, related_name='+')
    reason = models.CharField(max_length=20, choices=REASONS)
    source = models.CharField(max_length=40, default='migration')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'portal_access_grants'
        ordering = ['membership_id', 'pk']
        unique_together = [['membership', 'role_template']]

    def __str__(self):
        return f'{self.membership_id}: {self.role_template_id} ({self.reason})'


class OwnershipTransfer(models.Model):
    """Explicit ownership transfer of one organization (accounts.ownership).

    The current owner names a new owner among the active members and
    confirms with their password and the organization's name; the transfer
    then applies at once: the new owner gets the Owner role, the previous
    owner keeps the role they picked (or stays co-owner). Ownership never
    moves through the generic member / user edit forms."""
    PENDING, COMPLETED, CANCELLED = 'pending', 'completed', 'cancelled'
    STATUSES = [(PENDING, 'Pending'), (COMPLETED, 'Completed'), (CANCELLED, 'Cancelled')]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='ownership_transfers')
    from_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    to_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    previous_owner_role = models.ForeignKey(RoleTemplate, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='+',
                                            help_text='Role the previous owner keeps; empty = stays co-owner.')
    status = models.CharField(max_length=12, choices=STATUSES, default=PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'ownership_transfers'
        ordering = ['-created_at']


class AzureADLinkRequest(models.Model):
    """A Microsoft sign-in that named the e-mail address of an existing
    account which is not linked to that Microsoft identity (v3.17.688).

    The sign-in is refused. An administrator may confirm the link from the
    user's page after checking with the person; nothing is linked otherwise.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='azure_link_requests')
    tenant_id = models.CharField(max_length=64)
    object_id = models.CharField(max_length=64)
    claimed_email = models.CharField(max_length=320, blank=True, default='')
    claimed_name = models.CharField(max_length=255, blank=True, default='')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        db_table = 'azure_ad_link_requests'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} <- {self.tenant_id}/{self.object_id} ({self.status})'


class AuthzGeneration(models.Model):
    """One row, bumped by accounts.authz_cache.invalidate() on every change
    that alters what someone may reach (roles, memberships, profiles, access
    groups, ...). Unlike authz_cache.generation(), which lives in one process,
    every worker reads the same row, so state a worker keeps between requests
    (core.nav_cache: the sidebar's gate decisions) is dropped by a change made
    in any worker. Reading it is one primary-key lookup."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    value = models.BigIntegerField(default=0)

    class Meta:
        db_table = 'accounts_authz_generation'
        verbose_name = 'Authorization generation'


class EmailDigestItem(models.Model):
    """Roadmap 52.25: one notification e-mail held for a person's digest.

    Rows are deleted once the digest carrying them is sent, or when the
    person turns e-mail notifications off."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='email_digest_items')
    subject = models.CharField(max_length=255)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.user_id}: {self.subject}'


# Identity lifecycle (roadmap 111.2-111.4): access reviews, offboarding,
# break-glass uses and the credential rotation queue.
from .identity_models import (  # noqa: E402,F401
    AccessReview, AccessReviewItem, AccessReviewSchedule, BreakGlassUse, CredentialRotationTask,
    OffboardingRecord,
)


from django_otp.models import Device as _OTPDevice  # noqa: E402


class PasskeyCredential(_OTPDevice):
    """A passkey (WebAuthn credential) registered by a user (Phase 111.1).

    A django-otp Device, so `user_has_device` counts it as a second factor and
    `django_otp.login()` marks the session verified after a passkey sign-in
    (accounts/passkey_views.py). It never verifies a typed token. The private
    key never leaves the authenticator; only the COSE public key is stored.
    `name` is the user's label and is never "default" (that name is reserved
    for the TOTP device django-two-factor-auth treats as the default)."""
    credential_id = models.TextField(help_text='base64url credential id from the authenticator')
    # SHA-256 of the raw credential id: the unique, indexed lookup key (a
    # credential id may be up to 1023 bytes, too long for a MySQL index).
    credential_hash = models.CharField(max_length=64, unique=True)
    public_key = models.BinaryField(help_text='COSE public key as registered')
    alg = models.IntegerField(help_text='COSE algorithm (-7 ES256, -257 RS256)')
    sign_count = models.BigIntegerField(default=0)
    aaguid = models.CharField(max_length=36, blank=True)
    attestation_format = models.CharField(max_length=20, blank=True)
    backup_eligible = models.BooleanField(default=False)
    backup_state = models.BooleanField(default=False)
    clone_warning = models.BooleanField(
        default=False, help_text='Set when a sign-in presented a signature counter that did not grow.')
    # SHA-256 of the challenge of the last accepted assertion: a second
    # submission of the same assertion (double submit, concurrent request) is
    # refused as a replay instead of tripping the clone check (review 2026-12-08).
    last_challenge_hash = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    # Hardware security keys (151.11, WP-07, ARCHITECTURE §5.2). Registered
    # through "Register a security key" (attestation requested), classified
    # by accounts.hardware_keys; ordinary passkeys keep the defaults.
    security_key = models.BooleanField(
        default=False, help_text='Registered with the security-key enrolment (attestation requested).')
    attestation_verified = models.BooleanField(
        default=False, help_text='The attestation chained to an approved authenticator\'s trust root.')
    attestation_chain_fingerprint = models.CharField(
        max_length=64, blank=True, default='', help_text='SHA-256 of the trust root the attestation chained to.')
    transports = models.CharField(max_length=100, blank=True, default='',
                                  help_text='Transports the browser reported (usb, nfc, ble, internal), informational.')
    HARDWARE_UNVERIFIED = 'unverified'
    HARDWARE_ATTESTED = 'approved_attested'
    HARDWARE_MANUAL = 'approved_manual'
    HARDWARE_CLASS_CHOICES = [
        (HARDWARE_UNVERIFIED, 'Not an approved hardware key'),
        (HARDWARE_ATTESTED, 'Approved hardware key (attestation verified)'),
        (HARDWARE_MANUAL, 'Approved hardware key (approved by an administrator, attestation not verified)'),
    ]
    hardware_class = models.CharField(max_length=20, choices=HARDWARE_CLASS_CHOICES, default=HARDWARE_UNVERIFIED)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    revocation_reason = models.CharField(max_length=255, blank=True, default='')

    class Meta(_OTPDevice.Meta):
        verbose_name = 'Passkey'
        ordering = ['created_at']

    def verify_token(self, token):
        return False

    def verify_is_allowed(self):
        return (not self.clone_warning, None if not self.clone_warning else {'reason': 'clone_warning'})

    def throttle_reset(self, commit=True):
        pass

    def throttle_increment(self, commit=True):
        pass


# --- hardware security keys (151.11, WP-07, ARCHITECTURE §5) -------------------------------


class HardwareKeySettings(models.Model):
    """Install-wide hardware security key mode (one row, pk=1). Default
    `disabled`: nothing changes for sign-in, passkeys or TOTP."""
    MODE_DISABLED = 'disabled'
    MODE_OPTIONAL = 'optional'
    MODE_ENFORCED = 'enforced_by_rules'
    MODE_CHOICES = [
        (MODE_DISABLED, 'Disabled'),
        (MODE_OPTIONAL, 'Optional: users may register security keys; nothing is required'),
        (MODE_ENFORCED, 'Enforced by rules: the rules below require an approved key for vault secrets'),
    ]
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    mode = models.CharField(max_length=20, choices=MODE_CHOICES, default=MODE_DISABLED)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        db_table = 'accounts_hardware_key_settings'
        verbose_name = 'Hardware key settings'
        verbose_name_plural = 'Hardware key settings'

    def __str__(self):
        return f'Hardware keys: {self.mode}'

    @classmethod
    def get_solo(cls):
        from django.db import IntegrityError, transaction
        row = cls.objects.filter(pk=1).first()
        if row is not None:
            return row
        try:
            with transaction.atomic():
                return cls.objects.create(pk=1)
        except IntegrityError:
            return cls.objects.get(pk=1)


class ApprovedAuthenticator(models.Model):
    """An authenticator model (AAGUID) an administrator approved, with the
    vendor's attestation root certificates. fido-u2f keys have no AAGUID and
    are matched by the all-zero AAGUID entry."""
    aaguid = models.CharField(max_length=36, unique=True)
    name = models.CharField(max_length=100)
    attestation_required = models.BooleanField(
        default=True, help_text='Only keys whose attestation chains to the roots below qualify. When off, an '
                                'administrator may approve individual keys of this model after checking them '
                                'in person.')
    trust_roots_pem = models.TextField(blank=True, default='',
                                       help_text='PEM attestation root certificate(s) published by the vendor.')
    notes = models.TextField(blank=True, default='')
    enabled = models.BooleanField(default=True)
    added_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'accounts_approved_authenticator'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.aaguid})'


class HardwareKeyRequirement(models.Model):
    """A rule requiring an approved hardware key to see vault secrets. Applies
    only while HardwareKeySettings.mode is `enforced_by_rules`."""
    SCOPE_USER = 'user'
    SCOPE_ROLE = 'role'
    SCOPE_CUSTOMER = 'customer'
    SCOPE_CLASSIFICATION = 'classification'
    SCOPE_CREDENTIAL = 'credential'
    SCOPE_CHOICES = [
        (SCOPE_USER, 'User'), (SCOPE_ROLE, 'Role'), (SCOPE_CUSTOMER, 'Customer'),
        (SCOPE_CLASSIFICATION, 'Credential classification'), (SCOPE_CREDENTIAL, 'Credential'),
    ]
    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    role_template = models.ForeignKey('RoleTemplate', on_delete=models.CASCADE, null=True, blank=True,
                                      related_name='+')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    classification = models.CharField(max_length=16, blank=True, default='')
    # The vault entry's id (no foreign key: accounts migrations never depend on vault ones).
    password_pk = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    note = models.CharField(max_length=255, blank=True, default='')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'accounts_hardware_key_requirement'
        ordering = ['scope', 'created_at']

    def __str__(self):
        return f'Hardware key required ({self.scope})'


class HardwareKeyExemption(models.Model):
    """Lost-key recovery: for at most 24 hours the user's ordinary step-up
    satisfies a hardware-key requirement. Requested by one vault security
    administrator, active only once a different administrator approves it
    (or, in single-administrator mode, after a waiting period). Never touches
    host-proof key material."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    reason = models.CharField(max_length=500)
    hours = models.PositiveSmallIntegerField(default=4)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    until = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        db_table = 'accounts_hardware_key_exemption'
        ordering = ['-requested_at']

    def __str__(self):
        return f'Hardware key exemption for user {self.user_id}'
