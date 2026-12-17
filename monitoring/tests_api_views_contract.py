"""Characterization of monitoring/api_views.py responses (153.52).

Written against the code before consolidation: every status code, JSON key
(in order) and error message of the rack, board and patch-panel JSON endpoints
must stay byte-compatible.
"""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import resolve, reverse

from accounts.tests_authz_117_49 import _client
from accounts.tests_authz_explicit_grants import PW
from accounts.tests_roles_access import TEST_MIDDLEWARE
from core.models import Organization

User = get_user_model()
JSON = 'application/json'


def _body(r):
    """Decoded JSON with key order checked by the caller via list(...)."""
    return json.loads(r.content)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MonitoringApiContractTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from assets.models import Asset
        from monitoring.models import Rack, RackDevice, RackResource
        cls.a = Organization.objects.create(name='C153 Alpha', slug='c153-alpha')
        cls.b = Organization.objects.create(name='C153 Bravo', slug='c153-bravo')
        cls.root = User.objects.create_superuser('c153_root', 'c153root@example.com', PW)
        cls.rack = Rack.objects.create(organization=cls.a, name='c153-rack', units=12)
        cls.rack_b = Rack.objects.create(organization=cls.b, name='c153-rack-b', units=12)
        cls.asset = Asset.objects.create(organization=cls.a, name='c153-sw', asset_type='switch')
        cls.dev = RackDevice.objects.create(rack=cls.rack, name='c153-dev', start_unit=1, units=2, color='#111111')
        cls.dev2 = RackDevice.objects.create(rack=cls.rack, name='c153-dev2', start_unit=5, units=1)
        cls.dev_b = RackDevice.objects.create(rack=cls.rack_b, name='c153-dev-b', start_unit=1)
        cls.panel = RackResource.objects.create(rack=cls.rack, name='c153-pp', resource_type='patch_panel',
                                                port_count=4)
        cls.panel_b = RackResource.objects.create(rack=cls.rack_b, name='c153-pp-b',
                                                  resource_type='patch_panel', port_count=4)

    def setUp(self):
        self.c = _client(self.root, self.a)

    def _post(self, name, args, data, content_type=JSON):
        body = data if isinstance(data, str) else json.dumps(data)
        return self.c.post(reverse(f'monitoring:{name}', args=args), body, content_type=content_type)

    def _patch(self, name, args, data):
        body = data if isinstance(data, str) else json.dumps(data)
        return self.c.patch(reverse(f'monitoring:{name}', args=args), body, content_type=JSON)

    def assertJson(self, r, status, expected):
        self.assertEqual(r.status_code, status, r.content[:300])
        got = _body(r)
        self.assertEqual(got, expected)
        self.assertEqual(list(got), list(expected), 'key order')

    def _err(self, msg):
        return {'success': False, 'error': msg}

    # -- rack device position ------------------------------------------------
    def test_update_position(self):
        n = 'api_update_rack_device_position'
        self.assertJson(self._post(n, [self.dev.pk], {'start_unit': 8, 'units': 3}), 200, {
            'success': True, 'device': {'id': self.dev.pk, 'name': 'c153-dev', 'start_unit': 8, 'units': 3,
                                        'end_unit': 10, 'color': '#111111'}})
        self.assertJson(self._post(n, [self.dev.pk], {'start_unit': 1}, content_type='text/plain'), 400,
                        {'error': 'JSON required'})
        self.assertJson(self._post(n, [self.dev.pk], 'not json'), 400, self._err('Invalid JSON in request body'))
        self.assertJson(self._post(n, [self.dev.pk], {'units': 'x'}), 400, self._err('Invalid value'))
        self.assertJson(self._post(n, [self.dev.pk], {'units': 0}), 400,
                        self._err('Device must be at least 1U in height'))
        self.assertJson(self._post(n, [self.dev.pk], {'start_unit': 0}), 400,
                        self._err('Start unit must be at least 1'))
        self.assertJson(self._post(n, [self.dev.pk], {'start_unit': 12, 'units': 2}), 400,
                        self._err('Device extends beyond rack capacity (U12)'))
        self.assertJson(self._post(n, [self.dev.pk], {'start_unit': 4, 'units': 2}), 400,
                        self._err('Device overlaps with "c153-dev2" at U5-U5'))
        self.assertEqual(self._post(n, [self.dev_b.pk], {'start_unit': 3}).status_code, 404)

    def test_unexpected_error_is_json_500(self):
        with mock.patch('monitoring.models.RackDevice.save', side_effect=RuntimeError('db down')), \
                self.assertLogs('monitoring', 'ERROR'):
            r = self._post('api_update_rack_device_position', [self.dev.pk], {'start_unit': 9})
        self.assertJson(r, 500, self._err('An error occurred'))

    # -- rack device detail ----------------------------------------------------
    def test_device_detail_patch_and_delete(self):
        n = 'api_rack_device_detail'
        r = self._patch(n, [self.dev.pk], {'name': 'renamed', 'notes': 'n', 'asset_id': self.asset.pk})
        self.assertJson(r, 200, {'success': True, 'device': {
            'id': self.dev.pk, 'name': 'renamed', 'color': '#111111', 'power_draw_watts': None, 'notes': 'n',
            'start_unit': 1, 'units': 2, 'asset_id': self.asset.pk, 'asset_name': 'c153-sw'}})
        self.assertJson(self._patch(n, [self.dev.pk], 'nope'), 400, self._err('Invalid JSON in request body'))
        # A bad field value fails on save: this endpoint reports it as a 500.
        with self.assertLogs('monitoring', 'ERROR'):
            self.assertJson(self._patch(n, [self.dev.pk], {'start_unit': 'abc'}), 500,
                            self._err('An error occurred'))
        self.assertEqual(self._patch(n, [self.dev_b.pk], {'name': 'x'}).status_code, 404)
        r = self.c.delete(reverse(f'monitoring:{n}', args=[self.dev2.pk]))
        self.assertJson(r, 200, {'success': True, 'deleted': 'c153-dev2'})

    # -- create ------------------------------------------------------------------
    def test_create_device(self):
        n = 'api_create_rack_device'
        self.assertJson(self._post(n, [self.rack.pk], {'start_unit': 3}, content_type='text/plain'), 400,
                        {'error': 'JSON required'})
        self.assertJson(self._post(n, [self.rack.pk], '{'), 400, self._err('Invalid JSON in request body'))
        self.assertJson(self._post(n, [self.rack.pk], {'start_unit': 3}), 400, self._err('asset_id is required'))
        self.assertJson(self._post(n, [self.rack.pk], {'asset_id': self.asset.pk, 'start_unit': 'x'}), 400,
                        self._err('Invalid value'))
        self.assertJson(self._post(n, [self.rack.pk], {'asset_id': self.asset.pk, 'start_unit': 12, 'units': 2}),
                        400, self._err('Device position (U12-U13) is outside rack bounds (U1-U12)'))
        self.assertJson(self._post(n, [self.rack.pk], {'asset_id': self.asset.pk, 'start_unit': 2}), 400,
                        self._err('Position overlaps with "c153-dev" at U1-U2'))
        r = self._post(n, [self.rack.pk], {'asset_id': self.asset.pk, 'start_unit': 8})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(_body(r)), ['success', 'device'])
        self.assertEqual(_body(r)['device']['start_unit'], 8)
        self.assertIsNone(_body(r)['device']['board_position_x'])
        r = self._post(n, [self.rack.pk], {'asset_id': self.asset.pk, 'board_position_x': 40})
        self.assertEqual(_body(r)['device']['start_unit'], 2)
        self.assertEqual(_body(r)['device']['board_width'], 150)
        self.assertEqual(self._post(n, [self.rack_b.pk], {'asset_id': self.asset.pk, 'start_unit': 9}).status_code,
                         404)

    # -- board positions -----------------------------------------------------------
    def test_board_positions(self):
        dn, rn = 'api_update_device_board_position', 'api_update_resource_board_position'
        self.assertJson(self._post(dn, [self.dev.pk], {'x': 10, 'y': 20, 'width': 30, 'height': 40}), 200, {
            'success': True, 'device': {'id': self.dev.pk, 'name': 'c153-dev', 'x': 10, 'y': 20,
                                        'width': 30, 'height': 40}})
        self.assertJson(self._post(rn, [self.panel.pk], {'x': 1}), 200, {
            'success': True, 'resource': {'id': self.panel.pk, 'name': 'c153-pp', 'resource_type': 'patch_panel',
                                          'x': 1, 'y': 0, 'width': 100, 'height': 100}})
        for n, pk in ((dn, self.dev.pk), (rn, self.panel.pk)):
            self.assertJson(self._post(n, [pk], {'x': 1}, content_type='text/plain'), 400, {'error': 'JSON required'})
            self.assertJson(self._post(n, [pk], '['), 400, self._err('Invalid JSON in request body'))
            self.assertJson(self._post(n, [pk], {'x': 'left'}), 400, self._err('Invalid value'))
            self.assertJson(self._post(n, [pk], {'x': -1}), 400, self._err('Invalid position or dimensions'))
            self.assertJson(self._post(n, [pk], {'width': 0}), 400, self._err('Invalid position or dimensions'))
        self.assertEqual(self._post(dn, [self.dev_b.pk], {'x': 1}).status_code, 404)
        self.assertEqual(self._post(rn, [self.panel_b.pk], {'x': 1}).status_code, 404)

    # -- patch panel ports -----------------------------------------------------------
    def test_patch_panel_ports(self):
        cn, dn, un = 'api_patch_panel_port_connect', 'api_patch_panel_port_disconnect', 'api_patch_panel_port_update'
        self.assertJson(self._post(dn, [self.panel.pk, 1], {}), 400,
                        self._err('Patch panel has no port configuration'))
        self.assertJson(self._post(cn, [self.panel.pk, 9], {}), 400,
                        self._err('Invalid port number. Must be between 1 and 4'))
        self.assertJson(self._post(cn, [self.panel.pk, 1], {}, content_type='text/plain'), 400,
                        {'error': 'JSON required'})
        self.assertJson(self._post(cn, [self.panel.pk, 1], 'x'), 400, self._err('Invalid JSON in request body'))
        self.assertJson(self._post(cn, [self.panel.pk, 2], {'connected_to': 'Room 1', 'notes': 'n'}), 200, {
            'success': True, 'port': {'port_number': 2, 'label': 'Port 2', 'status': 'in-use',
                                      'connected_to': 'Room 1', 'cable_color': '#0d6efd', 'notes': 'n'}})
        self.assertJson(self._patch(un, [self.panel.pk, 2], {'label': 'Desk', 'status': 'ignored'}), 200, {
            'success': True, 'port': {'port_number': 2, 'label': 'Desk', 'status': 'in-use',
                                      'connected_to': 'Room 1', 'cable_color': '#0d6efd', 'notes': 'n'}})
        self.assertJson(self._patch(un, [self.panel.pk, 3], {'label': 'x'}), 400, self._err('Invalid port number'))
        self.assertJson(self._patch(un, [self.panel.pk, 1], '{'), 400, self._err('Invalid JSON in request body'))
        self.assertJson(self._post(dn, [self.panel.pk, 3], {}), 400, self._err('Invalid port number'))
        self.assertJson(self._post(dn, [self.panel.pk, 2], {}), 200, {
            'success': True, 'port': {'port_number': 2, 'label': 'Desk', 'status': 'available',
                                      'connected_to': None, 'cable_color': '#0d6efd', 'notes': ''}})
        self.assertJson(self._post(dn, [self.panel.pk, 2], {}, content_type='text/plain'), 400,
                        {'error': 'JSON required'})
        self.assertEqual(self._post(cn, [self.panel_b.pk, 1], {}).status_code, 404)
        self.assertEqual(self._patch(un, [self.panel_b.pk, 1], {}).status_code, 404)

    def test_patch_panel_ports_list_name_resolves_to_patch_panel_view(self):
        """`api/patch-panels/<pk>/ports/` is declared twice in monitoring/urls.py; the first
        declaration (patch_panel_views.patch_panel_api_ports) always serves it."""
        from monitoring import patch_panel_views
        path = reverse('monitoring:api_patch_panel_ports_list', args=[self.panel.pk])
        self.assertEqual(path, reverse('monitoring:patch_panel_api_ports', args=[self.panel.pk]))
        self.assertIs(resolve(path).func, patch_panel_views.patch_panel_api_ports)

    # -- rack device ports (asset) ---------------------------------------------------------
    def test_rack_device_port_update(self):
        n = 'api_rack_device_port_update'
        self.assertJson(self._patch(n, [self.dev2.pk, 1], {}), 404, self._err('No linked asset'))
        type(self.dev).objects.filter(pk=self.dev.pk).update(asset=self.asset)
        self.assertJson(self._patch(n, [self.dev.pk, 1], '{'), 400, self._err('Invalid JSON'))
        self.assertJson(self._patch(n, [self.dev.pk, 2], {'vlan': '10', 'bogus': 1}), 200, {
            'success': True, 'port': {'port_number': 2, 'description': 'Port 2', 'type': 'access', 'vlan': '10',
                                      'speed': '', 'status': 'inactive', 'connected_to': '', 'notes': ''}})
        self.assertJson(self._patch(n, [self.dev.pk, 0], {}), 400, self._err('Invalid port number'))
        self.assertEqual(self._patch(n, [self.dev_b.pk, 1], {}).status_code, 404)
