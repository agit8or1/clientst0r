"""Roadmap 117.99: the remaining CSV / file exports write their audit entry
before the file leaves (audit.guard.audited_export), and are refused with the
117.10 503 and no file when the audit log is unavailable.

ExportInventoryTests walks every URL route: a view whose own code builds a
CSV, ZIP or attachment response must be wrapped in audited_export (or write
its own required entry), or be listed in DOWNLOADS_NOT_EXPORTS with the reason
it is a download of one stored record rather than an export."""
import inspect
import re

from django.test import SimpleTestCase
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from audit.models import AuditLog
from audit.tests_audit_first_web import _Base, _broken_audit

# Views that hand out one stored file or one record's printable document (a
# read, like opening the record), not a data export. Key: module.function.
DOWNLOADS_NOT_EXPORTS = {
    'assets.views.network_scan.network_scanner_download': 'the scanner script shipped with the app, no customer data',
    'core.views.mobile.download_mobile_app': 'the mobile app package, no customer data',
    'core.views.mobile.download_browser_extension': 'the browser extension package, no customer data',
    'core.guides_views.guide_asset': 'documentation images shipped with the app',
    'network_discovery.views.download_script': 'the discovery script with a one-time token, no customer data',
    'customer360.views_governance.import_template': 'an empty import template (column headings only)',
    'contracts.views.contract_preview_pdf': 'one contract, shown to staff who may open it',
    'contracts.views.version_evidence': 'one contract version\'s signing evidence',
    'contracts.views.attachment_download': 'one stored contract attachment',
    'crypto_security.views_import.template': 'the empty import file, no customer data',
    'crm.views_assessment.evidence_download': 'one evidence file attached to one assessment answer',
    'crm.views_assessment.assessment_summary_pdf': 'one assessment\'s customer summary printed to PDF',
    'office.views.download': 'one stored office document (the file itself)',
    'office.views.export_pdf': 'one office document printed to PDF',
    'office.views_managed.managed_diagnostics': 'office server diagnostics for superusers, no customer data',
    'payments.portal_views.receipt': 'one payment receipt shown to the payer',
    'portal.views.invoice_public_pdf': 'one invoice behind its signed public link',
    'psa.views.documents.quote_pdf': 'one quote document',
    'psa.views.documents.invoice_pdf': 'one invoice document',
    'psa.views.procurement.po_pdf': 'one purchase order document',
    'vehicles.views.inventory_qr_image': 'a QR code image',
    'vehicles.views.shop_inventory_qr_image': 'a QR code image',
    'vehicles.views.receipt_qr_image': 'a QR code image',
    'audit.views.audit_log_list': 'audit log export: require_audit before the file (117.10)',
}

FILE_RESPONSE = re.compile(
    r"text/csv|application/zip|as_attachment|FileResponse|['\"]attachment;|"
    r"Content-Disposition'\]\s*=\s*f?['\"]attachment|content_disposition_header\(True")


def _walk(patterns, prefix=''):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _walk(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), p.callback


def _layers(view):
    seen = []
    while view is not None and view not in seen:
        seen.append(view)
        view = getattr(view, '__wrapped__', None)
    return seen


def _is_audited(view):
    return any(getattr(layer, 'audited_export', None) or getattr(layer, 'audited_change', None)
               for layer in _layers(view))


def _source(func):
    try:
        return inspect.getsource(func)
    except (OSError, TypeError):
        return ''


