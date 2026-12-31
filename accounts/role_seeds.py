"""
Built-in role templates of the roles & access program, and the seeder that
creates them without ever overwriting a customized role.

Each definition has a stable `key` (RoleTemplate.seed_key), a `version` and
the full permission map. The seeder, for each definition:

  * no template with that seed_key yet:
      - an existing system template listed in `adopt` (e.g. "Owner", the RMM
        tier templates) is adopted: it gets the seed_key, and only the
        permissions introduced by this program (NEW_FLAG_KEYS) are set from
        the definition. Its existing permissions are left exactly as they are;
      - otherwise the template is created from the definition. If a
        different role already uses the name, nothing is created and the
        clash is listed for review;
  * a template with that seed_key on an older version:
      - permissions still equal to what was seeded (checksum match): the new
        definition is applied;
      - customized since (checksum differs): left alone, listed for review;
  * same version: nothing.

Display names: a built-in role whose name is still one of its earlier
built-in names (`former_names`) is renamed to the current one (accounts
0065: "RMM L1 — Help Desk" -> "L1 Tech" ...); a name an administrator
changed is kept. Renaming never touches permissions. Code finds built-in
roles by seed_key (or rmm_tier), never by name.

So reseeding (migrations, `manage.py init_role_templates`, `manage.py
seed_roles`) is idempotent and never undoes an administrator's edits.

Mapping to roles that already existed (docs/ROLES_AND_ACCESS.md):

  Organization Owner        -> existing "Owner" (adopted)
  Organization Administrator-> new. The existing "Administrator" template is
                               a different role (content admin with secret
                               reveal, no user management) and stays as is.
  Level 1/2/3 Technician    -> existing "RMM L1 — Help Desk", "RMM L2 —
                               Technician", "RMM L3 — Senior Technician"
                               (adopted; their RMM tier is unchanged)
  Service Manager, Sales Representative, Sales Manager, Billing / Finance,
  Internal Read-Only / Auditor, Customer Administrator, Customer Manager,
  Customer Standard User, Customer Read-Only, and the customer add-on roles
  Billing Contact, Contract Reviewer, Authorized Contract Signer, Request
  Approver, Ticket Contributor, Organization Ticket Viewer, Named Approver,
  Agreement Evidence Viewer -> new.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Dict, List, Tuple

from .permission_registry import ALL_KEYS

# Permissions introduced by the roles & access program (accounts 0045).
NEW_FLAG_KEYS = (
    'org_manage_privileged', 'roles_manage', 'org_owner', 'tickets_view_internal',
    'quotes_view', 'quotes_edit', 'quotes_send', 'quotes_approve_discount',
    'contracts_view', 'contracts_view_pricing', 'contracts_edit_draft', 'contracts_manage_templates',
    'contracts_submit_approval', 'contracts_approve', 'contracts_send', 'contracts_manage_links',
    'contracts_countersign', 'contracts_void', 'contracts_download_signed', 'contracts_view_audit',
    'contracts_settings',
    'portal_tickets_view_org', 'portal_approve_requests', 'portal_billing_contact',
    'portal_contract_review', 'portal_contract_sign',
    'portal_tickets_create', 'portal_tickets_reply', 'portal_agreements_view_org',
    'crm_approve_commissions', 'billing_approve_invoices', 'billing_issue_credit', 'billing_manage_charges',
    'reports_export', 'vehicles_view', 'vehicles_manage', 'scheduling_manage_wallboard',
    'psa_manage_workflow_rules', 'timesheets_approve', 'resourcing_view_payroll',
    'docs_view_internal', 'vault_approve_reveal', 'integrations_view_synced_psa', 'netconfig_view_configs',
)
CONTRACT_KEYS = tuple(k for k in NEW_FLAG_KEYS if k.startswith('contracts_'))


def checksum(values: Dict[str, bool], rmm_tier: str = '') -> str:
    body = ';'.join(f'{k}={int(bool(v))}' for k, v in sorted(values.items()))
    return hashlib.sha256(f'{body}|tier={rmm_tier or ""}'.encode()).hexdigest()


@dataclass
class RoleDef:
    key: str
    name: str
    audience: str
    description: str
    flags: Dict[str, bool]
    version: int = 1
    adopt: Tuple[str, ...] = ()
    rmm_tier: str = ''
    spec_name: str = ''           # the name the requirement uses, when different
    former_names: Tuple[str, ...] = ()  # earlier built-in names, renamed while unedited

    def full_flags(self, field_names) -> Dict[str, bool]:
        data = {f: False for f in field_names}
        data.update({k: bool(v) for k, v in self.flags.items() if k in data})
        return data


def _on(*keys, **extra) -> Dict[str, bool]:
    d = {k: True for k in keys}
    d.update(extra)
    return d


VIEW_BASICS = ('org_view_members', 'kb_view_articles', 'reports_view_dashboards')

# --- internal ------------------------------------------------------------------

# Threat & Exposure Assessment (accounts 0080, Phase 118). Superusers hold
# everything; administrator roles view and manage; technicians view and work
# assessments; customer roles see scores and history only while customer-facing
# risk visibility is on (threat_exposure.access).
THREAT_ALL = tuple(k for k in ALL_KEYS if k.startswith('threat_'))
THREAT_TECH = ('threat_view_scores', 'threat_view_details', 'threat_view_history', 'threat_view_recommendations',
               'threat_create_assessments', 'threat_edit_assessments', 'threat_manage_evidence',
               'threat_manage_findings')
# accounts 0081 (Phase 119, 119.2): threat intelligence. Technicians view intelligence and keep
# watchlists; senior technicians confirm applicability and mark not affected (they recorded every
# intel status with threat_manage_findings before); managers also run campaigns and synchronization.
THREAT_INTEL_TECH = ('threat_view_intel', 'threat_manage_watchlists')
THREAT_TECH = THREAT_TECH + THREAT_INTEL_TECH
THREAT_SENIOR_TECH = THREAT_TECH + ('threat_confirm_applicability', 'threat_mark_not_affected',
                                    'threat_view_sensitive', 'threat_verify_controls', 'threat_resolve_findings',
                                    'threat_generate_reports', 'threat_confirm_ai')
THREAT_MANAGER = THREAT_SENIOR_TECH + ('threat_approve_exceptions', 'threat_accept_risk', 'threat_view_costs',
                                       'threat_publish_reports', 'threat_export', 'threat_view_global_dashboard',
                                       'threat_ai_generate', 'threat_manage_campaigns', 'threat_run_sync')
THREAT_READER = ('threat_view_scores', 'threat_view_details', 'threat_view_history', 'threat_view_global_dashboard',
                 'threat_view_intel')  # accounts 0081
THREAT_CUSTOMER = ('threat_view_scores', 'threat_view_history')

# Cryptographic Security (accounts 0088, Phase 158). Deleting data is held by no built-in role.
CRYPTO_ALL = tuple(k for k in ALL_KEYS if k.startswith('crypto_') and k != 'crypto_delete_data')
CRYPTO_TECH = (
    'crypto_view', 'crypto_view_executive', 'crypto_view_findings',
    'crypto_view_inventory', 'crypto_create_tickets',
)
CRYPTO_SENIOR_TECH = CRYPTO_TECH + (
    'crypto_view_sensitive', 'crypto_import', 'crypto_run_assessments',
    'crypto_manage_exceptions', 'crypto_generate_reports',
)
CRYPTO_MANAGER = CRYPTO_SENIOR_TECH + (
    'crypto_view_portfolio', 'crypto_schedule_assessments', 'crypto_export',
    'crypto_approve_exceptions', 'crypto_create_projects', 'crypto_create_quotes',
    'crypto_approve_remediation', 'crypto_view_costs', 'crypto_manage_costs',
    'crypto_schedule_reports', 'crypto_publish_reports',
)
CRYPTO_SECURITY_ADMIN = CRYPTO_MANAGER + (
    'crypto_manage_authorization', 'crypto_manage_integrations', 'crypto_manage_policies',
    'crypto_manage_standards', 'crypto_approve_standards', 'crypto_view_audit',
    'crypto_manage_retention', 'crypto_manage_ai', 'crypto_disable_module',
)
CRYPTO_READER = (
    'crypto_view', 'crypto_view_executive', 'crypto_view_findings',
    'crypto_view_inventory', 'crypto_view_portfolio', 'crypto_view_audit',
)
CRYPTO_BILLING = ('crypto_view', 'crypto_view_executive', 'crypto_view_costs', 'crypto_manage_costs')
CRYPTO_CUSTOMER = ('crypto_view_executive',)

_OWNER = {k: True for k in ALL_KEYS}
_OWNER.update(network_discovery_generate=False, vault_extension_use=False, vault_extension_offline_cache=False,
              portal_billing_contact=False, portal_contract_review=False, docs_view_internal=False,
              portal_contract_sign=False, office_edit_in_m365=False, portal_comanaged_it=False,
              manage_sso_settings=False, process_refunds=False, manage_payment_providers=False,
              view_app_connections=False, manage_app_connections=False,
              # Vault security (accounts 0081, 151.2): off on every role, Owner included;
              # superusers hold it, anyone else is granted it explicitly.
              vault_security_view=False, vault_security_admin=False,
              crypto_delete_data=False)

_ORG_ADMIN = _on(
    *VIEW_BASICS, 'org_invite_members', 'org_manage_members', 'org_manage_privileged', 'roles_manage',
    'org_manage_settings', 'manage_health_score_settings', 'integrations_view', 'integrations_configure', 'integrations_sync',
    'api_access', 'api_keys_manage', 'audit_view',
    'tickets_view', 'tickets_create', 'tickets_edit', 'tickets_assign', 'tickets_view_all', 'tickets_close',
    'tickets_view_internal', 'routing_manage_rules', 'routing_test', 'routing_override',
    'assets_view', 'assets_create', 'assets_edit', 'assets_delete',
    'docs_view', 'docs_create', 'docs_edit', 'docs_delete', 'docs_publish',
    'kb_edit_articles', 'kb_move_articles', 'kb_manage_categories', 'kb_publish_articles',
    'files_view', 'files_upload', 'files_delete',
    'monitoring_view', 'monitoring_create', 'monitoring_edit', 'monitoring_delete', 'monitoring_trigger',
    'security_alerts_view', 'security_alerts_manage_connections', 'security_alerts_acknowledge',
    'security_alerts_create_rules',
    'change_view', 'change_create', 'change_approve_cab', 'change_implement',
    'problem_view', 'problem_create', 'problem_assign', 'problem_resolve',
    'release_view', 'release_manage', 'release_freeze', 'catalog_propose_change', 'catalog_approve_change',
    'procurement_view', 'procurement_create_pr', 'procurement_approve_pr',
    'reports_view_sla', 'reports_view_capacity', 'reports_manage_dashboards',
    'resourcing_view_team', 'resourcing_approve_leave', 'resourcing_manage_holidays',
    'crm_view', 'quotes_view', 'contracts_view',
    'psa_ai_view', 'psa_ai_request_triage', 'psa_ai_admin',
    'reports_export', 'vehicles_view', 'vehicles_manage', 'scheduling_manage_wallboard',
    'psa_manage_workflow_rules', 'timesheets_approve', 'resourcing_view_payroll',
    'integrations_view_synced_psa', 'view_backup_status', 'manage_backup_integrations', 'manage_licensing', 'manage_customer_onboarding',
    'compliance_evidence',  # accounts 0079 (117.43)
    *THREAT_ALL,  # accounts 0080 (Phase 118)
    *CRYPTO_ALL,  # accounts 0088 (Phase 158)
    'approve_backup_restore',  # accounts 0087 (74.11)
)

_SERVICE_MANAGER = _on(
    *VIEW_BASICS, 'tickets_view', 'tickets_create', 'tickets_edit', 'tickets_assign', 'tickets_view_all',
    'tickets_close', 'tickets_view_internal', 'outsourcing_share_tickets',
    'routing_manage_rules', 'routing_test', 'routing_override',
    'change_view', 'change_create', 'change_approve_cab', 'change_implement',
    'problem_view', 'problem_create', 'problem_assign', 'problem_resolve',
    'release_view', 'release_manage', 'release_freeze', 'catalog_propose_change', 'catalog_approve_change',
    'assets_view', 'assets_create', 'assets_edit', 'docs_view', 'docs_create', 'docs_edit', 'docs_publish',
    'kb_edit_articles', 'kb_move_articles', 'kb_publish_articles', 'files_view', 'files_upload',
    'monitoring_view', 'monitoring_create', 'monitoring_edit', 'monitoring_trigger', 'integrations_view',
    'security_alerts_view', 'security_alerts_acknowledge',
    'reports_view_sla', 'reports_view_capacity', 'reports_manage_dashboards',
    'resourcing_view_team', 'resourcing_approve_leave',
    'procurement_view', 'procurement_create_pr', 'procurement_approve_pr',
    'psa_ai_view', 'psa_ai_request_triage', 'psa_ai_send_low_risk', 'psa_ai_apply_low_risk',
    'psa_ai_approve_reply', 'psa_ai_approve_action',
    'reports_export', 'vehicles_view', 'vehicles_manage', 'scheduling_manage_wallboard',
    'psa_manage_workflow_rules', 'timesheets_approve', 'view_backup_status',
    'compliance_evidence',  # accounts 0079 (117.43)
    *THREAT_MANAGER,  # accounts 0080 (Phase 118)
    *CRYPTO_MANAGER,  # accounts 0088 (Phase 158)
)

_SALES_REP = _on(
    *VIEW_BASICS, 'crm_view', 'crm_create_lead', 'crm_manage_pipeline',
    'quotes_view', 'quotes_edit', 'contracts_view', 'contracts_view_pricing', 'contracts_edit_draft',
    'contracts_submit_approval', 'tickets_view', 'tickets_create', 'files_view', 'files_upload',
    'compliance_evidence',  # accounts 0079 (117.43): every MSP role reached evidence packs before
)

_SALES_MANAGER = dict(_SALES_REP, **_on(
    'crm_manage_campaigns', 'crm_view_forecast', 'quotes_send', 'quotes_approve_discount',
    'contracts_download_signed', 'reports_manage_dashboards', 'crm_approve_commissions', 'reports_export',
    'pricing_approve_discounts',  # v2 (accounts 0056)
))

_BILLING = _on(
    *CRYPTO_BILLING,  # accounts 0088 (Phase 158)
    *VIEW_BASICS, 'billing_view_invoices', 'billing_send_invoices', 'billing_record_payments',
    'billing_view_aging', 'reports_view_financial', 'view_profitability', 'reports_manage_scheduled',
    'procurement_view', 'quotes_view', 'contracts_view', 'contracts_view_pricing', 'contracts_download_signed',
    'tickets_view', 'files_view', 'billing_approve_invoices', 'billing_issue_credit', 'billing_manage_charges',
    'reports_export', 'resourcing_view_payroll',
    # v2 (accounts 0055): sales tax.
    'manage_tax_settings',
    # v3 (accounts 0056): pricing.
    'pricing_manage_price_books', 'pricing_manage_service_plans', 'pricing_view_internal_cost_rates',
    'pricing_manage_labor_rate_cards', 'pricing_approve_discounts',
    # v5 (accounts 0059): pricing advisor.
    'act_on_pricing_recommendations',
    'compliance_evidence',  # accounts 0079 (117.43)
)

_AUDITOR = _on(
    *VIEW_BASICS, 'audit_view', 'tickets_view', 'tickets_view_all', 'tickets_view_internal',
    'assets_view', 'docs_view', 'monitoring_view', 'integrations_view', 'security_alerts_view',
    'change_view', 'problem_view', 'release_view', 'procurement_view', 'crm_view', 'quotes_view',
    'contracts_view', 'reports_view_sla', 'reports_view_capacity', 'vehicles_view',
    'view_backup_status', 'compliance_evidence',
    *THREAT_READER,  # accounts 0080 (Phase 118)
    *CRYPTO_READER,  # accounts 0088 (Phase 158)
)


def _rmm_flags():
    from .rmm_role_templates import BUILTIN_RMM_TEMPLATES
    return {tier: (name, flags) for name, tier, _d, flags in BUILTIN_RMM_TEMPLATES}


def _tech(tier):
    """(the RMM template name the role was adopted from, flags)."""
    name, flags = _rmm_flags()[tier]
    extra = dict(tickets_view_internal=True, vehicles_view=True, view_backup_status=True,
                 compliance_evidence=True)  # accounts 0079 (117.43)
    if tier != 'l1':
        extra['reports_export'] = True
    # accounts 0080 (Phase 118): technicians view and work assessments.
    extra.update({k: True for k in (THREAT_TECH if tier == 'l1' else THREAT_SENIOR_TECH)})
    # accounts 0088 (Phase 158)
    extra.update({k: True for k in (CRYPTO_TECH if tier == 'l1' else CRYPTO_SENIOR_TECH)})
    return name, dict(flags, **extra)


# --- customer -------------------------------------------------------------------

_CUSTOMER_USER = _on('tickets_view', 'tickets_create', 'tickets_edit', 'kb_view_articles', 'docs_view',
                     'files_view', 'portal_tickets_create', 'portal_tickets_reply')
_CUSTOMER_READONLY = _on('tickets_view', 'kb_view_articles', 'docs_view', 'files_view')
_CUSTOMER_MANAGER = dict(_CUSTOMER_USER, **_on(
    'tickets_close', 'portal_tickets_view_org', 'assets_view', 'reports_view_dashboards', 'change_view',
    'release_view', 'org_view_members', 'portal_approve_requests', 'portal_agreements_view_org'))
_CUSTOMER_ADMIN = dict(_CUSTOMER_MANAGER, **_on(
    'org_invite_members', 'org_manage_members', 'files_upload', 'procurement_view',
    'compliance_evidence',  # accounts 0079 (117.43)
    *THREAT_CUSTOMER,  # accounts 0080 (Phase 118)
    *CRYPTO_CUSTOMER))  # accounts 0088 (Phase 158)


# --- security operations (accounts 0064) ----------------------------------------

_SECURITY_ANALYST = _on(
    *VIEW_BASICS, 'security_alerts_view', 'security_alerts_acknowledge', 'events_view', 'events_link',
    'tickets_view', 'tickets_create', 'tickets_edit', 'tickets_view_internal',
    'assets_view', 'docs_view', 'files_view', 'monitoring_view', 'integrations_view', 'view_backup_status',
    'compliance_evidence',  # accounts 0079 (117.43)
    *THREAT_SENIOR_TECH, 'threat_view_global_dashboard',  # accounts 0080 (Phase 118)
    'threat_run_sync',  # accounts 0081 (Phase 119)
    *CRYPTO_SENIOR_TECH, 'crypto_view_portfolio',  # accounts 0088 (Phase 158)
)
_SECURITY_ADMIN = dict(_SECURITY_ANALYST, **_on(
    'security_alerts_manage_connections', 'security_alerts_create_rules', 'events_manage_ingestion',
    'monitoring_create', 'monitoring_edit', 'monitoring_trigger', 'audit_view', 'reports_export',
    # accounts 0080 (Phase 118): the security administrator runs the module.
    *THREAT_MANAGER, 'threat_manage_scoring', 'threat_manage_templates', 'threat_manage_integrations',
    'threat_manage_notifications', 'threat_approve_ai_adjustments',
    'threat_manage_intel_sources', 'threat_manage_catalog',  # accounts 0081 (Phase 119)
    *CRYPTO_SECURITY_ADMIN,  # accounts 0088 (Phase 158)
))

# The event layer permissions follow the security alert ones in every
# built-in role (view -> view, acknowledge -> link, connections -> ingestion).
_EVENT_FLAGS = (('events_view', 'security_alerts_view'), ('events_link', 'security_alerts_acknowledge'),
                ('events_manage_ingestion', 'security_alerts_manage_connections'))


def _with_events(flags):
    out = dict(flags)
    for new, old in _EVENT_FLAGS:
        if out.get(old):
            out[new] = True
    return out


def definitions() -> List[RoleDef]:
    defs = _definitions()
    for d in defs:
        d.flags = _with_events(d.flags)
    return defs


def _definitions() -> List[RoleDef]:
    l1_name, l1 = _tech('l1')
    l2_name, l2 = _tech('l2')
    l3_name, l3 = _tech('l3')
    return [
        RoleDef('org_owner', 'Owner', 'internal',
                'Organization owner: full business administration, users and administrators, billing, '
                'security policy and ownership transfer. Not a platform superuser.',
                _OWNER, version=15, adopt=('Owner',), spec_name='Organization Owner'),
        RoleDef('org_admin', 'Organization Administrator', 'internal',
                'Manages users, roles, configuration and authorized integrations. No ownership transfer or '
                'owner-only operations; stored secrets need explicit vault permissions.', _ORG_ADMIN, version=11),
        RoleDef('service_manager', 'Manager', 'internal',
                'Service operations: queues, assignment, escalation, change / problem / release and service '
                'reports for authorized clients. No billing administration, secrets or security settings.',
                _SERVICE_MANAGER, version=7, spec_name='Service Manager', former_names=('Service Manager',)),
        RoleDef('tech_l1', 'L1 Tech', 'internal',
                'Level 1 Technician: assigned tickets and authorized client records, approved documentation '
                'and basic asset information. No stored passwords, remote shell, scripts, exports, '
                'integrations, user administration or destructive operations.',
                l1, adopt=(l1_name,), rmm_tier='l1', spec_name='Level 1 Technician', version=7,
                former_names=(l1_name,)),
        RoleDef('tech_l2', 'L2 Tech', 'internal',
                'Level 2 Technician: Level 1 plus troubleshooting and asset-management actions. Remote '
                'access and credentials stay separate permissions.',
                l2, adopt=(l2_name,), rmm_tier='l2', spec_name='Level 2 Technician', version=7,
                former_names=(l2_name,)),
        RoleDef('tech_l3', 'L3 Tech', 'internal',
                'Level 3 Technician: advanced technical work for authorized clients. Scripts, remote shell, '
                'credentials and destructive actions stay explicit permissions; no organization '
                'administration.',
                l3, adopt=(l3_name,), rmm_tier='l3', spec_name='Level 3 Technician', version=7,
                former_names=(l3_name,)),
        RoleDef('security_analyst', 'Security Analyst', 'internal',
                'Triage of security alerts and the shared event list for authorized clients: acknowledge, '
                'link tickets and incidents, open tickets. No vendor connections, rules, ingestion settings, '
                'credentials or remote tools.', _SECURITY_ANALYST, version=5),
        RoleDef('security_admin', 'Security Administrator', 'internal',
                'Security Analyst plus vendor connections, SIEM endpoints, auto-ticket rules, event ingestion '
                'and retention, and the audit log. No billing, user administration or stored secrets.',
                _SECURITY_ADMIN, version=5),
        RoleDef('sales_rep', 'Sales', 'internal',
                'Leads, opportunities, quotes and contract drafts. No technical credentials, remote access, '
                'internal technical notes or security administration; sending contracts, approving '
                'discounts and countersigning are separate.', _SALES_REP, version=2, spec_name='Sales Representative',
                former_names=('Sales Representative',)),
        RoleDef('sales_manager', 'Sales Manager', 'internal',
                "The sales team's pipeline, quotes, pricing exceptions and forecast. Approving or sending "
                'contracts only when explicitly added.', _SALES_MANAGER, version=3),
        RoleDef('billing_finance', 'Billing / Finance', 'internal',
                'Billing records, invoices, payment status and financial reports; reads commercial '
                'agreements and configures sales tax. No credentials, remote tools or security settings.',
                _BILLING, version=7),
        RoleDef('auditor', 'Auditor', 'internal',
                'Reads authorized records, reports and the audit log. No editing or operational actions; '
                'secret reveal, file downloads and exports stay separate.', _AUDITOR, version=7,
                spec_name='Internal Read-Only / Auditor', former_names=('Internal Read-Only / Auditor',)),
        RoleDef('customer_admin', 'Customer Administrator', 'customer',
                "Manages the customer's portal users and contacts with approved customer roles; sees the "
                "organization's tickets and customer-visible documents and assets. Not a contract signer "
                'unless the Authorized Contract Signer role is added.', _CUSTOMER_ADMIN, version=4),
        RoleDef('customer_manager', 'Customer Manager', 'customer',
                "Views and coordinates the organization's tickets, submits requests, sees customer-visible "
                'reports and documents. No user administration.', _CUSTOMER_MANAGER),
        RoleDef('customer_user', 'Customer Standard User', 'customer',
                'Creates tickets and follows their own; sees what is shared with them. Not coworkers\' '
                'tickets, contracts or invoices.', _CUSTOMER_USER),
        RoleDef('customer_readonly', 'Customer Read-Only', 'customer',
                'Views specifically shared customer-facing information. No creating, editing, approvals or '
                'administration.', _CUSTOMER_READONLY),
        RoleDef('customer_billing_contact', 'Billing Contact', 'customer',
                'Add-on customer role: invoices and billing notices.', _on('portal_billing_contact')),
        RoleDef('customer_contract_reviewer', 'Contract Reviewer', 'customer',
                'Add-on customer role: reads contracts sent to the customer.',
                _on('portal_contract_review', 'portal_agreements_view_org')),
        RoleDef('customer_contract_signer', 'Authorized Contract Signer', 'customer',
                'Add-on customer role: signs contracts for the customer.',
                _on('portal_contract_sign', 'portal_contract_review', 'portal_agreements_view_org')),
        RoleDef('customer_request_approver', 'Request Approver', 'customer',
                'Add-on customer role: approves eligible service requests.', _on('portal_approve_requests')),
        # Portal permissions program (accounts.portal_access): explicit grants
        # for what the simple roles no longer imply.
        RoleDef('customer_ticket_contributor', 'Ticket Contributor', 'customer',
                'Add-on customer role: files tickets and service requests and replies to the tickets the '
                'person can see. Sees only their own tickets unless Organization Ticket Viewer is added.',
                _on('portal_tickets_create', 'portal_tickets_reply')),
        RoleDef('customer_org_ticket_viewer', 'Organization Ticket Viewer', 'customer',
                "Add-on customer role: sees every ticket shared with the customer, not only the person's own.",
                _on('portal_tickets_view_org')),
        RoleDef('customer_named_approver', 'Named Approver', 'customer',
                'Add-on customer role: approves the request types that name this person as an approver. '
                'Not a default approver for request types without named approvers (Request Approver is).',
                _on('portal_approve_requests')),
        # 77.10: co-managed IT staff of a customer (accounts 0086). Effective
        # only while co-managed access is on for the customer.
        RoleDef('customer_comanaged_it', 'Co-managed IT', 'customer',
                "Add-on customer role for the customer's own IT staff: works the organization's tickets "
                '(file, reply; never internal notes) and, while the MSP has co-managed access on for the '
                "customer, its assets and documentation in the portal. No billing, other customers or MSP "
                'settings; credentials only through the vault sharing rules and approvals.',
                _on('portal_comanaged_it', 'portal_tickets_view_org', 'portal_tickets_create',
                    'portal_tickets_reply')),
        RoleDef('customer_agreement_evidence_viewer', 'Agreement Evidence Viewer', 'customer',
                "Add-on customer role: sees coworkers' agreement signatures and downloads their evidence "
                '(signature, e-mail, IP address, browser).', _on('portal_agreements_view_org')),
    ]


def as_frozen() -> List[dict]:
    """Plain-data copy of `definitions()` (what migrations freeze)."""
    out = []
    for d in definitions():
        out.append({'key': d.key, 'name': d.name, 'audience': d.audience, 'description': d.description,
                    'flags': {k: True for k, v in sorted(d.flags.items()) if v}, 'version': d.version,
                    'adopt': list(d.adopt), 'rmm_tier': d.rmm_tier, 'former_names': list(d.former_names)})
    return out


def _field_names(RoleTemplate):
    from django.db import models
    skip = {'is_system_template', 'is_archived'}
    return [f.name for f in RoleTemplate._meta.get_fields()
            if isinstance(f, models.BooleanField) and f.name not in skip]


def _values(row, names):
    return {n: bool(getattr(row, n)) for n in names}


def seed_builtin_roles(RoleTemplate, defs=None, RoleReviewItem=None, source='seed', new_flag_keys=NEW_FLAG_KEYS):
    """Create / adopt / upgrade the built-in roles. Works on the live model
    and on a migration's historical model (pass `defs` as frozen dicts).

    Returns {'created': [...], 'adopted': [...], 'upgraded': [...],
             'kept_customized': [...], 'unchanged': [...], 'skipped': [...], 'renamed': [...]}.
    """
    if RoleReviewItem is None:
        try:
            from .models import RoleReviewItem as RoleReviewItem  # noqa: N806
        except Exception:  # pragma: no cover
            RoleReviewItem = None
    if defs is None:
        defs = as_frozen()
    names = _field_names(RoleTemplate)
    summary = {k: [] for k in ('created', 'adopted', 'upgraded', 'kept_customized', 'unchanged', 'skipped',
                               'renamed')}

    def review(reason, row, detail):
        if RoleReviewItem is None:
            return
        RoleReviewItem.objects.get_or_create(reason=reason, role_template=row, status='open',
                                             defaults={'detail': detail, 'source': source})

    for d in defs:
        flags = {f: False for f in names}
        flags.update({k: bool(v) for k, v in d['flags'].items() if k in flags})
        tier = d.get('rmm_tier', '') or ''
        row = RoleTemplate.objects.filter(seed_key=d['key'], organization__isnull=True).first()
        if row is None:
            adopt = None
            for adopt_name in d.get('adopt') or ():
                adopt = RoleTemplate.objects.filter(name=adopt_name, organization__isnull=True,
                                                    seed_key='').first()
                if adopt is not None:
                    break
            if adopt is not None:
                # Adoption only adds: a permission the existing role already
                # holds (accounts 0046 preserved it) is never taken away.
                for k in new_flag_keys:
                    if k in flags:
                        setattr(adopt, k, bool(flags[k]) or bool(getattr(adopt, k)))
                adopt.seed_key = d['key']
                adopt.seed_version = d['version']
                if adopt.audience == 'any':
                    adopt.audience = d['audience']
                adopt.seed_checksum = checksum(_values(adopt, names), adopt.rmm_tier)
                adopt.save()
                summary['adopted'].append(adopt.name)
                continue
            if RoleTemplate.objects.filter(name=d['name'], organization__isnull=True).exists():
                clash = RoleTemplate.objects.filter(name=d['name'], organization__isnull=True).first()
                summary['skipped'].append(d['name'])
                review('other', clash, f"A role named '{d['name']}' already exists, so the built-in "
                                       f"'{d['key']}' role was not created. Rename one of them and reseed.")
                continue
            row = RoleTemplate.objects.create(
                name=d['name'], organization=None, is_system_template=True, description=d['description'],
                audience=d['audience'], rmm_tier=tier, seed_key=d['key'], seed_version=d['version'],
                seed_checksum=checksum(flags, tier), **flags)
            summary['created'].append(row.name)
            continue
        if row.seed_version >= d['version']:
            summary['unchanged'].append(row.name)
            continue
        if checksum(_values(row, names), row.rmm_tier) == row.seed_checksum:
            for k, v in flags.items():
                setattr(row, k, v)
            row.description = d['description']
            row.seed_version = d['version']
            row.seed_checksum = checksum(flags, row.rmm_tier)
            row.save()
            summary['upgraded'].append(row.name)
        else:
            summary['kept_customized'].append(row.name)
            review('builtin_customized', row,
                   f"'{row.name}' was customized, so version {d['version']} of the built-in definition was "
                   'not applied. Compare it with the built-in and update it by hand if wanted.')
    summary['renamed'] = rename_builtin_roles(RoleTemplate, defs, review=review)
    return summary


def rename_builtin_roles(RoleTemplate, defs=None, review=None):
    """Give built-in roles their current display name. Only a role whose name
    is still one of its earlier built-in names is renamed (a name an
    administrator changed is kept), and never onto a name another role of
    the install already uses. Display only: permissions, seed version and
    checksum are untouched. Returns ['old -> new', ...]."""
    if defs is None:
        defs = as_frozen()
    done = []
    for d in defs:
        former = tuple(d.get('former_names') or ())
        if not former:
            continue
        row = RoleTemplate.objects.filter(seed_key=d['key'], organization__isnull=True).first()
        if row is None or row.name == d['name'] or row.name not in former:
            continue
        if RoleTemplate.objects.filter(name=d['name'], organization__isnull=True).exclude(pk=row.pk).exists():
            if review is not None:
                review('other', row, f"The built-in role '{row.name}' is now called '{d['name']}', but another "
                                     'role already uses that name, so it was not renamed.')
            continue
        old = row.name
        row.name = d['name']
        row.save(update_fields=['name', 'updated_at'])
        done.append(f'{old} -> {d["name"]}')
    return done
