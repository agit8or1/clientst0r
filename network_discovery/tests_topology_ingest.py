"""Topology from supplied data: upload validation, API scope, review queue,
strong-key matching, move history, module switch, customer isolation."""
from __future__ import annotations

import json
from datetime import timedelta

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from api.models import APIKey
from assets.models import Asset
from core.models import Organization, SystemSetting
from locations.models import Location
from network_discovery import topology_feeds as feeds
from network_discovery import topology_review as review
from network_discovery.models import (
    NetworkLink,
    SwitchPortEntry,
    TopologyFeed,
    TopologyMove,
    TopologyProposal,
)

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


def _turn_on(on=True):
    s = SystemSetting.get_settings()
    s.topology_ingest_enabled = on
    s.save()
    SystemSetting.forget_request_copy()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        _turn_on(True)
        self.org = Organization.objects.create(name='TopoCo', slug='topo-co')
        self.other = Organization.objects.create(name='Rival Topo', slug='rival-topo')
        self.loc = Location.objects.create(organization=self.org, name='HQ')
        self.other_loc = Location.objects.create(organization=self.other, name='Rival HQ')
        self.user = User.objects.create_user('topo-tech', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.ADMIN, is_active=True)
        self.switch = Asset.objects.create(organization=self.org, name='core-sw', asset_type='switch',
                                           serial_number='SN-SW-1', mac_address='AA-BB-CC-00-00-01')
        self.switch2 = Asset.objects.create(organization=self.org, name='edge-sw', asset_type='switch',
                                            serial_number='SN-SW-2')
        self.pc = Asset.objects.create(organization=self.org, name='pc-1', asset_type='workstation',
                                       mac_address='00-11-22-33-44-55', ip_address='10.0.0.5')
        self.c = Client()
        self.c.force_login(self.user)
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()

    def stage_ports(self, rows, as_of=None):
        return feeds.stage(organization=self.org, location=self.loc, kind='port', rows=rows,
                           source_kind='upload', source_label='t.csv', as_of=as_of or timezone.now())

    def url(self, name, org=None, loc=None):
        return f'/network-discovery/orgs/{(org or self.org).pk}/locations/{(loc or self.loc).pk}/{name}'


def _port(switch_serial='SN-SW-1', port='Gi1/0/1', mac='00-11-22-33-44-55', **kw):
    return {'switch_serial': switch_serial, 'port': port, 'mac': mac, **kw}


class UploadValidationTests(_Base):
    def post(self, name, content, kind='link', **extra):
        return self.c.post(self.url('topology-data/upload/'), {
            'kind': kind, 'file': SimpleUploadedFile(name, content), **extra})

    def test_csv_rows_are_staged_with_per_row_errors(self):
        csv = (b'local_serial,local_port,remote_name\n'
               b'SN-SW-1,Gi1/0/48,ap-1\n'
               b',Gi1/0/2,ap-2\n'                # no local device
               b'SN-SW-1,,ap-3\n')               # no local port
        self.post('n.csv', csv)
        feed = TopologyFeed.objects.get()
        self.assertEqual((feed.row_count, feed.accepted_count), (3, 1))
        self.assertEqual([e['row'] for e in feed.errors], [2, 3])
        self.assertIn('local device', feed.errors[0]['error'])

    def test_unknown_column_refuses_the_whole_file(self):
        self.post('n.csv', b'local_serial,bogus\nSN-SW-1,x\n')
        self.assertFalse(TopologyFeed.objects.exists())

    def test_bad_values_are_row_errors(self):
        feed = self.stage_ports([_port(mac='nope'), _port(vlan='9999'), _port(ip='1.2.3'), _port()])
        self.assertEqual(feed.accepted_count, 1)
        self.assertEqual(len(feed.errors), 3)

    def test_json_object_with_as_of(self):
        body = json.dumps({'as_of': '2026-12-01T10:00:00Z', 'rows': [_port()]}).encode()
        self.post('p.json', body, kind='port')
        feed = TopologyFeed.objects.get()
        self.assertEqual(feed.as_of.year, 2026)
        self.assertEqual(feed.as_of.month, 12)

    def test_future_as_of_refused(self):
        future = (timezone.now() + timedelta(days=2)).isoformat()
        self.post('p.json', json.dumps({'as_of': future, 'rows': [_port()]}).encode(), kind='port')
        self.assertFalse(TopologyFeed.objects.exists())

    def test_wrong_extension_empty_and_oversize_refused(self):
        self.post('n.txt', b'x')
        self.post('n.csv', b'   ')
        self.post('n.csv', b'a' * (feeds.MAX_FILE_BYTES + 1))
        self.assertFalse(TopologyFeed.objects.exists())

    def test_row_limit_refuses_file(self):
        rows = [_port()] * (feeds.MAX_ROWS['port'] + 1)
        with self.assertRaises(feeds.FeedRefused):
            feeds.parse_upload('port', 'p.json', json.dumps(rows).encode())

    def test_upload_changes_nothing_until_approved(self):
        self.post('n.csv', b'local_serial,local_port,remote_name\nSN-SW-1,Gi1/0/48,ap-1\n')
        self.assertEqual(TopologyProposal.objects.filter(status='pending').count(), 1)
        self.assertFalse(NetworkLink.objects.exists())

    def test_read_only_member_cannot_upload(self):
        ro = User.objects.create_user('topo-ro', password='pw')
        Membership.objects.create(user=ro, organization=self.org, role=Role.READONLY, is_active=True)
        c = Client()
        c.force_login(ro)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        c.post(self.url('topology-data/upload/'), {
            'kind': 'link', 'file': SimpleUploadedFile('n.csv', b'local_serial,local_port,remote_name\nSN-SW-1,1,x\n')})
        self.assertFalse(TopologyFeed.objects.exists())

    def test_sample_files_are_valid(self):
        for kind, name in (('link', 'topology_neighbours_sample.csv'), ('port', 'topology_ports_sample.csv')):
            raw = (django_settings.BASE_DIR / 'docs/examples/topology' / name).read_bytes()
            rows, _ = feeds.parse_upload(kind, name, raw)
            feed = feeds.stage(organization=self.org, location=self.loc, kind=kind, rows=rows,
                               source_kind='upload', source_label=name)
            self.assertEqual(feed.errors, [], name)