class ExportInventoryTests(SimpleTestCase):
    def test_every_routed_file_export_is_audited_first(self):
        missing = []
        for route, callback in _walk(get_resolver().url_patterns):
            inner = _layers(callback)[-1]
            if getattr(inner, 'view_class', None) is not None:
                continue  # class-based views: DRF / API, covered by 117.10
            module = getattr(inner, '__module__', '') or ''
            if module.startswith(('django.', 'rest_framework', 'drf_', 'debug_toolbar')):
                continue
            key = f'{module}.{getattr(inner, "__name__", "")}'
            if key in DOWNLOADS_NOT_EXPORTS or _is_audited(callback):
                continue
            if FILE_RESPONSE.search(_source(inner)):
                missing.append(f'{route} -> {key}')
        self.assertEqual(sorted(set(missing)), [], 'File exports without audited_export (117.99); wrap them '
                         'in audit.guard.audited_export or list a single-record download in '
                         'DOWNLOADS_NOT_EXPORTS with the reason')

    def test_allowlist_names_routed_views(self):
        routed = {f'{_layers(cb)[-1].__module__}.{getattr(_layers(cb)[-1], "__name__", "")}'
                  for _route, cb in _walk(get_resolver().url_patterns)}
        self.assertEqual([k for k in DOWNLOADS_NOT_EXPORTS if k not in routed], [])

    def test_named_exports_are_wrapped(self):
        """The exports 117.99 names, including those whose file is built in a helper
        the source scan cannot see."""
        from api_access import views as api_access_views
        from compliance import views as compliance_views
        from connect import views_ui as connect_views
        from core import dashboard_views
        from customer360 import views as c360_views
        from docs import views as docs_views
        from executive import views as executive_views
        from hardware import views_tools as hardware_views
        from imports import rehearsal_views
        from licensing import views as licensing_views
        from mdm import views as mdm_views
        from psa import billing_integrity_views, field_mode, request_builder_views
        from psa import views as psa_views
        from pulse import views as pulse_views
        views = [
            api_access_views.export_rules, compliance_views.evidence_pack, connect_views.diagnostics_export,
            dashboard_views.kpi_records, c360_views.export_records, docs_views.document_export,
            docs_views.global_kb_export, docs_views.document_export_bulk, executive_views.records,
            hardware_views.export_csv, hardware_views.rack_export, hardware_views.diagram_export,
            hardware_views.labels_pdf, rehearsal_views.rehearsal_report, rehearsal_views.inventory_export,
            rehearsal_views.rehearsal_verify, licensing_views.export_csv, mdm_views.device_list, mdm_views.report,
            billing_integrity_views.billing_integrity, field_mode.mileage_report,
            request_builder_views.request_type_report, psa_views.timesheet_payroll_export,
            psa_views.quote_signature_evidence, pulse_views.check_export, pulse_views.send_export,
        ]
        for view in views:
            self.assertTrue(any(getattr(layer, 'audited_export', None) for layer in _layers(view)),
                            f'{view.__module__}.{view.__name__} is not wrapped in audited_export')


class ExportsAuditedFirstTests(_Base):
    def test_license_csv_written_with_entry_first(self):
        r = self.c.get(reverse('licensing:export_csv'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
        entry = AuditLog.objects.filter(action='export', extra_data__operation='license_export').latest('id')
        self.assertEqual(entry.user, self.user)
        self.assertTrue(entry.extra_data.get('correlation_id'))
        self.assertEqual(entry.extra_data['filename'], 'licenses.csv')

    def test_license_csv_refused_without_audit(self):
        with _broken_audit():
            r = self.c.get(reverse('licensing:export_csv'))
        self.assertRefused(r)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))
        self.assertNotEqual(r['Content-Type'].split(';')[0], 'text/csv')

    def test_hardware_csv_refused_without_audit(self):
        with _broken_audit():
            r = self.c.get(reverse('hardware:export_csv', args=['devices']))
        self.assertRefused(r)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_hardware_csv_audited(self):
        r = self.c.get(reverse('hardware:export_csv', args=['devices']))
        self.assertEqual(r.status_code, 200)
        entry = AuditLog.objects.filter(action='export', extra_data__operation='hardware_export').latest('id')
        self.assertEqual(entry.organization, self.org)

    def test_view_with_its_own_entry_gets_no_duplicate(self):
        r = self.c.get(reverse('customer360:export', args=[self.org.pk]))
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertTrue(AuditLog.objects.filter(action='export', organization=self.org).exists())
        self.assertFalse(AuditLog.objects.filter(extra_data__operation='customer360_export').exists(),
                         'own_entry: the generic entry is added only when the view wrote none')

    def test_view_with_its_own_entry_refused_without_audit(self):
        with _broken_audit():
            r = self.c.get(reverse('customer360:export', args=[self.org.pk]))
        self.assertRefused(r)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_api_access_rules_export_refused_without_audit(self):
        with _broken_audit():
            r = self.c.get(reverse('api_access:export'))
        self.assertRefused(r)

    def test_page_without_file_is_not_an_export(self):
        r = self.c.get(reverse('licensing:export_csv').replace('export.csv', ''))
        self.assertFalse(AuditLog.objects.filter(action='export').exists())
        self.assertIn(r.status_code, (200, 302, 403, 404))


