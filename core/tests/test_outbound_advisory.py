"""Property URL import and outgoing webhooks cannot reach internal services.

core/tests/test_safe_http.py proves the guard itself; these tests prove that the two reported
features really send through it, on the first request and on every redirect, whatever the spelling
of the address, and that nothing internal is reflected to the user.
"""
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from accounts.models import Membership, Role
from core.models import Organization, Webhook, WebhookDelivery
from core.safe_http import (
    UnsafeURLError,
    configured_service_policy,
    is_allowed_ip,
    lan_controller_policy,
)
from core.tests import test_safe_http as net
from core.tests.test_security_hardening import TEST_MIDDLEWARE, _login_in_org

# Azure WireServer (a public-range address reachable only from the VM itself) and the GCP IPv6 metadata address.
CLOUD_PLATFORM_IPS = ('168.63.129.16', '::ffff:168.63.129.16', '64:ff9b::a83f:8110', 'fd20:ce::254')


class _PostHandler(net._Handler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.do_GET()


class CloudPlatformAddressTests(TestCase):
    def test_refused_under_every_policy(self):
        for opted_in in (False, True):
            with override_settings(ALLOW_PRIVATE_IP_INTEGRATIONS=opted_in):
                for policy in (net.safe_http.PUBLIC_WEB, configured_service_policy(), lan_controller_policy()):
                    for ip in CLOUD_PLATFORM_IPS:
                        with self.subTest(ip=ip, opted_in=opted_in, policy=policy):
                            self.assertFalse(is_allowed_ip(ip, policy))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, ALLOW_PRIVATE_IP_INTEGRATIONS=False)
class WebhookDestinationTests(net._FakeNetworkTestCase, TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server.RequestHandlerClass = _PostHandler

    def setUp(self):
        super().setUp()
        self.org = Organization.objects.create(name='Hook Dest', slug='hook-dest')

    def _deliver(self, url):
        from core.webhook_sender import deliver_webhook
        hook = Webhook.objects.create(organization=self.org, name='h', url=url, events=['asset.created'],
                                      custom_headers={'Metadata-Flavor': 'Google'})
        ok = deliver_webhook(hook, 'asset.created', {'id': 1})
        return ok, WebhookDelivery.objects.get(webhook=hook)

    def assertRefused(self, url):
        self.connected_to.clear()
        ok, delivery = self._deliver(url)
        self.assertFalse(ok)
        self.assertIsNone(delivery.response_code)
        self.assertFalse(delivery.response_body)
        self.assertTrue(all(ip == net.PUBLIC_IP for ip, _port in self.connected_to), self.connected_to)

    def test_public_receiver_is_delivered(self):
        ok, delivery = self._deliver('http://public.example/ok')
        self.assertTrue(ok, delivery.error_message)

    def test_internal_addresses_in_any_spelling(self):
        for url in ('http://169.254.169.254/latest/meta-data/', 'http://127.0.0.1:8000/', 'http://10.0.0.5/',
                    'http://[::1]/', 'http://[fd00::7]/', 'http://[::ffff:169.254.169.254]/',
                    'http://2130706433/', 'http://0x7f.1/', 'http://127.1/', 'http://0177.0.0.1/',
                    'http://168.63.129.16/machine/?comp=goalstate',
                    'http://internal.example/', 'http://metadata.example/', 'http://mixed-v6.example/'):
            with self.subTest(url=url):
                # Numeric spellings the resolver would accept.
                self.dns.update({'2130706433': [['127.0.0.1']], '0x7f.1': [['127.0.0.1']],
                                 '127.1': [['127.0.0.1']], '0177.0.0.1': [['127.0.0.1']]})
                self.assertRefused(url)
                self.assertEqual(self.connected_to, [])

    def test_redirects_to_internal_addresses(self):
        for path in ('/to-metadata', '/to-private-ip', '/to-loopback-ip', '/to-mapped-v6', '/to-internal-name'):
            with self.subTest(path=path):
                self.assertRefused(f'http://public.example{path}')
                self.assertEqual(len(self.connected_to), 1, 'only the first, public hop was connected')

    def test_name_that_rebinds_after_the_check(self):
        self.dns['rebind.example'] = [[net.PUBLIC_IP], ['127.0.0.1']]
        ok, _delivery = self._deliver('http://rebind.example/ok')
        self.assertTrue(ok)
        self.assertEqual({ip for ip, _ in self.connected_to}, {net.PUBLIC_IP})
        self.assertRefused('http://rebind.example/ok')

    def test_test_button_uses_the_same_guard_and_shows_nothing(self):
        owner = User.objects.create_user('hook-dest-owner', password='pw')
        Membership.objects.create(user=owner, organization=self.org, role=Role.OWNER, is_active=True)
        hook = Webhook.objects.create(organization=self.org, name='probe', events=['asset.created'],
                                      url='http://169.254.169.254/latest/meta-data/')
        c = Client()
        _login_in_org(c, owner, self.org)
        c.post(f'/core/webhooks/{hook.pk}/test/', {'test_event': 'asset.created', 'test_payload': ''})
        delivery = WebhookDelivery.objects.get(webhook=hook)
        self.assertEqual(delivery.status, WebhookDelivery.STATUS_FAILED)
        self.assertFalse(delivery.response_body)
        self.assertEqual(self.connected_to, [])


class PropertyImportFetchTests(net._FakeNetworkTestCase):
    """PropertyURLImporter with the real fetch; only the AI call is faked."""

    def _import(self, url):
        from locations.services.property_url_importer import PropertyURLImporter
        importer = PropertyURLImporter.__new__(PropertyURLImporter)
        with mock.patch.object(importer, '_extract_with_ai', return_value={'year_built': 1995}) as ai:
            try:
                return importer.import_from_url(url)
            finally:
                self.ai_calls = ai.call_count

    def test_public_page_is_imported(self):
        self.assertEqual(self._import('http://public.example/ok'), {'year_built': 1995})

    def test_internal_targets_never_reach_the_extraction(self):
        for url in ('http://169.254.169.254/latest/meta-data/', 'http://168.63.129.16/', 'http://internal.example/',
                    'http://v6internal.example/', 'http://mapped.example/', 'http://public.example/to-metadata',
                    'http://public.example/to-internal-name', 'http://public.example/to-decimal-ip'):
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURLError):
                    self._import(url)
                self.assertEqual(self.ai_calls, 0)