class MatchingAndReviewTests(_Base):
    def test_strong_key_match_by_serial_and_mac(self):
        feed = self.stage_ports([_port()])
        p = feed.proposals.get()
        self.assertEqual((p.primary_asset, p.primary_basis), (self.switch, 'serial'))
        self.assertEqual((p.peer_asset, p.peer_basis), (self.pc, 'mac'))
        self.assertFalse(p.is_weak)

    def test_name_only_match_is_flagged_and_not_bulk_approved(self):
        feed = self.stage_ports([{'switch_name': 'core-sw', 'port': 'Gi1/0/2', 'mac': 'AA-AA-AA-AA-AA-01'}])
        p = feed.proposals.get()
        self.assertEqual(p.primary_basis, 'name')
        self.assertTrue(p.is_weak)
        counts = review.approve([p], self.user)
        self.assertEqual(counts, {'approved': 0, 'moves': 0, 'skipped': 1})
        self.assertFalse(SwitchPortEntry.objects.exists())
        counts = review.approve([p], self.user, confirm_weak=True)
        self.assertEqual(counts['approved'], 1)

    def test_unknown_reporting_device_cannot_be_approved(self):
        p = self.stage_ports([{'switch_serial': 'NOPE', 'port': '1', 'mac': 'AA-AA-AA-AA-AA-02'}]).proposals.get()
        self.assertFalse(p.is_applicable)
        self.assertEqual(review.approve([p], self.user, confirm_weak=True)['approved'], 0)

    def test_ambiguous_key_is_not_matched(self):
        Asset.objects.create(organization=self.org, name='dup', asset_type='switch', serial_number='SN-SW-1')
        p = self.stage_ports([_port()]).proposals.get()
        self.assertIsNone(p.primary_asset)
        self.assertEqual(p.primary_basis, 'ambiguous')

    def test_other_customers_assets_are_never_matched(self):
        Asset.objects.create(organization=self.other, name='x', asset_type='switch', serial_number='SN-OTHER')
        p = self.stage_ports([_port(switch_serial='SN-OTHER')]).proposals.get()
        self.assertIsNone(p.primary_asset)

    def test_preview_changes_nothing_and_approve_applies_with_source(self):
        feed = self.stage_ports([_port()], as_of=timezone.now() - timedelta(hours=3))
        p = feed.proposals.get()
        data = {'ids': [p.pk]}
        r = self.c.post(self.url('topology-data/review/decide/'), {**data, 'action': 'preview'})
        self.assertContains(r, 'add port entry')
        self.assertFalse(SwitchPortEntry.objects.exists())
        self.c.post(self.url('topology-data/review/decide/'), {**data, 'action': 'approve'})
        entry = SwitchPortEntry.objects.get()
        self.assertEqual(entry.device_asset, self.pc)
        self.assertIn('t.csv', entry.source_label)
        self.assertEqual(entry.last_seen_at, feed.as_of)
        p.refresh_from_db()
        self.assertEqual((p.status, p.decided_by), ('approved', self.user))

    def test_reject_applies_nothing(self):
        p = self.stage_ports([_port()]).proposals.get()
        self.c.post(self.url('topology-data/review/decide/'), {'ids': [p.pk], 'action': 'reject', 'note': 'wrong'})
        p.refresh_from_db()
        self.assertEqual(p.status, 'rejected')
        self.assertFalse(SwitchPortEntry.objects.exists())

    def test_approving_links(self):
        feed = feeds.stage(organization=self.org, location=self.loc, kind='link', source_kind='upload',
                           source_label='n.csv', rows=[{'local_serial': 'SN-SW-1', 'local_port': 'Gi1/0/48',
                                                        'remote_serial': 'SN-SW-2', 'remote_port': 'Gi1/0/1',
                                                        'remote_name': 'edge-sw', 'protocol': 'lldp'}])
        review.approve(list(feed.proposals.all()), self.user)
        link = NetworkLink.objects.get()
        self.assertEqual((link.local_asset, link.remote_asset, link.source), (self.switch, self.switch2, 'lldp'))
        self.assertEqual(link.source_label, 'File upload: n.csv')

    def test_decided_proposal_cannot_be_reapplied(self):
        p = self.stage_ports([_port()]).proposals.get()
        review.approve([p], self.user)
        self.assertEqual(review.approve([p], self.user)['approved'], 0)


