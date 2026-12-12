"""118.9 remote access inventory: the public RDP critical override mapping,
the approved-list detection (unauthorized, redundant, abandoned,
undocumented; never deletes; stale RMM data), the derived controls, capture
with audit and sensitive fields, and customer isolation."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import network, remote_access
from threat_exposure.models import (ApprovedRemoteTool, ControlAssessment, RemoteAccessMethod,
                                    RemoteToolDetection)
from threat_exposure.scoring import AssessmentInputs, compute
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import make_tech, set_system


def rctl(title):
    c = network.control_by_title('remote_access', title)
    assert c is not None, title
    return c


def row_of(org, title):
    return ControlAssessment.objects.filter(organization=org, control=rctl(title), scope_key='customer').first()


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='RA-A', slug='ra-a')
        self.b = Organization.objects.create(name='RA-B', slug='ra-b')
        self.su = User.objects.create_superuser('ra-su', 'su@example.invalid', 'pw')

    def method(self, org=None, **kw):
        kw.setdefault('name', 'Method')
        kw.setdefault('method_type', 'vpn')
        return RemoteAccessMethod.objects.create(organization=org or self.a, **kw)

    def rmm(self, org=None, synced=None, active=True, status='success'):
        from integrations.models import RMMConnection
        org = org or self.a
        return RMMConnection.objects.create(
            organization=org, provider_type='tactical_rmm', name=f'rmm-{org.pk}-{RMMConnection.objects.count()}',
            is_active=active, last_sync_at=synced if synced is not None else timezone.now(),
            last_sync_status=status)

    def software(self, conn, device_name, names, last_seen=None, org=None):
        from integrations.models import RMMDevice, RMMSoftware
        org = org or self.a
        dev = RMMDevice.objects.create(organization=org, connection=conn, external_id=f'{device_name}-x',
                                       device_name=device_name, last_seen=last_seen or timezone.now())
        for n in names:
            RMMSoftware.objects.create(organization=org, connection=conn, device=dev, name=n)
        return dev


class PublicRdpOverrideTests(_Base):
    def test_override_key_is_the_engine_key(self):
        self.assertEqual(rctl('No public Remote Desktop without MFA').critical_override,
                         C.OVERRIDE_PUBLIC_RDP_NO_MFA)

    def score(self):
        controls = network.engine_controls(self.a, categories=('remote_access',))
        return compute(AssessmentInputs(controls=controls, as_of=timezone.now()))

    def test_confirmed_public_rdp_without_mfa_triggers_the_override(self):
        self.method(name='Office RDP', method_type='public_rdp', public_accessibility='public', mfa='none',
                    source_restrictions='no')
        remote_access.derive_controls(self.a)
        row = row_of(self.a, 'No public Remote Desktop without MFA')
        self.assertEqual(row.state, C.FAILED)
        result = self.score()
        keys = {o.key for o in result.overrides}
        self.assertIn(C.OVERRIDE_PUBLIC_RDP_NO_MFA, keys)
        self.assertGreaterEqual(result.residual, 95)

    def test_unknown_mfa_or_restriction_never_triggers_it(self):
        m = self.method(name='Office RDP', method_type='public_rdp', public_accessibility='public', mfa='unknown',
                        source_restrictions='no')
        remote_access.derive_controls(self.a)
        self.assertEqual(row_of(self.a, 'No public Remote Desktop without MFA').state, C.UNKNOWN)
        self.assertNotIn(C.OVERRIDE_PUBLIC_RDP_NO_MFA, {o.key for o in self.score().overrides})
        m.mfa, m.source_restrictions = 'none', 'unknown'
        m.save()
        remote_access.derive_controls(self.a)
        self.assertEqual(row_of(self.a, 'No public Remote Desktop without MFA').state, C.UNKNOWN)

    def test_mfa_or_source_restriction_clears_it(self):
        m = self.method(name='Office RDP', method_type='public_rdp', public_accessibility='public', mfa='none',
                        source_restrictions='no')
        remote_access.derive_controls(self.a)
        m.mfa = 'enforced'
        m.save()
        remote_access.derive_controls(self.a)
        self.assertEqual(row_of(self.a, 'No public Remote Desktop without MFA').state, C.ENABLED_UNVERIFIED)
        self.assertNotIn(C.OVERRIDE_PUBLIC_RDP_NO_MFA, {o.key for o in self.score().overrides})
        m.mfa, m.public_accessibility = 'none', 'restricted'
        m.save()
        remote_access.derive_controls(self.a)
        self.assertEqual(row_of(self.a, 'No public Remote Desktop without MFA').state, C.ENABLED_UNVERIFIED)

    def test_enrolled_only_mfa_is_not_enforced(self):
        self.method(name='RDP', method_type='public_rdp', public_accessibility='public', mfa='enrolled_only',
                    source_restrictions='no')
        remote_access.derive_controls(self.a)
        self.assertEqual(row_of(self.a, 'No public Remote Desktop without MFA').state, C.FAILED)

    def test_retired_method_does_not_count(self):
        self.method(name='Old RDP', method_type='public_rdp', public_accessibility='public', mfa='none',
                    source_restrictions='no', status='retired')
        remote_access.derive_controls(self.a)
        self.assertIsNone(row_of(self.a, 'No public Remote Desktop without MFA'))

    def test_a_person_answer_is_kept(self):
        network.save_control(self.a, self.su, rctl('No public Remote Desktop without MFA'),
                             {'scope_kind': 'customer'}, {'state': 'verified_effective'})
        self.method(name='RDP', method_type='public_rdp', public_accessibility='public', mfa='none',
                    source_restrictions='no')
        remote_access.derive_controls(self.a)
        self.assertEqual(row_of(self.a, 'No public Remote Desktop without MFA').state, 'verified_effective')


class DerivedControlTests(_Base):
    def test_coverage_from_methods_unknown_is_never_covered(self):
        self.method(name='VPN', mfa='enforced', session_logging='yes')
        self.method(name='RMM', method_type='rmm', mfa='unknown', session_logging='no')
        out = remote_access.derive_controls(self.a)
        mfa = row_of(self.a, 'Remote access MFA enforced')
        self.assertEqual((mfa.state, mfa.coverage_numerator, mfa.coverage_denominator),
                         ('partially_implemented', 1, 2))
        self.assertEqual(mfa.provenance, 'manual')
        self.assertEqual(mfa.detail.get('derived'), 'remote_access_inventory')
        self.assertEqual(out['Session logging'], 'partially_implemented')
        self.assertIsNone(out['Session recording'])
        self.assertIsNone(row_of(self.a, 'Session recording'))
        self.assertEqual(out['Responsible owner assigned'], 'missing')

    def test_coverage_state_rules(self):
        self.assertEqual(remote_access.coverage_state([]), (None, None))
        self.assertEqual(remote_access.coverage_state([None, None]), (None, None))
        self.assertEqual(remote_access.coverage_state([True, True]), ('enabled_unverified', (2, 2)))
        self.assertEqual(remote_access.coverage_state([False, False]), ('missing', (0, 2)))
        self.assertEqual(remote_access.coverage_state([False, None]), ('partially_implemented', (0, 2)))


class DetectionTests(_Base):
    def setUp(self):
        super().setUp()
        self.conn = self.rmm()

    def test_no_rmm_data_detects_nothing(self):
        conn_free = Organization.objects.create(name='RA-C', slug='ra-c')
        summary = remote_access.detect(conn_free, user=self.su)
        self.assertIsNone(summary['connected'])
        self.assertFalse(RemoteToolDetection.objects.filter(organization=conn_free).exists())

    def test_without_an_approved_list_tools_are_undocumented_not_unauthorized(self):
        self.software(self.conn, 'PC-1', ['TeamViewer 15', 'Notepad++'])
        summary = remote_access.detect(self.a, user=self.su)
        d = RemoteToolDetection.objects.get(organization=self.a)
        self.assertEqual(d.tool_key, 'teamviewer')
        self.assertEqual(d.classification, 'undocumented')
        self.assertNotIn('unauthorized', d.flags)
        self.assertEqual(d.provenance, 'integration_observed')
        self.assertTrue(d.source_connected)
        self.assertEqual(summary['undocumented'], 1)
        self.assertIsNone(row_of(self.a, 'No unauthorized remote access applications'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_remote_detection').exists())

    def test_approved_list_flags_unauthorized_and_documented_approved(self):
        self.software(self.conn, 'PC-1', ['TeamViewer 15', 'ScreenConnect Client (abc)'])
        self.software(self.conn, 'PC-2', ['AnyDesk'])
        ApprovedRemoteTool.objects.create(organization=self.a, name='ScreenConnect', pattern='screenconnect')
        ApprovedRemoteTool.objects.create(organization=self.a, name='AnyDesk', pattern='anydesk',
                                          status='prohibited')
        self.method(name='MSP support', method_type='remote_support', product='ScreenConnect', mfa='enforced')
        remote_access.detect(self.a, user=self.su)
        got = {d.tool_key: d for d in RemoteToolDetection.objects.filter(organization=self.a)}
        self.assertEqual(got['teamviewer'].classification, 'unauthorized')
        self.assertIn('Not on the customer', got['teamviewer'].reason)
        self.assertEqual(got['anydesk'].classification, 'unauthorized')
        self.assertIn('prohibited', got['anydesk'].reason)
        self.assertEqual(got['screenconnect'].classification, 'approved')
        self.assertEqual(got['screenconnect'].status, 'documented')
        self.assertIsNotNone(got['screenconnect'].method)
        row = row_of(self.a, 'No unauthorized remote access applications')
        self.assertEqual((row.state, row.provenance), (C.FAILED, 'integration_observed'))
        self.assertTrue(row_of(self.a, 'Approved remote access software list'))

    def test_customer_specific_approved_tool_is_matched(self):
        self.software(self.conn, 'PC-1', ['Acme Remote Helper 2.1'])
        ApprovedRemoteTool.objects.create(organization=self.a, name='Acme helper', pattern='acme remote helper',
                                          method_type='remote_support')
        remote_access.detect(self.a)
        d = RemoteToolDetection.objects.get(organization=self.a)
        self.assertTrue(d.tool_key.startswith('custom-'))
        self.assertEqual(d.classification, 'undocumented')

    def test_redundant_tools(self):
        self.software(self.conn, 'PC-1', ['TeamViewer', 'Splashtop Streamer'])
        self.software(self.conn, 'PC-2', ['TeamViewer'])
        ApprovedRemoteTool.objects.create(organization=self.a, name='TeamViewer', pattern='teamviewer')
        ApprovedRemoteTool.objects.create(organization=self.a, name='Splashtop', pattern='splashtop')
        self.method(name='Support', method_type='remote_support', product='TeamViewer')
        remote_access.detect(self.a)
        got = {d.tool_key: d for d in RemoteToolDetection.objects.filter(organization=self.a)}
        self.assertNotIn('redundant', got['teamviewer'].flags)
        self.assertIn('redundant', got['splashtop'].flags)
        self.assertEqual(row_of(self.a, 'No redundant or abandoned remote access').state, C.FAILED)

    def test_abandoned_tools_and_methods(self):
        self.software(self.conn, 'OLD-PC', ['RealVNC Server'], last_seen=timezone.now() - timedelta(days=120))
        self.method(name='Kaseya', method_type='rmm', product='Kaseya')
        remote_access.detect(self.a)
        got = {d.tool_key: d for d in RemoteToolDetection.objects.filter(organization=self.a)}
        self.assertIn('abandoned', got['vnc'].flags)
        method_det = [d for k, d in got.items() if k.startswith('method-')]
        self.assertEqual(len(method_det), 1)
        self.assertEqual(method_det[0].classification, 'abandoned')
        self.assertTrue(RemoteAccessMethod.objects.filter(name='Kaseya').exists())

    def test_detections_are_never_deleted(self):
        from integrations.models import RMMSoftware
        self.software(self.conn, 'PC-1', ['AnyDesk'])
        remote_access.detect(self.a)
        RMMSoftware.objects.filter(organization=self.a).delete()
        self.software(self.conn, 'PC-2', ['Notepad'])
        remote_access.detect(self.a)
        d = RemoteToolDetection.objects.get(organization=self.a, tool_key='anydesk')
        self.assertEqual(d.status, 'resolved')
        self.assertIn('No longer observed', d.review_note)
        self.software(self.conn, 'PC-3', ['AnyDesk'])
        remote_access.detect(self.a)
        d.refresh_from_db()
        self.assertEqual(d.status, 'open')

    def test_stale_rmm_data_is_never_healthy(self):
        from integrations.models import RMMConnection
        RMMConnection.objects.filter(pk=self.conn.pk).update(last_sync_at=timezone.now() - timedelta(days=30))
        self.software(self.conn, 'PC-1', ['ScreenConnect Client'])
        ApprovedRemoteTool.objects.create(organization=self.a, name='ScreenConnect', pattern='screenconnect')
        summary = remote_access.detect(self.a)
        self.assertIs(summary['connected'], False)
        d = RemoteToolDetection.objects.get(organization=self.a)
        self.assertTrue(d.is_stale)
        row = row_of(self.a, 'No unauthorized remote access applications')
        self.assertEqual(row.state, C.ENABLED_UNVERIFIED)
        self.assertIs(row.source_connected, False)
        self.assertEqual(row.display_state, 'stale')
        self.assertEqual(network.cell_state(row), 'stale')

    def test_detection_reads_only_this_customers_inventory(self):
        conn_b = self.rmm(org=self.b)
        self.software(conn_b, 'B-PC', ['AnyDesk'], org=self.b)
        remote_access.detect(self.a)
        self.assertFalse(RemoteToolDetection.objects.filter(organization=self.a).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RemotePageTests(_Base):
    def method_post(self, **over):
        data = {'name': 'Staff VPN', 'method_type': 'vpn', 'status': 'active', 'authorization': 'authorized',
                'public_accessibility': 'public', 'mfa': 'enforced', 'device_trust': 'yes',
                'geo_restrictions': 'unknown', 'source_restrictions': 'unknown', 'time_restrictions': 'no',
                'approval_required': 'unknown', 'session_logging': 'yes', 'session_recording': 'no',
                'access_expiration': 'unknown', 'source_detail': '198.51.100.0/24'}
        data.update(over)
        return data

    def test_create_method_is_audited_and_derives_controls(self):
        c = Client()
        c.force_login(self.su)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/remote/new/').status_code, 200)
        r = c.post(f'/threat-exposure/{self.a.pk}/remote/new/', self.method_post())
        self.assertEqual(r.status_code, 302)
        m = RemoteAccessMethod.objects.get(organization=self.a)
        self.assertEqual((m.mfa, m.source_detail, m.provenance), ('enforced', '198.51.100.0/24', 'manual'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_remote_method_saved').exists())
        self.assertEqual(row_of(self.a, 'Remote access MFA enforced').state, 'enabled_unverified')
        page = c.get(f'/threat-exposure/{self.a.pk}/remote/')
        self.assertContains(page, 'Staff VPN')
        self.assertContains(page, 'Remote access controls')

    def test_sensitive_source_detail_needs_the_permission(self):
        m = self.method(name='VPN', source_detail='198.51.100.0/24')
        l1 = make_tech('ra-l1', 'tech_l1')
        c = Client()
        c.force_login(l1)
        r = c.get(f'/threat-exposure/{self.a.pk}/remote/{m.pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, '198.51.100.0/24')
        r = c.post(f'/threat-exposure/{self.a.pk}/remote/{m.pk}/', self.method_post(name='VPN', source_detail='x'))
        self.assertEqual(r.status_code, 302)
        m.refresh_from_db()
        self.assertEqual(m.source_detail, '198.51.100.0/24')

    def test_approved_list_page(self):
        c = Client()
        c.force_login(self.su)
        url = f'/threat-exposure/{self.a.pk}/remote/approved/'
        self.assertEqual(c.get(url).status_code, 200)
        r = c.post(url, {'name': 'ScreenConnect', 'pattern': 'ScreenConnect', 'status': 'approved',
                         'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        t = ApprovedRemoteTool.objects.get(organization=self.a)
        self.assertEqual(t.pattern, 'screenconnect')
        self.assertEqual(c.post(url, {'name': 'Dup', 'pattern': 'screenconnect', 'status': 'approved'})
                         .status_code, 200)
        self.assertEqual(c.post(url, {'name': 'Short', 'pattern': 'ab', 'status': 'approved'}).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_remote_tool_list_saved').exists())

    def test_detect_and_review(self):
        conn = self.rmm()
        self.software(conn, 'PC-1', ['AnyDesk'])
        c = Client()
        c.force_login(self.su)
        self.assertEqual(c.post(f'/threat-exposure/{self.a.pk}/remote/detect/').status_code, 302)
        d = RemoteToolDetection.objects.get(organization=self.a)
        page = c.get(f'/threat-exposure/{self.a.pk}/remote/')
        self.assertContains(page, 'AnyDesk')
        self.assertContains(page, 'PC-1')
        url = f'/threat-exposure/{self.a.pk}/remote/detections/{d.pk}/'
        c.post(url, {'status': 'dismissed', 'review_note': ''})
        d.refresh_from_db()
        self.assertEqual(d.status, 'open')
        c.post(url, {'status': 'dismissed', 'review_note': 'Installer only, never used'})
        d.refresh_from_db()
        self.assertEqual((d.status, d.reviewed_by), ('dismissed', self.su))
        self.assertTrue(RemoteToolDetection.objects.filter(pk=d.pk).exists())

    def test_view_only_cannot_change(self):
        auditor = make_tech('ra-aud', 'auditor')
        c = Client()
        c.force_login(auditor)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/remote/').status_code, 200)
        self.assertEqual(c.post(f'/threat-exposure/{self.a.pk}/remote/new/', self.method_post()).status_code, 403)
        self.assertEqual(c.post(f'/threat-exposure/{self.a.pk}/remote/detect/').status_code, 403)

    def test_technician_scoped_to_a_never_sees_b(self):
        mb = self.method(org=self.b, name='B secret VPN')
        db = RemoteToolDetection.objects.create(organization=self.b, tool_key='anydesk', tool_name='AnyDesk',
                                                classification='undocumented')
        tech = make_tech('ra-scoped', 'tech_l2', orgs=[self.a])
        c = Client()
        c.force_login(tech)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/remote/').status_code, 200)
        self.assertNotContains(c.get(f'/threat-exposure/{self.a.pk}/remote/'), 'B secret VPN')
        for path in (f'/threat-exposure/{self.b.pk}/remote/', f'/threat-exposure/{self.b.pk}/remote/{mb.pk}/',
                     f'/threat-exposure/{self.a.pk}/remote/{mb.pk}/', f'/threat-exposure/{self.b.pk}/remote/approved/'):
            with self.subTest(path=path):
                self.assertEqual(c.get(path).status_code, 404)
        self.assertEqual(c.post(f'/threat-exposure/{self.a.pk}/remote/detections/{db.pk}/',
                                {'status': 'dismissed', 'review_note': 'x'}).status_code, 404)
        db.refresh_from_db()
        self.assertEqual(db.status, 'open')
