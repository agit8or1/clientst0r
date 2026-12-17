"""Characterization of the UniFi / Omada / Grandstream connection views (153.51).

Pins, per connection type, what each shared step does today: templates and
context of create / edit / detail / delete / import, flash messages, redirects,
the provider each test and sync builds from the stored credentials, the sync
result messages and the import bookkeeping. Written before the views were
consolidated and unchanged after. Permissions are covered separately by
integrations.tests_platform_ownership.
"""
from unittest import mock

from django.contrib.auth.models import User
from django.contrib.messages import constants, get_messages
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from psa.tests._base import TEST_MIDDLEWARE

from .models import GrandstreamConnection, OmadaConnection, UnifiConnection

SECRET = 'sekret-PASSWORD-123'
CACHED = {'sites': [{'name': 'HQ', 'devices': [{'mac': 'aa'}, {'mac': 'bb'}]},
                    {'name': 'Branch', 'devices': [{'mac': 'cc'}]}]}


def _url(name, pk=None):
    return reverse(f'integrations:{name}', args=[pk] if pk is not None else [])


_LEVELS = {constants.SUCCESS: 'success', constants.WARNING: 'warning', constants.ERROR: 'error'}


def _messages(response):
    return [(_LEVELS[m.level], str(m)) for m in get_messages(response.wsgi_request)]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class NetworkConnectionViewContractTests(TestCase):
    # kind, model, label, provider path, credentials, provider kwargs (beyond host/verify_ssl), sync noun
    FLAT = (
        ('omada', OmadaConnection, 'Omada', 'integrations.providers.omada.OmadaProvider',
         {'username': 'admin', 'password': SECRET}, {'username': 'admin', 'password': SECRET}, 'site(s)'),
        ('grandstream', GrandstreamConnection, 'Grandstream', 'integrations.providers.grandstream.GrandstreamProvider',
         {'api_key': SECRET}, {'api_key': SECRET}, 'network(s)'),
    )

    @classmethod
    def setUpTestData(cls):
        cls.root = User.objects.create_superuser('netc_root', 'netc@x.test', 'pw')

    def setUp(self):
        self.c = Client()
        self.c.force_login(self.root)
        s = self.c.session
        s['2fa_prompted'] = True
        s['global_view_mode'] = True
        s.save()

    def _clear(self, response):
        """Messages of `response`, then forget them (redirects are not followed)."""
        out = _messages(response)
        self.c.cookies.pop('messages', None)
        s = self.c.session
        s.pop('_messages', None)
        s.save()
        return out

    def _conn(self, model, creds, **kw):
        conn = model(organization=None, name=f'{model.__name__}-1', host='https://ctl.example.test',
                     verify_ssl=True, **kw)
        conn.set_credentials(creds)
        conn.save()
        return conn

    # -- create / edit / delete (UniFi, Omada, Grandstream) ----------------------
    def test_create_edit_delete_pages(self):
        cases = [('unifi', UnifiConnection, 'UniFi', {'username': 'u', 'password': SECRET})]
        cases += [(k, m, label, creds) for k, m, label, _p, creds, _kw, _n in self.FLAT]
        for kind, model, label, creds in cases:
            r = self.c.get(_url(f'{kind}_create'))
            self.assertEqual(r.status_code, 200)
            self.assertTemplateUsed(r, f'integrations/{kind}_form.html')
            self.assertEqual(r.context['action'], 'Create')
            self.assertNotIn('connection', r.context)

            conn = self._conn(model, creds)
            r = self.c.get(_url(f'{kind}_edit', conn.pk))
            self.assertTemplateUsed(r, f'integrations/{kind}_form.html')
            self.assertEqual(r.context['action'], 'Edit')
            self.assertEqual(r.context['connection'], conn)
            self.assertEqual(r.context['form'].instance, conn)

            r = self.c.get(_url(f'{kind}_delete', conn.pk))
            self.assertTemplateUsed(r, f'integrations/{kind}_confirm_delete.html')
            self.assertEqual(r.context['connection'], conn)
            r = self.c.post(_url(f'{kind}_delete', conn.pk))
            self.assertRedirects(r, _url('integration_list'), fetch_redirect_response=False)
            self.assertEqual(self._clear(r), [('success', f"{label} connection '{conn.name}' deleted.")])
            self.assertFalse(model.objects.filter(pk=conn.pk).exists())

    def test_create_and_edit_post(self):
        posts = {
            'omada': {'name': 'Om', 'host': 'https://omada.example.test:8043', 'username': 'admin',
                      'password': SECRET, 'is_active': 'on', 'sync_interval_minutes': 0},
            'grandstream': {'name': 'Gw', 'host': 'https://gwn.example.test', 'api_key': SECRET,
                            'is_active': 'on', 'sync_interval_minutes': 0},
        }
        for kind, model, label, *_ in self.FLAT:
            r = self.c.post(_url(f'{kind}_create'), posts[kind])
            conn = model.objects.get(name=posts[kind]['name'])
            self.assertRedirects(r, _url(f'{kind}_detail', conn.pk), fetch_redirect_response=False)
            self.assertEqual(self._clear(r), [('success', f"{label} connection '{conn.name}' created.")])
            edit = dict(posts[kind], name=posts[kind]['name'] + '2')
            r = self.c.post(_url(f'{kind}_edit', conn.pk), edit)
            self.assertRedirects(r, _url(f'{kind}_detail', conn.pk), fetch_redirect_response=False)
            self.assertEqual(self._clear(r), [('success', f"{label} connection '{edit['name']}' updated.")])
            r = self.c.post(_url(f'{kind}_create'), {'name': ''})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.context['form'].errors)

    # -- detail ------------------------------------------------------------------
    def test_detail(self):
        for kind, model, _label, _p, creds, *_ in self.FLAT:
            conn = self._conn(model, creds, cached_data=CACHED)
            r = self.c.get(_url(f'{kind}_detail', conn.pk))
            self.assertTemplateUsed(r, f'integrations/{kind}_detail.html')
            self.assertEqual(r.context['sites'], [{'name': 'HQ', 'devices': [{'mac': 'aa'}, {'mac': 'bb'}]},
                                                  {'name': 'Branch', 'devices': [{'mac': 'cc'}]}])
            self.assertEqual(r.context['total_devices'], 3)
            self.assertIn('site_rows', r.context)
            self.assertIn('site_customers', r.context)

    # -- test connection -----------------------------------------------------------
    def test_test_connection(self):
        for kind, model, _label, provider_path, creds, kwargs, _n in self.FLAT:
            conn = self._conn(model, creds)
            with mock.patch(provider_path) as provider_cls:
                provider_cls.return_value.test_connection.return_value = {'success': True, 'message': 'v5.1'}
                r = self.c.post(_url(f'{kind}_test', conn.pk))
            provider_cls.assert_called_once_with(host='https://ctl.example.test', verify_ssl=True, **kwargs)
            self.assertRedirects(r, _url(f'{kind}_detail', conn.pk), fetch_redirect_response=False)
            self.assertEqual(self._clear(r), [('success', 'Connected: v5.1')])
            with mock.patch(provider_path) as provider_cls:
                provider_cls.return_value.test_connection.return_value = {
                    'success': False, 'error': f'login refused for {SECRET}'}
                r = self.c.post(_url(f'{kind}_test', conn.pk))
            (level, text), = self._clear(r)
            self.assertEqual(level, 'error')
            self.assertTrue(text.startswith('Connection failed: login refused for '))
            self.assertNotIn(SECRET, text)
            with mock.patch(provider_path) as provider_cls:
                provider_cls.return_value.test_connection.return_value = {'success': False}
                r = self.c.post(_url(f'{kind}_test', conn.pk))
            self.assertEqual(self._clear(r), [('error', 'Connection failed: Unknown error')])
            self.assertEqual(self.c.get(_url(f'{kind}_test', conn.pk)).status_code, 405)

    # -- sync ------------------------------------------------------------------------
    def test_sync(self):
        for kind, model, _label, provider_path, creds, kwargs, noun in self.FLAT:
            conn = self._conn(model, creds, auto_sync_assets=True)
            outcomes = (
                ({'status': 'error', 'error': 'unreachable'}, ('error', 'Sync failed: unreachable')),
                ({'status': 'partial', 'site_count': 2, 'failed': 1},
                 ('warning', f'Synced 2 {noun}; 1 device(s) failed to import.')),
                ({'status': 'ok', 'site_count': 3}, ('success', f'Synced 3 {noun}.')),
            )
            for result, expected in outcomes:
                with mock.patch(provider_path) as provider_cls, \
                        mock.patch('integrations.network_assets.sync_flat_connection',
                                   return_value=result) as sync:
                    r = self.c.post(_url(f'{kind}_sync', conn.pk))
                provider_cls.assert_called_once_with(host='https://ctl.example.test', verify_ssl=True, **kwargs)
                self.assertEqual(sync.call_args.args, (conn, kind, provider_cls.return_value))
                self.assertEqual(sync.call_args.kwargs, {'import_assets': True})
                self.assertRedirects(r, _url(f'{kind}_detail', conn.pk), fetch_redirect_response=False)
                self.assertEqual(self._clear(r), [expected])

    # -- import assets -------------------------------------------------------------------
    def test_import_assets(self):
        for kind, model, _label, _p, creds, *_ in self.FLAT:
            conn = self._conn(model, creds, cached_data=CACHED)
            r = self.c.get(_url(f'{kind}_import_assets', conn.pk))
            self.assertTemplateUsed(r, f'integrations/{kind}_import_assets.html')
            self.assertEqual(r.context['all_devices'], [
                {'site_name': 'HQ', 'device': {'mac': 'aa'}}, {'site_name': 'HQ', 'device': {'mac': 'bb'}},
                {'site_name': 'Branch', 'device': {'mac': 'cc'}}])
            results = (
                ({'status': 'ok', 'created': 2, 'updated': 1, 'skipped': 0, 'failed': 0, 'issues': []},
                 ('success', 'Import complete: 2 created, 1 updated, 0 unchanged, 0 failed.')),
                ({'status': 'partial', 'created': 0, 'updated': 0, 'skipped': 1, 'failed': 2, 'issues': ['x'],
                  'skipped_sites': 1},
                 ('warning', 'Import complete: 0 created, 0 updated, 1 unchanged, 2 failed. 1 site(s) map to no '
                             'customer and were left unassigned — map them on this page.')),
            )
            for result, expected in results:
                with mock.patch('integrations.network_assets.import_flat_devices', return_value=result) as imp, \
                        mock.patch('integrations.health.record_sync') as record:
                    r = self.c.post(_url(f'{kind}_import_assets', conn.pk))
                self.assertEqual(imp.call_args.args, (conn, kind, CACHED))
                record.assert_called_once_with(mock.ANY, kind, status=result['status'], created=result['created'],
                                               updated=result['updated'], skipped=result['skipped'],
                                               failed=result['failed'], issues=result['issues'])
                self.assertRedirects(r, _url(f'{kind}_detail', conn.pk), fetch_redirect_response=False)
                self.assertEqual(self._clear(r), [expected])
                conn.refresh_from_db()
                self.assertIsNotNone(conn.last_asset_sync_at)