class MoveHistoryTests(_Base):
    def approve_snapshot(self, port, hours_ago, switch='SN-SW-1'):
        feed = self.stage_ports([_port(switch_serial=switch, port=port)],
                                as_of=timezone.now() - timedelta(hours=hours_ago))
        return review.approve(list(feed.proposals.all()), self.user)

    def test_port_change_between_snapshots_records_a_move(self):
        self.approve_snapshot('Gi1/0/1', 5)
        counts = self.approve_snapshot('Gi1/0/9', 1, switch='SN-SW-2')
        self.assertEqual(counts['moves'], 1)
        move = TopologyMove.objects.get()
        self.assertEqual((move.device_asset, move.from_switch, move.from_port),
                         (self.pc, self.switch, 'Gi1/0/1'))
        self.assertEqual((move.to_switch, move.to_port), (self.switch2, 'Gi1/0/9'))
        self.assertIn('t.csv', move.source_label)
        self.assertEqual(SwitchPortEntry.objects.filter(mac_address='00-11-22-33-44-55').count(), 1)

    def test_same_port_again_is_not_a_move(self):
        self.approve_snapshot('Gi1/0/1', 5)
        self.approve_snapshot('Gi1/0/1', 1)
        self.assertFalse(TopologyMove.objects.exists())

    def test_older_snapshot_never_rewrites_history(self):
        self.approve_snapshot('Gi1/0/1', 1)
        self.approve_snapshot('Gi1/0/9', 5)
        self.assertFalse(TopologyMove.objects.exists())

    def test_uplink_is_not_a_move(self):
        for i in range(review.UPLINK_MAC_THRESHOLD):
            self.stage_and_approve(f'AA-00-00-00-00-{i:02X}', 'Gi1/0/24', 6)
        self.approve_snapshot('Gi1/0/24', 5)
        self.approve_snapshot('Gi1/0/3', 1)
        self.assertFalse(TopologyMove.objects.exists())

    def stage_and_approve(self, mac, port, hours_ago):
        feed = self.stage_ports([_port(port=port, mac=mac)], as_of=timezone.now() - timedelta(hours=hours_ago))
        review.approve(list(feed.proposals.all()), self.user)

    def test_move_shows_on_asset_and_topology_pages(self):
        self.approve_snapshot('Gi1/0/1', 5)
        self.approve_snapshot('Gi1/0/9', 1, switch='SN-SW-2')
        page = self.c.get(f'/assets/{self.pc.pk}/')
        self.assertContains(page, 'asset-topology')
        self.assertContains(page, 'Gi1/0/9')
        self.assertContains(self.c.get(self.url('topology/')), 'Recent device moves')


