"""Role permissions of Cryptographic Security (Phase 158, accounts 0088): the
fields of RoleTemplate and what the simple roles hold. Labels and rules are in
accounts.permission_registry."""
from django.db import models

# Cryptographic Security (Phase 158, accounts 0088). Simple roles: Owner / Admin manage, writers read
# and work; the rest is an explicit grant. Customer users are limited by crypto_security.access.
CRYPTO_WORK_KEYS = (
    'crypto_view', 'crypto_view_executive', 'crypto_view_findings',
    'crypto_view_inventory', 'crypto_import', 'crypto_manage_exceptions',
    'crypto_create_tickets',
)
CRYPTO_MANAGE_KEYS = (
    'crypto_view_sensitive', 'crypto_view_portfolio', 'crypto_manage_authorization',
    'crypto_manage_integrations', 'crypto_manage_policies', 'crypto_manage_standards',
    'crypto_approve_standards', 'crypto_run_assessments', 'crypto_schedule_assessments',
    'crypto_export', 'crypto_approve_exceptions', 'crypto_create_projects',
    'crypto_create_quotes', 'crypto_approve_remediation', 'crypto_view_costs',
    'crypto_manage_costs', 'crypto_generate_reports', 'crypto_schedule_reports',
    'crypto_publish_reports', 'crypto_view_audit', 'crypto_manage_retention',
)
CRYPTO_EXPLICIT_ONLY_KEYS = ('crypto_delete_data', 'crypto_manage_ai', 'crypto_disable_module')


def crypto_legacy_flags(owner, admin, writer):
    manage = bool(owner or admin)
    return {**{k: bool(manage or writer) for k in CRYPTO_WORK_KEYS}, **{k: manage for k in CRYPTO_MANAGE_KEYS},
            **dict.fromkeys(CRYPTO_EXPLICIT_ONLY_KEYS, False)}


class CryptoPermissions(models.Model):
    crypto_view = models.BooleanField(default=False)
    crypto_view_executive = models.BooleanField(default=False)
    crypto_view_findings = models.BooleanField(default=False)
    crypto_view_inventory = models.BooleanField(default=False)
    crypto_view_sensitive = models.BooleanField(default=False)
    crypto_view_portfolio = models.BooleanField(default=False)
    crypto_manage_authorization = models.BooleanField(default=False)
    crypto_manage_integrations = models.BooleanField(default=False)
    crypto_manage_policies = models.BooleanField(default=False)
    crypto_manage_standards = models.BooleanField(default=False)
    crypto_approve_standards = models.BooleanField(default=False)
    crypto_run_assessments = models.BooleanField(default=False)
    crypto_schedule_assessments = models.BooleanField(default=False)
    crypto_import = models.BooleanField(default=False)
    crypto_export = models.BooleanField(default=False)
    crypto_manage_exceptions = models.BooleanField(default=False)
    crypto_approve_exceptions = models.BooleanField(default=False)
    crypto_create_tickets = models.BooleanField(default=False)
    crypto_create_projects = models.BooleanField(default=False)
    crypto_create_quotes = models.BooleanField(default=False)
    crypto_approve_remediation = models.BooleanField(default=False)
    crypto_view_costs = models.BooleanField(default=False)
    crypto_manage_costs = models.BooleanField(default=False)
    crypto_generate_reports = models.BooleanField(default=False)
    crypto_schedule_reports = models.BooleanField(default=False)
    crypto_publish_reports = models.BooleanField(default=False)
    crypto_view_audit = models.BooleanField(default=False)
    crypto_manage_retention = models.BooleanField(default=False)
    crypto_delete_data = models.BooleanField(default=False)
    crypto_manage_ai = models.BooleanField(default=False)
    crypto_disable_module = models.BooleanField(default=False)

    class Meta:
        abstract = True