class OtherSensitivePathsWrappedTests(SimpleTestCase):
    """117.99: LDAP / OIDC mapping pages, e-mail ingestion and SIEM webhook
    settings, Microsoft 365 document connect and accounting OAuth connect run as
    audited changes; e-mail ingestion mailboxes and SIEM endpoints are recorded
    by the integration settings hooks."""

    def test_views_are_audited_changes(self):
        from accounts import ldap_mapping_views
        from integrations import views as integration_views
        from integrations.m365docs import views as m365docs_views
        from oidc_sso import admin_views as oidc_admin
        from psa import views as psa_views
        from security_alerts import views as sa_views
        for view in (ldap_mapping_views.mapping_list, ldap_mapping_views.mapping_delete,
                     oidc_admin.settings_index, oidc_admin.provider_detail, psa_views.email_config_form,
                     sa_views.siem_endpoint_form, m365docs_views.callback, m365docs_views.disconnect,
                     integration_views.accounting_oauth_callback):
            self.assertTrue(any(getattr(layer, 'audited_change', None) for layer in _layers(view)),
                            f'{view.__module__}.{view.__name__}')

    def test_mailbox_and_siem_settings_are_recorded(self):
        from integrations.settings_audit import CONNECTION_MODELS
        self.assertIn(('psa', 'EmailIngestionConfig'), CONNECTION_MODELS)
        self.assertIn(('security_alerts', 'SIEMWebhookEndpoint'), CONNECTION_MODELS)


class OtherSensitivePathsAuditedFirstTests(_Base):
    def _mapping_post(self):
        from accounts.models import RoleTemplate
        role = RoleTemplate.objects.create(name='af ldap role', organization=self.org)
        return self.c.post(reverse('accounts:ldap_group_mappings'), {
            'group_dn': 'CN=AF Users,OU=Groups,DC=example,DC=com', 'organization': str(self.org.pk),
            'role_template': str(role.pk)})

    def test_ldap_mapping_refused_without_audit(self):
        from accounts.models import LDAPGroupMapping
        with _broken_audit():
            r = self._mapping_post()
        self.assertRefused(r)
        self.assertFalse(LDAPGroupMapping.objects.exists())

    def test_ldap_mapping_written_with_entry(self):
        from accounts.models import LDAPGroupMapping
        r = self._mapping_post()
        self.assertEqual(r.status_code, 302)
        mapping = LDAPGroupMapping.objects.get()
        self.assertTrue(AuditLog.objects.filter(object_id=mapping.pk, action='create').exists())

    def test_connect_pairing_step_audited_first(self):
        from django.test import RequestFactory

        from connect.views_ui import _audit_first
        req = RequestFactory().post('/connect/')
        req.user = self.user
        with _broken_audit():
            r = _audit_first(req, 'pairing invitation')
        self.assertEqual(r.status_code, 503)
        self.assertIsNone(_audit_first(req, 'pairing invitation'))
        entry = AuditLog.objects.filter(extra_data__operation='connect_pairing').latest('id')
        self.assertEqual(entry.extra_data['step'], 'pairing invitation')