class ModuleSwitchTests(_Base):
    def test_off_hides_every_page_and_refuses_upload(self):
        _turn_on(False)
        for suffix in ('topology/', 'port-map/', 'topology-data/', 'topology-data/review/'):
            self.assertEqual(self.c.get(self.url(suffix)).status_code, 404, suffix)
        r = self.c.post(self.url('topology-data/upload/'), {
            'kind': 'link', 'file': SimpleUploadedFile('n.csv', b'local_serial,local_port,remote_name\nSN-SW-1,1,x\n')})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(TopologyFeed.objects.exists())

    def test_sample_downloads_follow_the_switch(self):
        self.assertEqual(self.c.get('/network-discovery/samples/ports.csv').status_code, 200)
        _turn_on(False)
        self.assertEqual(self.c.get('/network-discovery/samples/ports.csv').status_code, 404)

    def test_off_by_default(self):
        SystemSetting.objects.all().delete()
        SystemSetting.forget_request_copy()
        self.assertFalse(SystemSetting.get_settings().topology_ingest_enabled)

    def test_off_asset_page_has_no_topology_panel(self):
        self.stage_and_apply = review.approve(list(self.stage_ports([_port()]).proposals.all()), self.user)
        self.assertContains(self.c.get(f'/assets/{self.pc.pk}/'), 'asset-topology')
        _turn_on(False)
        self.assertNotContains(self.c.get(f'/assets/{self.pc.pk}/'), 'asset-topology')

    def test_off_collector_topology_is_not_staged(self):
        from network_discovery.models import DiscoverySite
        _site, key = DiscoverySite.register(organization=self.org, location=self.loc, name='c')
        _turn_on(False)
        payload = {'devices': [], 'neighbours': [{'local_serial': 'SN-SW-1', 'local_port': '1', 'remote_name': 'x'}]}
        r = self.c.post('/network-discovery/collector/results/', json.dumps(payload),
                        content_type='application/json', HTTP_X_DISCOVERY_KEY=key)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(TopologyFeed.objects.exists())
        _turn_on(True)
        cache.clear()
        from django.core.cache import caches
        caches['ratelimit'].clear()
        r = self.c.post('/network-discovery/collector/results/', json.dumps(payload),
                        content_type='application/json', HTTP_X_DISCOVERY_KEY=key)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(TopologyProposal.objects.filter(status='pending').count(), 1)
        self.assertFalse(NetworkLink.objects.exists())

    def test_only_superusers_reach_the_switch_page(self):
        self.assertEqual(self.c.get('/network-discovery/settings/topology/').status_code, 302)
        su = User.objects.create_superuser('topo-su', password='pw')
        c = Client()
        c.force_login(su)
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        _turn_on(False)
        self.assertEqual(c.get('/network-discovery/settings/topology/').status_code, 200)
        c.post('/network-discovery/settings/topology/', {'enabled': 'on'})
        SystemSetting.forget_request_copy()
        self.assertTrue(SystemSetting.get_settings().topology_ingest_enabled)


class IsolationTests(_Base):
    def test_other_customers_pages_are_404(self):
        for suffix in ('topology-data/', 'topology-data/review/'):
            self.assertEqual(self.c.get(self.url(suffix, self.other, self.other_loc)).status_code, 404)
        r = self.c.post(self.url('topology-data/upload/', self.other, self.other_loc), {
            'kind': 'link', 'file': SimpleUploadedFile('n.csv', b'local_serial,local_port,remote_name\nx,1,y\n')})
        self.assertEqual(r.status_code, 404)

    def test_cannot_decide_another_customers_proposals(self):
        mine = self.stage_ports([_port()]).proposals.get()
        other_asset = Asset.objects.create(organization=self.other, name='o-sw', asset_type='switch',
                                           serial_number='SN-O')
        theirs = feeds.stage(organization=self.other, location=self.other_loc, kind='port',
                             rows=[{'switch_serial': 'SN-O', 'port': '1', 'mac': 'AA-AA-AA-AA-AA-09'}],
                             source_kind='upload', source_label='o.csv').proposals.get()
        self.assertEqual(theirs.primary_asset, other_asset)
        self.c.post(self.url('topology-data/review/decide/'), {'ids': [mine.pk, theirs.pk], 'action': 'approve'})
        theirs.refresh_from_db()
        self.assertEqual(theirs.status, 'pending')
        self.assertFalse(SwitchPortEntry.objects.filter(organization=self.other).exists())


