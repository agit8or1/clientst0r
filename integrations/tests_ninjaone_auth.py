"""63.20: NinjaOne sign-in. The provider exchanges the stored client ID and
secret for an access token (client credentials grant, or the refresh token
grant when a refresh token is stored) at POST {region}/ws/oauth/token, per
NinjaOne's public API documentation, and sends it as a Bearer token. No real
NinjaOne tenant is called: the token endpoint and the API are mocked."""
from unittest import mock

from django.test import TestCase, override_settings

from core.models import Organization

from .models import RMMConnection
from .providers.base import AuthenticationError
from .providers.rmm.ninjaone import NinjaOneProvider


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.exceptions.HTTPError(f'{self.status_code}')


def _conn(org, creds):
    conn = RMMConnection.objects.create(organization=org, provider_type='ninjaone', name='Ninja',
                                        base_url='https://ninja.example.test',
                                        customer_scope=RMMConnection.CUSTOMER_SCOPE_SINGLE)
    conn.set_credentials(creds)
    conn.save()
    return conn


class NinjaOneTokenTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Alpha', slug='alpha')

    def _provider(self, creds, token_responses, api_response=None):
        p = NinjaOneProvider(_conn(self.org, creds))
        post = mock.Mock(side_effect=list(token_responses))
        req = mock.Mock(return_value=api_response or _Resp(200, [{'id': 1}]))
        p.session.post = post
        p.session.request = req
        return p, post, req

    def test_client_credentials_grant_then_bearer(self):
        p, post, req = self._provider(
            {'client_id': 'cid', 'client_secret': 'csecret'},
            [_Resp(200, {'access_token': 'tok-1', 'expires_in': 3600, 'token_type': 'Bearer'})])
        self.assertTrue(p.test_connection())
        url = post.call_args.args[0]
        self.assertEqual(url, 'https://ninja.example.test/ws/oauth/token')
        data = post.call_args.kwargs['data']
        self.assertEqual(data, {'grant_type': 'client_credentials', 'client_id': 'cid',
                                'client_secret': 'csecret', 'scope': 'monitoring'})
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertEqual(post.call_args.kwargs['headers']['Content-Type'], 'application/x-www-form-urlencoded')
        self.assertIsNotNone(post.call_args.kwargs['timeout'])
        self.assertEqual(req.call_args.kwargs['headers']['Authorization'], 'Bearer tok-1')

    def test_token_reused_until_expiry(self):
        p, post, req = self._provider(
            {'client_id': 'cid', 'client_secret': 's'},
            [_Resp(200, {'access_token': 'tok-1', 'expires_in': 3600}),
             _Resp(200, {'access_token': 'tok-2', 'expires_in': 3600})])
        p._make_request('GET', '/v2/devices')
        p._make_request('GET', '/v2/organizations')
        self.assertEqual(post.call_count, 1)
        p._token_expires_at = 0  # expired
        p._make_request('GET', '/v2/devices')
        self.assertEqual(post.call_count, 2)
        self.assertEqual(req.call_args.kwargs['headers']['Authorization'], 'Bearer tok-2')

    def test_refresh_token_grant_and_rotation_is_stored(self):
        p, post, _ = self._provider(
            {'client_id': 'cid', 'client_secret': 's', 'refresh_token': 'r-old'},
            [_Resp(200, {'access_token': 'tok', 'expires_in': 3600, 'refresh_token': 'r-new'})])
        p._make_request('GET', '/v2/devices')
        self.assertEqual(post.call_args.kwargs['data'],
                         {'grant_type': 'refresh_token', 'client_id': 'cid', 'client_secret': 's',
                          'refresh_token': 'r-old'})
        stored = RMMConnection.objects.get(pk=p.connection.pk).get_credentials()
        self.assertEqual(stored['refresh_token'], 'r-new')
        self.assertEqual(stored['client_secret'], 's')
        self.assertNotIn('access_token', stored)

    def test_refused_sign_in_names_the_error_not_the_secret(self):
        p, post, req = self._provider(
            {'client_id': 'cid', 'client_secret': 'very-secret-value'},
            [_Resp(401, {'error': 'invalid_client', 'error_description': 'very-secret-value echoed'})])
        with self.assertRaises(AuthenticationError) as ctx:
            p._make_request('GET', '/v2/devices')
        self.assertIn('invalid_client', str(ctx.exception))
        self.assertNotIn('very-secret-value', str(ctx.exception))
        req.assert_not_called()

    def test_non_json_token_response_is_refused(self):
        p, _, req = self._provider({'client_id': 'cid', 'client_secret': 's'},
                                   [_Resp(200, ValueError('not json'))])
        with self.assertRaises(AuthenticationError):
            p._make_request('GET', '/v2/devices')
        req.assert_not_called()

    def test_legacy_access_token_only_still_works(self):
        p, post, req = self._provider({'access_token': 'legacy'}, [])
        p._make_request('GET', '/v2/devices')
        post.assert_not_called()
        self.assertEqual(req.call_args.kwargs['headers']['Authorization'], 'Bearer legacy')

    def test_nothing_configured_fails_closed(self):
        p, post, req = self._provider({}, [])
        with self.assertRaises(AuthenticationError):
            p._make_request('GET', '/v2/devices')
        post.assert_not_called()
        req.assert_not_called()

    def test_list_devices_end_to_end_with_token(self):
        p = NinjaOneProvider(_conn(self.org, {'client_id': 'cid', 'client_secret': 's'}))
        p.session.post = mock.Mock(return_value=_Resp(200, {'access_token': 'tok', 'expires_in': 3600}))

        def api(method, url, **kw):
            self.assertEqual(kw['headers']['Authorization'], 'Bearer tok')
            if url.endswith('/v2/devices-detailed') and 'after' not in kw.get('params', {}):
                return _Resp(200, [{'id': 7, 'systemName': 'PC-7', 'nodeClass': 'WINDOWS_WORKSTATION',
                                    'organizationId': 1}])
            return _Resp(200, [])
        p.session.request = mock.Mock(side_effect=api)
        devices = p.list_devices()
        self.assertEqual([d['external_id'] for d in devices], ['7'])
        self.assertEqual(p.session.post.call_count, 1)


