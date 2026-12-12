"""118.5 external exposure inventory: capture of every field group, linked
records, sensitive network detail, safeguards (unknown / N/A / verified
rules), pre-fill from monitors and documentation (stale and disconnected
cases), the exposure table (filter, sort), the audited CSV export, the
feature switch and customer isolation."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization
from customer360.models import CustomerDomain, CustomerHostname
from monitoring.models import WebsiteMonitor
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import inputs as te_inputs
from threat_exposure import prefill, recalc
from threat_exposure.models import ControlAssessment, ExternalService, ThreatExposureSettings
from threat_exposure.tests.test_foundation import make_tech, set_system
from threat_exposure.tests.test_profile import WAF, answer, lenient_thresholds

CERT = prefill.CERT_KEY
SUPPORT = prefill.SUPPORT_KEY


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='TX-A', slug='tx-a')
        self.b = Organization.objects.create(name='TX-B', slug='tx-b')
        self.su = User.objects.create_superuser('tx-su', 'su@example.invalid', 'pw')

    def url(self, name, org=None, **kw):
        return reverse(f'threat_exposure:{name}', kwargs=dict(org_id=(org or self.a).pk, **kw))

    def svc(self, org=None, **kw):
        kw.setdefault('name', 'Portal')
        kw.setdefault('app_type', 'employee_portal')
        return ExternalService.objects.create(organization=org or self.a, **kw)


class PrefillTests(_Base):
    def test_certificate_from_fresh_monitor_is_integration_observed(self):
        s = self.svc()
        m = WebsiteMonitor.objects.create(organization=self.a, name='Portal', url='https://portal.example.invalid',
                                          ssl_expires_at=timezone.now() + timedelta(days=60),
                                          last_checked_at=timezone.now() - timedelta(hours=2))
        s.website_monitors.add(m)
        self.assertEqual(prefill.prefill_service(s), [CERT])
        row = ControlAssessment.objects.get(external_service=s, control__key=CERT)
        self.assertEqual((row.state, row.provenance, row.source_connected), ('verified_effective',
                                                                            'integration_observed', True))
        self.assertEqual(row.provenance_sources[0]['type'], 'monitoring.WebsiteMonitor')

    def test_disabled_or_stale_monitor_never_counts_healthy(self):
        s = self.svc()
        m = WebsiteMonitor.objects.create(organization=self.a, name='Old', url='https://old.example.invalid',
                                          is_enabled=False, ssl_expires_at=timezone.now() + timedelta(days=60),
                                          last_checked_at=timezone.now() - timedelta(days=30))
        s.website_monitors.add(m)
        prefill.prefill_service(s)
        row = ControlAssessment.objects.get(external_service=s, control__key=CERT)
        self.assertIs(row.source_connected, False)
        self.assertEqual(row.display_state, 'stale')
        cr = [c for c in te_inputs.build_inputs(self.a).controls if c.control_id == CERT][0]
        self.assertIs(cr.source_connected, False)
        from threat_exposure.scoring import compute
        res = compute(te_inputs.build_inputs(self.a))
        node = [c for cat in res.categories for c in cat.controls if c.control_id == CERT][0]
        self.assertEqual(node.status, 'stale')

    def test_documented_expiry_and_eol(self):
        s = self.svc(support_status='supported', end_of_life=timezone.localdate() - timedelta(days=1))
        dom = CustomerDomain.objects.create(organization=self.a, name='example.invalid')
        h = CustomerHostname.objects.create(organization=self.a, fqdn='portal.example.invalid', domain=dom,
                                            tls_expires_on=timezone.localdate() - timedelta(days=3))
        s.hostnames.add(h)
        prefill.prefill_service(s)
        cert = ControlAssessment.objects.get(external_service=s, control__key=CERT)
        self.assertEqual((cert.state, cert.provenance, cert.evidence_source), ('failed', 'manual', 'document'))
        sup = ControlAssessment.objects.get(external_service=s, control__key=SUPPORT)
        self.assertEqual(sup.state, 'failed')
        self.assertIn('end of life', sup.evidence_summary)

    def test_nothing_known_stays_unknown_and_manual_answers_kept(self):
        s = self.svc()
        self.assertEqual(prefill.prefill_service(s), [])
        self.assertFalse(ControlAssessment.objects.filter(external_service=s).exists())
        answer(self.a, CERT, 'missing', s, provenance='manual')
        m = WebsiteMonitor.objects.create(organization=self.a, name='P', url='https://p.example.invalid',
                                          ssl_expires_at=timezone.now() + timedelta(days=60),
                                          last_checked_at=timezone.now())
        s.website_monitors.add(m)
        self.assertEqual(prefill.prefill_service(s), [])
        self.assertEqual(ControlAssessment.objects.get(external_service=s, control__key=CERT).state, 'missing')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ServicePageTests(_Base):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.su)

    def test_create_with_every_group_and_links(self):
        dom = CustomerDomain.objects.create(organization=self.a, name='acme.invalid')
        h = CustomerHostname.objects.create(organization=self.a, fqdn='app.acme.invalid', domain=dom)
        srv = Asset.objects.create(organization=self.a, name='WEB1', asset_type='server')
        fw = Asset.objects.create(organization=self.a, name='FW1', asset_type='firewall')
        data = {
            'name': 'Client portal', 'app_type': 'customer_portal', 'criticality': 'business_critical',
            'data_classifications': ['pii'], 'user_count': '300', 'exposure': 'internet_facing',
            'public_access_purpose': 'customer_facing', 'public_access_required': 'true',
            'public_access_reason': 'Customers sign in', 'private_alternative_available': 'false',
            'hosting_type': 'public_cloud', 'hosting_provider': 'Cloud Co', 'assets': [srv.pk],
            'support_status': 'supported', 'patch_responsibility': 'msp', 'backup_responsibility': 'msp',
            'security_responsibility': 'shared', 'domains': [dom.pk], 'hostnames': [h.pk],
            'required_countries': 'us', 'public_ips': '203.0.113.10', 'ports': 'tcp/443, 80',
            'firewall_asset': fw.pk, 'firewall_rules': 'allow 443', 'approved_source_networks': '198.51.100.0/24',
        }
        r = self.c.post(self.url('service_create'), data)
        s = ExternalService.objects.get(organization=self.a, name='Client portal')
        self.assertRedirects(r, self.url('service_safeguards', pk=s.pk), fetch_redirect_response=False)
        self.assertEqual(s.ports, ['tcp/443', 'tcp/80'])
        self.assertEqual(s.required_countries, ['US'])
        self.assertEqual(list(s.hostnames.all()), [h])
        self.assertEqual(s.firewall_asset, fw)
        self.assertEqual(s.provenance, 'manual')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_external_service_changed').exists())
        # supported software was pre-filled from the documented support status
        self.assertEqual(ControlAssessment.objects.get(external_service=s, control__key=SUPPORT).state,
                         'enabled_unverified')
        # another customer's records are not choices
        other = CustomerDomain.objects.create(organization=self.b, name='other.invalid')
        r = self.c.post(self.url('service_create'), dict(data, name='X', domains=[other.pk]))
        self.assertEqual(r.status_code, 200)
        r = self.c.post(self.url('service_create'), dict(data, name='Y', ports='tcp/99999'))
        self.assertEqual(r.status_code, 200)

    def test_create_prefilled_from_hostname(self):
        h = CustomerHostname.objects.create(organization=self.a, fqdn='www.acme.invalid', purpose='website')
        r = self.c.get(self.url('service_create') + f'?hostname={h.pk}')
        self.assertContains(r, 'value="www.acme.invalid"')
        self.assertContains(self.c.get(self.url('exposure_list')), 'www.acme.invalid')

    def test_detail_why_and_archive(self):
        lenient_thresholds()
        s = self.svc(public_access_purpose='employee_only')
        answer(self.a, WAF, 'verified_effective', s)
        recalc.recalculate(self.a)
        r = self.c.get(self.url('service_detail', pk=s.pk))
        self.assertContains(r, 'Why this score?')
        self.assertContains(r, 'Web application firewall')
        self.c.post(self.url('service_archive', pk=s.pk))
        s.refresh_from_db()
        self.assertTrue(s.is_archived)
        self.assertFalse([c for c in te_inputs.build_inputs(self.a).scopes if c.scope_id == f'service:{s.pk}'])

    def test_feature_switch_and_module_off(self):
        st = ThreatExposureSettings.get()
        st.external_inventory_enabled = False
        st.save()
        self.assertEqual(self.c.get(self.url('exposure_list')).status_code, 404)
        st.external_inventory_enabled = True
        st.save()
        self.assertEqual(self.c.get(self.url('exposure_list')).status_code, 200)
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.c.get(self.url('exposure_list')).status_code, 404)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SafeguardAndSensitiveTests(_Base):
    def setUp(self):
        super().setUp()
        self.l1 = make_tech('tx-l1', 'tech_l1', orgs=[self.a])
        self.l2 = make_tech('tx-l2', 'tech_l2', orgs=[self.a])
        self.s = self.svc(public_ips=['203.0.113.7'], firewall_rules='allow 443 from any')

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c

    def post_one(self, c, key, **fields):
        from threat_exposure.models import ControlDefinition
        p = f'c{ControlDefinition.objects.get(key=key).pk}-'
        return c.post(self.url('service_safeguards', pk=self.s.pk), {p + k: v for k, v in fields.items()})

    def test_sensitive_network_detail_needs_permission(self):
        l1 = self.client_for(self.l1)
        r = l1.get(self.url('service_detail', pk=self.s.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, '203.0.113.7')
        self.assertNotContains(r, 'allow 443 from any')
        self.assertNotContains(l1.get(self.url('service_edit', pk=self.s.pk)), 'name="public_ips"')
        l1.post(self.url('service_edit', pk=self.s.pk), {'name': 'Portal', 'app_type': 'employee_portal',
                                                         'exposure': 'internet_facing', 'hosting_type': 'unknown',
                                                         'support_status': 'unknown', 'patch_responsibility': 'unknown',
                                                         'backup_responsibility': 'unknown',
                                                         'security_responsibility': 'unknown'})
        self.s.refresh_from_db()
        self.assertEqual(self.s.public_ips, ['203.0.113.7'])  # kept
        self.assertContains(self.client_for(self.l2).get(self.url('service_detail', pk=self.s.pk)), '203.0.113.7')

    def test_unknown_na_and_verified_rules(self):
        l1 = self.client_for(self.l1)
        self.post_one(l1, WAF, state='not_applicable', justification='')
        self.assertFalse(ControlAssessment.objects.filter(external_service=self.s, control__key=WAF).exists())
        self.post_one(l1, WAF, state='verified_effective')
        self.assertFalse(ControlAssessment.objects.filter(external_service=self.s, control__key=WAF).exists())
        self.post_one(l1, WAF, state='not_applicable', justification='Behind the vendor CDN WAF')
        row = ControlAssessment.objects.get(external_service=self.s, control__key=WAF)
        self.assertEqual((row.state, row.provenance, row.not_applicable_by), ('not_applicable', 'manual', self.l1))
        self.post_one(l1, WAF, state='unknown')
        row.refresh_from_db()
        self.assertEqual(row.state, 'unknown')
        l2 = self.client_for(self.l2)
        self.post_one(l2, WAF, state='verified_effective', verified='on', evidence='Policy screenshot')
        row.refresh_from_db()
        self.assertEqual((row.state, row.provenance, row.verified_by), ('verified_effective', 'technician_verified',
                                                                       self.l2))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_control_changed').count() >= 3)

    def test_isolation(self):
        other = self.svc(org=self.b, name='B svc')
        l2 = self.client_for(self.l2)
        for name, kw in (('service_detail', {'pk': other.pk}), ('service_edit', {'pk': other.pk}),
                         ('service_safeguards', {'pk': other.pk})):
            self.assertEqual(l2.get(self.url(name, self.b, **kw)).status_code, 404, name)
            self.assertEqual(l2.get(self.url(name, self.a, **kw)).status_code, 404, name)
        self.assertEqual(l2.get(self.url('exposure_list', self.b)).status_code, 404)
        r = l2.get(self.url('exposure_list'))
        self.assertContains(r, 'Portal')
        self.assertNotContains(r, 'B svc')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TableAndExportTests(_Base):
    def setUp(self):
        super().setUp()
        lenient_thresholds()
        self.web = self.svc(name='Website', app_type='public_website', public_access_purpose='worldwide_public',
                            criticality='standard')
        self.vpn = self.svc(name='VPN', app_type='vpn', public_access_purpose='employee_only',
                            criticality='mission_critical')
        answer(self.a, WAF, 'verified_effective', self.web)
        answer(self.a, 'external-exposure-geographic-restrictions', 'missing', self.vpn)
        recalc.recalculate(self.a)
        self.c = Client()
        self.c.force_login(self.su)

    def test_table_columns_filter_sort(self):
        r = self.c.get(self.url('exposure_list'))
        for col in ('Application', 'Hosting location', 'Business criticality', 'Exposure type', 'Geo restrictions',
                    'IP reputation', 'WAF', 'MFA', 'Patch status', 'Monitoring', 'Risk score', 'Last verified'):
            self.assertContains(r, col)
        self.assertContains(r, 'Not needed (worldwide public)')
        r = self.c.get(self.url('exposure_list') + '?app_type=vpn')
        self.assertContains(r, '>VPN<')
        self.assertNotContains(r, '>Website<')
        names = [row['svc'].name for row in self.c.get(self.url('exposure_list') + '?sort=criticality').context['rows']]
        self.assertEqual(names, ['VPN', 'Website'])
        names = [row['svc'].name for row in self.c.get(self.url('exposure_list') + '?sort=-criticality').context['rows']]
        self.assertEqual(names, ['Website', 'VPN'])

    def test_export_audited(self):
        r = self.c.get(self.url('exposure_export'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'text/csv; charset=utf-8')
        body = r.content.decode()
        self.assertTrue(body.startswith('Application,'))
        self.assertIn('Risk score (higher = more risk)', body)
        self.assertIn('Website', body)
        self.assertTrue(AuditLog.objects.filter(action='export', organization=self.a).exists())

    def test_export_refused_when_audit_unavailable(self):
        with mock.patch('audit.guard._write', side_effect=RuntimeError('db down')):
            r = self.c.get(self.url('exposure_export'))
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(b'Application,', r.content)

    def test_export_needs_permission_and_scope(self):
        l2 = make_tech('tx-exp-l2', 'tech_l2', orgs=[self.a])  # no threat_export
        c = Client()
        c.force_login(l2)
        self.assertEqual(c.get(self.url('exposure_export')).status_code, 404)
        mgr = make_tech('tx-exp-mgr', 'service_manager', orgs=[self.a])
        c.force_login(mgr)
        self.assertEqual(c.get(self.url('exposure_export')).status_code, 200)
        self.assertEqual(c.get(self.url('exposure_export', self.b)).status_code, 404)