class ApiTests(_Base):
    def key(self, scopes, role=Role.ADMIN):
        _, plain = APIKey.create_key(self.org, self.user, 'topo', role=role, resource_scopes=scopes)
        return Client(HTTP_AUTHORIZATION=f'Bearer {plain}')

    def api(self, org=None, loc=None, endpoint='ports'):
        return f'/api/topology/v1/organizations/{(org or self.org).pk}/locations/{(loc or self.loc).pk}/{endpoint}/'

    def push(self, c, rows=None, **kw):
        return c.post(self.api(**kw), json.dumps({'rows': rows if rows is not None else [_port()]}),
                      content_type='application/json')

    def test_write_scope_stages_rows_for_review(self):
        r = self.push(self.key({'topology': 'write'}))
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(r.json()['status'], 'staged_for_review')
        feed = TopologyFeed.objects.get()
        self.assertEqual(feed.source_kind, 'api')
        self.assertFalse(SwitchPortEntry.objects.exists())

    def test_read_scope_cannot_push_but_can_read_schema(self):
        c = self.key({'topology': 'read'})
        self.assertEqual(self.push(c).status_code, 403)
        self.assertEqual(c.get('/api/topology/v1/').status_code, 200)

    def test_other_resource_scope_and_unrestricted_keys_refused(self):
        self.assertEqual(self.push(self.key({'assets': 'write'})).status_code, 403)
        self.assertEqual(self.push(self.key(None)).status_code, 403)

    def test_read_only_level_cannot_push(self):
        self.assertEqual(self.push(self.key({'topology': 'write'}, role=Role.READONLY)).status_code, 403)

    def test_no_key_and_session_refused(self):
        self.assertIn(Client().post(self.api(), '{}', content_type='application/json').status_code, (401, 403))
        self.assertIn(self.c.post(self.api(), '{}', content_type='application/json').status_code, (401, 403))

    def test_other_customer_is_404(self):
        c = self.key({'topology': 'write'})
        self.assertEqual(self.push(c, org=self.other, loc=self.other_loc).status_code, 404)
        self.assertEqual(self.push(c, loc=self.other_loc).status_code, 404)
        self.assertFalse(TopologyFeed.objects.exists())

    def test_module_off_refuses_api(self):
        c = self.key({'topology': 'write'})
        _turn_on(False)
        self.assertEqual(self.push(c).status_code, 404)
        self.assertEqual(c.get('/api/topology/v1/').status_code, 404)
        self.assertFalse(TopologyFeed.objects.exists())

    def test_bad_body_and_row_errors(self):
        c = self.key({'topology': 'write'})
        r = c.post(self.api(), json.dumps({'rows': 'x'}), content_type='application/json')
        self.assertEqual(r.status_code, 400)
        r = self.push(c, rows=[_port(), {'port': '1'}])
        self.assertEqual(r.json()['accepted'], 1)
        self.assertEqual(r.json()['errors'][0]['row'], 2)


class UpgradeKeepsExistingTopologyTests(TestCase):
    """0006: an install that already had topology records keeps the pages on."""

    def _run(self):
        import importlib
        from django.apps import apps
        mod = importlib.import_module('network_discovery.migrations.0006_topology_keep_existing_on')
        mod.keep_existing_on(apps, None)
        SystemSetting.forget_request_copy()
        return SystemSetting.get_settings().topology_ingest_enabled

    def test_no_existing_data_stays_off(self):
        _turn_on(False)
        self.assertFalse(self._run())

    def test_existing_port_entries_turn_it_on(self):
        from network_discovery.models import SwitchPortEntry
        _turn_on(False)
        org = Organization.objects.create(name='Old Topo', slug='old-topo')
        loc = Location.objects.create(organization=org, name='HQ')
        sw = Asset.objects.create(organization=org, name='old-sw', asset_type='switch')
        fields = {f.name for f in SwitchPortEntry._meta.get_fields()}
        kw = {'organization': org, 'location': loc, 'switch_asset': sw, 'port_name': 'Gi1/0/1', 'mac_address': '00-11-22-33-44-66', 'last_seen_at': timezone.now()}
        SwitchPortEntry.objects.create(**{k: v for k, v in kw.items() if k in fields})
        self.assertTrue(self._run())