class NinjaOneFormTests(TestCase):
    def test_refresh_token_is_optional(self):
        from .provider_catalog import RMM
        spec = RMM.get('ninjaone')
        self.assertNotIn('ninja_refresh_token', spec.required)
        self.assertIn('ninja_client_id', spec.required)
        self.assertIn('ninja_client_secret', spec.required)


@override_settings(MIDDLEWARE=[m for m in __import__('django.conf', fromlist=['settings']).settings.MIDDLEWARE
                               if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m],
                   SECURE_SSL_REDIRECT=False)
class NinjaOneClearRefreshTokenTests(TestCase):
    """The edit screen can clear a stored refresh token so the connection signs
    in with client credentials. Audited; the token is never echoed or logged."""
    REFRESH = 'stored-refresh-token-value-9876'

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth.models import User
        cls.admin = User.objects.create_superuser('ninja-admin', 'n@x.test', 'pw')

    def setUp(self):
        self.client.force_login(self.admin)
        s = self.client.session
        s['global_view_mode'] = True
        s.save()
        self.conn = RMMConnection(organization=None, provider_type='ninjaone', name='Ninja',
                                  base_url='https://ninja.example.test',
                                  customer_scope=RMMConnection.CUSTOMER_SCOPE_MULTI)
        self.conn.set_credentials({'client_id': 'cid', 'client_secret': 'csecret',
                                   'refresh_token': self.REFRESH})
        self.conn.save()
        from django.urls import reverse
        self.url = reverse('integrations:rmm_edit', args=[self.conn.pk])

    def _post(self, **over):
        data = {'name': 'Ninja', 'base_url': 'https://ninja.example.test', 'owner': '',
                'customer_scope': RMMConnection.CUSTOMER_SCOPE_MULTI, 'sync_interval_minutes': 60,
                'provider_type': 'ninjaone', 'ninja_client_id': 'cid', 'ninja_client_secret': '',
                'ninja_refresh_token': ''}
        data.update(over)
        return self.client.post(self.url, data)

    def test_checkbox_offered_without_echoing_the_token(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'name="ninja_clear_refresh_token"')
        self.assertNotContains(r, self.REFRESH)

    def test_not_offered_without_a_stored_token(self):
        self.conn.set_credentials({'client_id': 'cid', 'client_secret': 'csecret'})
        self.conn.save()
        self.assertNotContains(self.client.get(self.url), 'ninja_clear_refresh_token')

    def test_blank_keeps_the_stored_token(self):
        r = self._post()
        self.assertEqual(r.status_code, 302, r.content.decode()[:600])
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.get_credentials()['refresh_token'], self.REFRESH)

    def test_clear_removes_token_keeps_secret_and_audits(self):
        from audit.models import AuditLog
        r = self._post(ninja_clear_refresh_token='on')
        self.assertEqual(r.status_code, 302, r.content.decode()[:600])
        self.conn.refresh_from_db()
        creds = self.conn.get_credentials()
        self.assertEqual((creds['refresh_token'], creds['client_secret']), ('', 'csecret'))
        entry = AuditLog.objects.filter(object_type='rmm_connection', object_id=self.conn.pk,
                                        description__icontains='refresh token').latest('id')
        self.assertEqual(entry.extra_data.get('cleared'), True)
        self.assertNotIn(self.REFRESH, str(entry.description) + str(entry.extra_data))
        # The provider now uses the client credentials grant.
        p = NinjaOneProvider(self.conn)
        p.session.post = mock.Mock(return_value=_Resp(200, {'access_token': 't', 'expires_in': 3600}))
        p.session.request = mock.Mock(return_value=_Resp(200, []))
        p._make_request('GET', '/v2/devices')
        self.assertEqual(p.session.post.call_args.kwargs['data']['grant_type'], 'client_credentials')

    def test_clear_with_a_new_token_is_refused(self):
        r = self._post(ninja_clear_refresh_token='on', ninja_refresh_token='brand-new')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Clear stored refresh token')
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.get_credentials()['refresh_token'], self.REFRESH)
