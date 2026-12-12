"""118.6 internal network security: matrix cell states and drill-down,
capture (unknown / not applicable / verified rules, audit), website category
policy rules, pre-fill from existing records (fresh, stale and disconnected
sources, never over a person's answer), permissions and customer isolation,
and the mapping to scoring engine inputs."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import network, vocab
from threat_exposure.models import (ControlAssessment, ControlDefinition, Finding, NetworkScopeDetail,
                                    Observation, RiskException, WebCategoryPolicy)
from threat_exposure.models.network import CATEGORY_ACCEPTABLE_USE, CATEGORY_SECURITY_SENSITIVE, CATEGORY_THREAT
from threat_exposure.scoring import AssessmentInputs, compute
from threat_exposure.tests.test_foundation import make_tech, set_system


def ctl(title):
    c = network.control_by_title('internal_network', title)
    assert c is not None, title
    return c


def make_location(org, name='Head office'):
    from locations.models import Location
    return Location.objects.create(organization=org, name=name, street_address='1 Main St', city='Town',
                                   postal_code='12345')


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='NET-A', slug='net-a')
        self.b = Organization.objects.create(name='NET-B', slug='net-b')
        self.su = User.objects.create_superuser('net-su', 'su@example.invalid', 'pw')
        self.loc = make_location(self.a)
        self.loc_b = make_location(self.b, 'B office')
        self.scope = network.NetScope('location', f'location-{self.loc.pk}', self.loc.name, location=self.loc)

    def row(self, title, state, scope=None, **kw):
        scope = scope or self.scope
        r = ControlAssessment(organization=self.a, control=ctl(title), state=state, provenance='manual',
                              **scope.fields(), **kw)
        r.save()
        return r


class MatrixCellStateTests(_Base):
    def test_every_cell_state_is_derived_and_labelled_with_text(self):
        old = timezone.now() - timedelta(days=400)
        self.row('DNS filtering', 'verified_effective')
        self.row('Website category filtering', 'partially_implemented')
        self.row('Website content filtering', 'enabled_unverified')
        self.row('Domain reputation filtering', 'monitoring_only')
        self.row('URL reputation filtering', 'missing')
        self.row('IP reputation filtering', 'misconfigured')
        self.row('Inbound malicious IP blocking', 'failed')
        self.row('Outbound malicious IP blocking', 'enabled_unverified', observed_at=old, freshness_limit_days=30)
        self.row('Phishing protection', 'verified_effective', source_connected=False)
        self.row('Safe search enforcement', 'not_applicable', justification='No browsers on this network.')
        expect = {
            'DNS filtering': 'verified_effective', 'Website category filtering': 'partial',
            'Website content filtering': 'partial', 'Domain reputation filtering': 'monitoring_only',
            'URL reputation filtering': 'missing', 'IP reputation filtering': 'failed',
            'Inbound malicious IP blocking': 'failed', 'Outbound malicious IP blocking': 'stale',
            'Phishing protection': 'stale', 'Safe search enforcement': 'not_applicable',
            'Newly registered domain filtering': 'unknown',
        }
        matrix = network.build_matrix(self.a, network.GROUP_FILTERING, url_for=lambda c, s: f'/x/{c.pk}/{s.token}/')
        col = [i for i, c in enumerate(matrix['columns']) if c.token == self.scope.token][0]
        rows = {r['control'].title: r['cells'][col] for r in matrix['groups'][0][1]}
        for title, state in expect.items():
            with self.subTest(title=title):
                cell = rows[title]
                self.assertEqual(cell['state'], state)
                self.assertEqual(cell['label'], network.CELL_LABELS[state])
                self.assertTrue(cell['short'])
                self.assertTrue(cell['url'].startswith('/x/'))
        self.assertEqual(set(network.CELL_LABELS), {k for k, _l in vocab.COVERAGE_CELL_STATES})
        self.assertGreaterEqual(matrix['counts']['unknown'], 1)

    def test_accepted_risk_keeps_the_technical_cell_state(self):
        exc = RiskException.objects.create(organization=self.a, identified_risk='No IPS', decision='accepted_risk')
        r = self.row('IDS / IPS configured and healthy', 'missing', accepted_risk=True, exception=exc)
        self.assertEqual(network.cell_state(r), 'missing')

    def test_columns_and_applicability(self):
        from monitoring.models import VLAN
        VLAN.objects.create(organization=self.a, vlan_id=30, name='Guest')
        VLAN.objects.create(organization=self.b, vlan_id=40, name='Other customer')
        cols = network.scope_columns(self.a)
        kinds = [c.kind for c in cols]
        self.assertEqual(kinds, ['location', 'zone', 'remote_workers'])
        self.assertNotIn('B office', [c.label for c in cols])
        self.assertNotIn('Other customer', ' '.join(c.label for c in cols))
        self.assertFalse(network.control_applies(ctl('Server isolation'), 'remote_workers'))
        self.assertTrue(network.control_applies(ctl('DNS filtering'), 'remote_workers'))
        self.assertFalse(network.control_applies(ctl('Off-network laptop protection'), 'location'))
        self.assertTrue(network.control_applies(ctl('Off-network laptop protection'), 'remote_workers'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MatrixPageTests(_Base):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.su)

    def test_matrix_page_shows_text_labels_and_links_cells(self):
        self.row('DNS filtering', 'verified_effective')
        r = self.client.get(f'/threat-exposure/{self.a.pk}/network/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Protection coverage matrix')
        self.assertContains(r, 'Verified')
        self.assertContains(r, 'Unknown')
        self.assertContains(r, 'Remote workers')
        cell = f'/threat-exposure/{self.a.pk}/network/cell/{ctl("DNS filtering").pk}/location-{self.loc.pk}/'
        self.assertContains(r, cell)
        self.assertContains(r, 'DNS filtering at Head office: Verified effective')

    def test_cell_drilldown_shows_configuration_evidence_exceptions_and_remediation(self):
        exc = RiskException.objects.create(organization=self.a, identified_risk='Guest network shares office LAN',
                                           decision='temporary_exception')
        r = self.row('Guest network isolation', 'missing', evidence_summary='Guest SSID bridged to VLAN 1',
                     exception=exc)
        Observation.objects.create(organization=self.a, control=r.control, control_assessment=r, source='manual',
                                   normalized_status='missing', note='Seen on site visit')
        Finding.objects.create(organization=self.a, dedup_key='guest-iso', title='Guest network not isolated',
                               category='internal_network', control=r.control, control_assessment=r,
                               recommended_remediation='Move guest SSID to its own VLAN')
        page = self.client.get(f'/threat-exposure/{self.a.pk}/network/cell/{r.control.pk}/location-{self.loc.pk}/')
        self.assertEqual(page.status_code, 200)
        for text in ('Configuration', 'Guest SSID bridged to VLAN 1', 'Evidence', 'Seen on site visit', 'Exceptions',
                     'Guest network shares office LAN', 'Remediation', 'Guest network not isolated',
                     'Move guest SSID to its own VLAN', 'Missing'):
            self.assertContains(page, text)

    def test_cell_without_answer_reads_unknown(self):
        page = self.client.get(f'/threat-exposure/{self.a.pk}/network/cell/{ctl("802.1X").pk}/remote_workers/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'not secure, and not a confirmed failure')

    def test_module_off_is_404_and_keeps_data(self):
        self.row('DNS filtering', 'missing')
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.client.get(f'/threat-exposure/{self.a.pk}/network/').status_code, 404)
        self.assertEqual(ControlAssessment.objects.filter(organization=self.a).count(), 1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CaptureTests(_Base):
    def url(self, title, token=None):
        return f'/threat-exposure/{self.a.pk}/network/cell/{ctl(title).pk}/{token or self.scope.token}/'

    def test_save_records_manual_answer_observation_and_audit(self):
        c = Client()
        c.force_login(self.su)
        r = c.post(self.url('Default inbound policy deny'), {'state': 'enabled_unverified',
                                                             'evidence_summary': 'Deny-all inbound rule'})
        self.assertEqual(r.status_code, 302)
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Default inbound policy deny'))
        self.assertEqual(row.state, 'enabled_unverified')
        self.assertEqual(row.provenance, 'manual')
        self.assertEqual(row.scope_key, f'location:{self.loc.pk}')
        self.assertTrue(Observation.objects.filter(control_assessment=row, source='manual').exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_control_saved').exists())
        # Unknown is always available.
        c.post(self.url('Default inbound policy deny'), {'state': 'unknown'})
        row.refresh_from_db()
        self.assertEqual(row.state, 'unknown')

    def test_not_applicable_needs_a_justification(self):
        user = make_tech('net-l1', 'tech_l1')
        with self.assertRaises(ValidationError):
            network.save_control(self.a, user, ctl('Voice network isolation'), self.scope.fields(),
                                 {'state': 'not_applicable', 'justification': ''})
        row, _ = network.save_control(self.a, user, ctl('Voice network isolation'), self.scope.fields(),
                                      {'state': 'not_applicable', 'justification': 'No VoIP at this site.'})
        self.assertEqual(row.not_applicable_by, user)
        c = Client()
        c.force_login(user)
        r = c.post(self.url('IoT isolation'), {'state': 'not_applicable'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Not applicable needs a documented justification')

    def test_verified_needs_the_verify_permission(self):
        l1 = make_tech('net-l1b', 'tech_l1')
        with self.assertRaises(PermissionDenied):
            network.save_control(self.a, l1, ctl('Firewall logging'), self.scope.fields(),
                                 {'state': 'verified_effective'})
        l2 = make_tech('net-l2', 'tech_l2')
        row, _ = network.save_control(self.a, l2, ctl('Firewall logging'), self.scope.fields(),
                                      {'state': 'verified_effective'})
        self.assertEqual(row.provenance, 'technician_verified')
        self.assertEqual(row.verified_by, l2)
        self.assertIsNotNone(row.last_verified_at)

    def test_view_only_role_cannot_save(self):
        auditor = make_tech('net-aud', 'auditor')
        c = Client()
        c.force_login(auditor)
        self.assertEqual(c.get(self.url('Firewall logging')).status_code, 200)
        self.assertEqual(c.post(self.url('Firewall logging'), {'state': 'missing'}).status_code, 403)
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a).exists())

    def test_scope_page_saves_only_changed_rows(self):
        c = Client()
        c.force_login(self.su)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/network/scope/{self.scope.token}/').status_code, 200)
        controls = [x for x in network.network_controls() if network.control_applies(x, 'location')]
        data = {'section': 'controls'}
        for x in controls:
            data[f'c{x.pk}-state'] = 'unknown'
        data[f'c{ctl("Wireless encryption").pk}-state'] = 'partially_implemented'
        data[f'c{ctl("Wireless encryption").pk}-coverage_numerator'] = '2'
        data[f'c{ctl("Wireless encryption").pk}-coverage_denominator'] = '3'
        r = c.post(f'/threat-exposure/{self.a.pk}/network/scope/{self.scope.token}/', data)
        self.assertEqual(r.status_code, 302)
        rows = ControlAssessment.objects.filter(organization=self.a)
        self.assertEqual(rows.count(), 1)
        self.assertEqual((rows[0].coverage_numerator, rows[0].coverage_denominator), (2, 3))

    def test_scope_detail_hides_sensitive_fields_without_permission(self):
        l1 = make_tech('net-l1c', 'tech_l1')
        NetworkScopeDetail.objects.create(organization=self.a, **self.scope.fields(), rule_notes='ALLOW 203.0.113.9')
        c = Client()
        c.force_login(l1)
        r = c.get(f'/threat-exposure/{self.a.pk}/network/scope/{self.scope.token}/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, '203.0.113.9')
        c.force_login(self.su)
        self.assertContains(c.get(f'/threat-exposure/{self.a.pk}/network/scope/{self.scope.token}/'), '203.0.113.9')

    def test_scope_detail_save_is_audited(self):
        c = Client()
        c.force_login(self.su)
        r = c.post(f'/threat-exposure/{self.a.pk}/network/scope/{self.scope.token}/', {
            'section': 'detail', 'firewall_manufacturer': 'Acme', 'firmware_status': 'current',
            'support_status': 'supported', 'subscription_status': 'active', 'ids_ips': 'prevent',
            'default_inbound': 'deny', 'default_outbound': 'restricted', 'logging': 'yes', 'config_backups': 'yes',
            'change_monitoring': 'unknown', 'high_availability': 'no', 'internet_redundancy': 'no'})
        self.assertEqual(r.status_code, 302)
        d = NetworkScopeDetail.objects.get(organization=self.a)
        self.assertEqual(d.firewall_manufacturer, 'Acme')
        self.assertEqual(d.provenance, 'manual')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_network_detail_saved').exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class IsolationTests(_Base):
    def test_technician_scoped_to_a_never_sees_b(self):
        tech = make_tech('net-scoped', 'tech_l2', orgs=[self.a])
        c = Client()
        c.force_login(tech)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/network/').status_code, 200)
        for path in (f'/threat-exposure/{self.b.pk}/network/',
                     f'/threat-exposure/{self.b.pk}/network/categories/',
                     f'/threat-exposure/{self.b.pk}/network/prefill/',
                     f'/threat-exposure/{self.b.pk}/network/scope/location-{self.loc_b.pk}/',
                     f'/threat-exposure/{self.b.pk}/network/cell/{ctl("802.1X").pk}/remote_workers/'):
            with self.subTest(path=path):
                self.assertEqual(c.get(path).status_code, 404)
        # Customer B's location inside customer A's URL is refused too.
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/network/scope/location-{self.loc_b.pk}/').status_code,
                         404)
        r = c.post(f'/threat-exposure/{self.b.pk}/network/cell/{ctl("802.1X").pk}/remote_workers/',
                   {'state': 'missing'})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(ControlAssessment.objects.filter(organization=self.b).exists())

    def test_parse_scope_refuses_other_customer_records(self):
        from monitoring.models import VLAN
        v = VLAN.objects.create(organization=self.b, vlan_id=5, name='B lan')
        with self.assertRaises(ValidationError):
            network.parse_scope(self.a, f'zone-{v.pk}')
        with self.assertRaises(ValidationError):
            network.parse_scope(self.a, 'location-x')


class CategoryPolicyRuleTests(TestCase):
    def test_threat_categories(self):
        ev = network.evaluate_category_policy
        self.assertEqual(ev(CATEGORY_THREAT, 'block'), 'protected')
        self.assertEqual(ev(CATEGORY_THREAT, 'warn'), 'partial')
        self.assertEqual(ev(CATEGORY_THREAT, 'monitor'), 'monitoring')
        self.assertEqual(ev(CATEGORY_THREAT, 'allow', 'Business needs it'), 'gap')
        self.assertEqual(ev(CATEGORY_THREAT, 'unknown'), 'unknown')
        self.assertEqual(ev(CATEGORY_THREAT, 'not_applicable', 'x'), 'not_applicable')

    def test_business_allow_is_not_a_failure(self):
        ev = network.evaluate_category_policy
        for kind in (CATEGORY_ACCEPTABLE_USE, CATEGORY_SECURITY_SENSITIVE):
            for policy in ('allow', 'block', 'warn', 'monitor', 'restricted_group', 'restricted_schedule'):
                with self.subTest(kind=kind, policy=policy):
                    self.assertNotEqual(ev(kind, policy, ''), 'gap')
                    self.assertNotEqual(ev(kind, policy, 'Marketing uses it'), 'gap')
        self.assertEqual(ev(CATEGORY_ACCEPTABLE_USE, 'allow', ''), 'allowed_business')
        self.assertEqual(ev(CATEGORY_SECURITY_SENSITIVE, 'allow', ''), 'review')
        self.assertEqual(ev(CATEGORY_SECURITY_SENSITIVE, 'allow', 'Approved support tool'), 'allowed_business')
        self.assertEqual(ev(CATEGORY_ACCEPTABLE_USE, 'restricted_group', ''), 'enforced')

    def test_filtering_state_from_threat_categories_only(self):
        P = lambda cat, pol, j='': WebCategoryPolicy(category=cat, policy=pol, business_justification=j)  # noqa: E731
        self.assertIsNone(network.category_filtering_state([P('social_media', 'block')]))
        blocked = [P('malware', 'block'), P('phishing', 'block'), P('newly_registered_domains', 'block')]
        self.assertEqual(network.category_filtering_state(blocked), 'enabled_unverified')
        self.assertEqual(network.category_filtering_state(blocked + [P('social_media', 'allow')]),
                         'enabled_unverified')
        self.assertEqual(network.category_filtering_state([P('malware', 'allow')] + blocked[1:]), 'misconfigured')
        self.assertEqual(network.category_filtering_state([P('malware', 'block')]), 'partially_implemented')
        self.assertEqual(network.category_filtering_state([P('malware', 'monitor'), P('phishing', 'monitor')]),
                         'monitoring_only')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CategoryPolicyPageTests(_Base):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.su)
        self.url = f'/threat-exposure/{self.a.pk}/network/categories/'

    def post(self, **data):
        data.setdefault('scope', self.scope.token)
        data.setdefault('custom_kind', 'acceptable_use')
        return self.client.post(self.url, data)

    def test_policies_save_audit_and_derive_the_filtering_control(self):
        self.assertEqual(self.client.get(self.url + f'?scope={self.scope.token}').status_code, 200)
        for cat in ('malware', 'phishing', 'newly_registered_domains'):
            self.assertEqual(self.post(category=cat, policy='block').status_code, 302)
        self.assertEqual(self.post(category='social_media', policy='allow',
                                   business_justification='Marketing team').status_code, 302)
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Website category filtering'))
        self.assertEqual(row.state, 'enabled_unverified')
        self.assertEqual(row.detail.get('derived'), 'category_policies')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_category_policy_saved').exists())
        page = self.client.get(self.url + f'?scope={self.scope.token}')
        self.assertContains(page, 'Allowed for business use')
        self.post(category='malware', policy='allow')
        row.refresh_from_db()
        self.assertEqual(row.state, 'misconfigured')

    def test_derivation_never_overwrites_a_person(self):
        network.save_control(self.a, self.su, ctl('Website category filtering'), self.scope.fields(),
                             {'state': 'verified_effective'})
        self.post(category='malware', policy='allow')
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Website category filtering'))
        self.assertEqual(row.state, 'verified_effective')

    def test_not_applicable_and_restrictions_need_detail(self):
        r = self.post(category='gambling', policy='not_applicable')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(WebCategoryPolicy.objects.filter(organization=self.a).exists())
        self.assertEqual(self.post(category='gambling', policy='restricted_group').status_code, 200)
        self.assertEqual(self.post(category='gambling', policy='restricted_group',
                                   restricted_groups='Finance').status_code, 302)

    def test_administrator_defined_category(self):
        self.assertEqual(self.post(category='custom', custom_name='Crypto mining pools', custom_kind='threat',
                                   policy='block').status_code, 302)
        p = WebCategoryPolicy.objects.get(organization=self.a, category='custom')
        self.assertEqual(p.label, 'Crypto mining pools')
        self.assertEqual(p.kind, 'threat')
        self.assertContains(self.client.get(self.url + f'?scope={self.scope.token}'), 'Crypto mining pools')


class PrefillTests(_Base):
    def firewall(self, **kw):
        from assets.models import Asset, Relationship
        fw = Asset.objects.create(organization=self.a, name='FW-1', asset_type='firewall', manufacturer='Acme',
                                  model='X100', **kw)
        Relationship.objects.create(organization=self.a, source_type='asset', source_id=fw.pk,
                                    target_type='location', target_id=self.loc.pk)
        return fw

    def proposals(self):
        props, details = network.prefill_proposals(self.a)
        return {p.control_title: p for p in props}, details

    def test_nothing_known_stays_unknown(self):
        props, details = self.proposals()
        self.assertEqual(props, {})
        self.assertEqual(details, [])
        self.assertEqual(network.apply_prefill(self.a, self.su), (0, 0))
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a).exists())

    def test_firewall_firmware_fresh_and_detail(self):
        self.firewall(firmware_version='7.2', firmware_latest='7.2', firmware_checked_at=timezone.now(),
                      vendor_end_of_support=timezone.localdate() + timedelta(days=900))
        props, details = self.proposals()
        p = props['Firewall firmware current']
        self.assertEqual((p.state, p.provenance, p.source_connected), ('enabled_unverified', 'integration_observed',
                                                                       True))
        self.assertEqual(props['Firewall firmware supported'].state, 'enabled_unverified')
        self.assertEqual(details[0].values['firewall_manufacturer'], 'Acme')
        written, kept = network.apply_prefill(self.a, self.su)
        self.assertGreaterEqual(written, 3)
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Firewall firmware current'))
        self.assertEqual(row.provenance, 'integration_observed')
        self.assertEqual(row.provenance_sources[0]['type'], 'assets.Asset')
        d = NetworkScopeDetail.objects.get(organization=self.a)
        self.assertEqual((d.firewall_model, d.firmware_status), ('X100', 'current'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_network_prefill').exists())

    def test_stale_source_never_counts_as_healthy(self):
        self.firewall(firmware_version='7.2', firmware_latest='7.2',
                      firmware_checked_at=timezone.now() - timedelta(days=40),
                      vendor_end_of_support=timezone.localdate() - timedelta(days=2))
        props, _ = self.proposals()
        self.assertIs(props['Firewall firmware current'].source_connected, False)
        self.assertEqual(props['Firewall firmware supported'].state, 'failed')
        network.apply_prefill(self.a, self.su)
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Firewall firmware current'))
        self.assertEqual(row.display_state, 'stale')
        self.assertEqual(network.cell_state(row), 'stale')
        credit = row.to_control_result()
        self.assertIs(credit.source_connected, False)

    def test_disconnected_unifi_controller_is_stale(self):
        from integrations.models import UnifiConnection
        conn = UnifiConnection.objects.create(
            organization=self.a, name='ctrl', host='https://10.0.0.1', is_active=False,
            last_sync_at=timezone.now(), last_sync_status='ok',
            cached_data={'sites': [{'id': 's1', 'name': 'Head office', 'devices': [], 'vlans': [
                {'name': 'Guest', 'purpose': 'guest'}], 'wlans': [
                {'name': 'Office', 'security': 'wpapsk', 'enabled': True},
                {'name': 'Lobby', 'security': 'open', 'enabled': True}]}]})
        props, _ = self.proposals()
        p = props['Wireless encryption']
        self.assertEqual((p.state, p.coverage, p.source_connected), ('partially_implemented', (1, 2), False))
        self.assertEqual(props['Guest network isolation'].provenance, 'integration_observed')
        conn.is_active = True
        conn.save()
        props, _ = self.proposals()
        self.assertTrue(props['Wireless encryption'].source_connected)

    def test_vlan_documentation_is_manual_and_unverified(self):
        from monitoring.models import VLAN
        VLAN.objects.create(organization=self.a, vlan_id=20, name='IoT devices')
        VLAN.objects.create(organization=self.a, vlan_id=21, name='Cameras')
        props, _ = self.proposals()
        self.assertEqual(props['IoT isolation'].provenance, 'manual')
        self.assertEqual(props['IoT isolation'].state, 'enabled_unverified')
        self.assertIn('Camera isolation', props)
        self.assertNotIn('Guest network isolation', props)

    def test_config_backups_from_netconfig(self):
        from netconfig.models import ConfigBackup
        fw = self.firewall()
        now = timezone.now()
        ConfigBackup.objects.create(asset=fw, organization=self.a, body='cfg', content_hash='a' * 64,
                                    captured_at=now, last_seen_at=now, source='ssh')
        p = self.proposals()[0]['Configuration backups']
        self.assertEqual((p.state, p.provenance, p.coverage), ('enabled_unverified', 'integration_observed', (1, 1)))

    def test_prefill_never_overwrites_a_person(self):
        self.firewall(firmware_version='7.2', firmware_latest='7.3', firmware_checked_at=timezone.now())
        network.save_control(self.a, self.su, ctl('Firewall firmware current'), self.scope.fields(),
                             {'state': 'verified_effective'})
        written, kept = network.apply_prefill(self.a, self.su)
        self.assertEqual(kept, 1)
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Firewall firmware current'))
        self.assertEqual((row.state, row.provenance), ('verified_effective', 'technician_verified'))

    def test_prefill_page_preview_and_apply(self):
        self.firewall(firmware_version='7.2', firmware_latest='7.3', firmware_checked_at=timezone.now())
        with self.settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False):
            c = Client()
            c.force_login(self.su)
            r = c.get(f'/threat-exposure/{self.a.pk}/network/prefill/')
            self.assertContains(r, 'Firewall firmware current')
            self.assertContains(r, '7.3 is available')
            self.assertEqual(c.post(f'/threat-exposure/{self.a.pk}/network/prefill/').status_code, 302)
        row = ControlAssessment.objects.get(organization=self.a, control=ctl('Firewall firmware current'))
        self.assertEqual(row.state, 'partially_implemented')


class EngineMappingTests(_Base):
    def test_network_rows_map_to_engine_inputs(self):
        self.row('DNS filtering', 'verified_effective')
        self.row('Guest network isolation', 'missing')
        rw = network.NetScope('remote_workers', 'remote_workers', 'Remote workers')
        self.row('Off-network laptop protection', 'enabled_unverified', scope=rw)
        controls = network.engine_controls(self.a)
        scopes = network.engine_scopes(self.a)
        ids = {s.scope_id for s in scopes}
        self.assertEqual({c.scope_id for c in controls}, {f'location:{self.loc.pk}', 'remote_workers'})
        self.assertTrue({c.scope_id for c in controls} <= ids)
        self.assertTrue(all(c.category == 'internal_network' for c in controls))
        dns = next(c for c in controls if c.control_id == ctl('DNS filtering').key)
        self.assertEqual(dns.state, 'verified_effective')
        self.assertEqual(dns.importance, float(ctl('DNS filtering').weight))
        result = compute(AssessmentInputs(scopes=scopes, controls=controls, as_of=timezone.now()))
        cat = result.category('internal_network')
        self.assertIsNotNone(cat)
        missing = [c for c in cat.controls if c.control_id == ctl('Guest network isolation').key]
        self.assertEqual(missing[0].gap, 1.0)
        self.assertEqual(ControlDefinition.objects.filter(category='internal_network').count(),
                         len(list(network.network_controls())))
