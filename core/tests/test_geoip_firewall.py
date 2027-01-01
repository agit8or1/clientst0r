"""
GeoIP firewall: local country lookups and no login-page exemption (v3.17.598).

The firewall used to call ip-api.com on every request (plain HTTP, 45/min, no
cache); in allowlist mode a failed lookup blocked the visitor. Sign-in and 2FA
pages also skipped the country check entirely.
"""
from unittest import mock

from django.conf import settings as django_settings
from django.core.cache import cache
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from core import geoip_db
from core.models import FirewallCountryRule, FirewallIPRule, FirewallSettings

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]

COUNTRIES = {'8.8.8.8': 'US', '5.255.255.70': 'RU', '185.60.216.35': 'IE'}


class FakeReader:
    def get(self, ip):
        code = COUNTRIES.get(ip)
        return {'country': {'iso_code': code, 'names': {'en': code}}} if code else None


class LookupTests(TestCase):

    def setUp(self):
        cache.clear()

    def test_local_database_is_used_when_present(self):
        with mock.patch.object(geoip_db, '_get_reader', return_value=FakeReader()), \
             mock.patch('requests.get') as remote:
            self.assertEqual(geoip_db.lookup('8.8.8.8'), ('US', 'US'))
            self.assertEqual(geoip_db.lookup('192.168.1.1'), ('', ''))
        remote.assert_not_called()

    def test_remote_fallback_is_cached(self):
        response = mock.Mock(status_code=200)
        response.json.return_value = {'ipAddress': '9.9.9.9', 'countryCode': 'de', 'countryName': 'Germany'}
        with mock.patch.object(geoip_db, '_get_reader', return_value=None), \
             mock.patch('requests.get', return_value=response) as remote:
            self.assertEqual(geoip_db.lookup('9.9.9.9'), ('DE', 'Germany'))
            self.assertEqual(geoip_db.lookup('9.9.9.9'), ('DE', 'Germany'))
        self.assertEqual(remote.call_count, 1)
        url = remote.call_args.args[0]
        self.assertEqual(url, 'https://api.db-ip.com/v2/free/9.9.9.9')       # 157.10: encrypted
        self.assertIs(remote.call_args.kwargs['allow_redirects'], False)

    def remote(self, payload, ip='9.9.9.9', status=200):
        response = mock.Mock(status_code=status)
        response.json.return_value = payload
        with mock.patch.object(geoip_db, '_get_reader', return_value=None), \
             mock.patch('requests.get', return_value=response) as call:
            return geoip_db.lookup(ip), call

    def test_an_answer_without_a_country_is_unknown(self):
        for payload in ({'errorCode': 'OVER_QUERY_LIMIT', 'error': 'x'}, {'countryCode': 'ZZ'},
                        {'countryCode': '<b>'}, {'countryCode': None}, {}):
            cache.clear()
            with self.subTest(payload=payload):
                self.assertEqual(self.remote(payload)[0], ('', ''))
        cache.clear()
        self.assertEqual(self.remote({'countryCode': 'DE'}, status=429)[0], ('', ''))

    def test_only_an_address_is_ever_put_in_the_url(self):
        found, call = self.remote({'countryCode': 'DE'}, ip='9.9.9.9/../self')
        self.assertEqual(found, ('', ''))
        call.assert_not_called()

    def test_switched_off_nothing_is_asked_not_even_a_kept_answer(self):
        self.remote({'countryCode': 'DE', 'countryName': 'Germany'})
        s = FirewallSettings.get_settings()
        s.geoip_online_lookup = False
        s.save()
        found, call = self.remote({'countryCode': 'DE'})
        self.assertEqual(found, ('', ''))
        call.assert_not_called()


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OnlineLookupSettingTests(TestCase):
    """157.10: the switch on the firewall page."""

    def setUp(self):
        self.client.force_login(User.objects.create_superuser('geo_su', 'g@x.test', 'pw'))
        self.url = reverse('core:firewall_settings')

    def page(self, reader):
        with mock.patch.object(geoip_db, '_get_reader', return_value=reader):
            return self.client.get(self.url)

    def test_the_switch_is_saved_and_audited(self):
        from audit.models import AuditLog
        self.assertTrue(FirewallSettings.get_settings().geoip_online_lookup)       # an upgrade changes nothing
        self.client.post(self.url, {'ip_firewall_mode': 'blocklist', 'geoip_firewall_mode': 'blocklist'})
        self.assertFalse(FirewallSettings.objects.get().geoip_online_lookup)
        self.assertTrue(AuditLog.objects.filter(description__contains='geoip_online_lookup True -> False').exists())
        self.client.post(self.url, {'geoip_online_lookup': 'on'})
        self.assertTrue(FirewallSettings.objects.get().geoip_online_lookup)

    def test_the_page_says_where_countries_come_from(self):
        self.assertContains(self.page(FakeReader()), 'Local country database in use')
        self.assertContains(self.page(None), 'Countries are looked up online')
        s = FirewallSettings.get_settings()
        s.geoip_online_lookup = False
        s.save()
        self.assertContains(self.page(None), 'an allow list blocks every visitor')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   TRUSTED_PROXY_CIDRS=['127.0.0.1/32'])
class UsOnlyFirewallTests(TestCase):
    """Requests arrive from the trusted proxy (127.0.0.1) with the real client
    in X-Forwarded-For, as they do behind the reverse proxy in production."""

    def setUp(self):
        cache.clear()
        s = FirewallSettings.get_settings()
        s.geoip_firewall_enabled = True
        s.geoip_firewall_mode = 'allowlist'
        s.bypass_for_staff = False
        s.save()
        FirewallCountryRule.objects.create(country_code='US', country_name='United States', is_active=True)
        patcher = mock.patch.object(geoip_db, '_get_reader', return_value=FakeReader())
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path, client_ip):
        return self.client.get(path, HTTP_X_FORWARDED_FOR=client_ip)

    def test_us_visitor_is_allowed(self):
        self.assertNotEqual(self.get('/accounts/login/', '8.8.8.8').status_code, 403)

    def test_foreign_visitor_is_blocked_everywhere_including_login(self):
        for path in ('/', '/accounts/login/', '/two_factor/', '/api/mobile/v1/version/'):
            self.assertEqual(self.get(path, '5.255.255.70').status_code, 403, path)

    def test_unknown_country_is_blocked_in_allowlist_mode(self):
        self.assertEqual(self.get('/accounts/login/', '44.0.0.1').status_code, 403)

    def test_lan_is_never_blocked(self):
        self.assertNotEqual(self.get('/accounts/login/', '192.168.22.50').status_code, 403)

    def test_ip_allowlist_still_exempts_login(self):
        """The login exemption remains for the IP-list firewall, so an admin
        whose address changed can still sign in and fix it."""
        s = FirewallSettings.get_settings()
        s.geoip_firewall_enabled = False
        s.ip_firewall_enabled = True
        s.ip_firewall_mode = 'allowlist'
        s.save()
        FirewallIPRule.objects.all().delete()
        self.assertNotEqual(self.get('/accounts/login/', '8.8.8.8').status_code, 403)
        self.assertEqual(self.get('/', '8.8.8.8').status_code, 403)

    def test_ip_allowlist_exempts_the_real_sign_in_page(self):
        """The staff sign-in lives at /account/login/ (config/urls.py); the
        exemption used to list only paths that don't exist."""
        s = FirewallSettings.get_settings()
        s.geoip_firewall_enabled = False
        s.ip_firewall_enabled = True
        s.ip_firewall_mode = 'allowlist'
        s.save()
        FirewallIPRule.objects.all().delete()
        self.assertNotEqual(self.get('/account/login/', '8.8.8.8').status_code, 403)
        self.assertEqual(self.get('/core/dashboard/', '8.8.8.8').status_code, 403)
        # The country check still covers the sign-in page.
        s.geoip_firewall_enabled = True
        s.save()
        self.assertEqual(self.get('/account/login/', '5.255.255.70').status_code, 403)

    # Payment provider webhooks (v3.17.690)

    def post(self, path, client_ip):
        return self.client.post(path, data=b'{}', content_type='application/json',
                                HTTP_X_FORWARDED_FOR=client_ip)

    def test_payment_webhooks_skip_country_check(self):
        """Reaches the view (404: no such connection) instead of the firewall's 403."""
        for path in ('/payments/webhooks/stripe/999/', '/payments/webhooks/gocardless/999/'):
            self.assertEqual(self.post(path, '5.255.255.70').status_code, 404, path)

    def test_webhook_exemption_is_narrow(self):
        for path in ('/payments/', '/payments/webhooks/', '/payments/webhooks/stripe/x/',
                     '/payments/webhooks/stripe/1/extra/', '/payments/webhooks/paypal/1/'):
            self.assertEqual(self.post(path, '5.255.255.70').status_code, 403, path)
        # GET is not a webhook delivery.
        self.assertEqual(self.get('/payments/webhooks/stripe/999/', '5.255.255.70').status_code, 403)

    def test_webhook_skips_ip_allowlist_but_not_blocklist(self):
        s = FirewallSettings.get_settings()
        s.geoip_firewall_enabled = False
        s.ip_firewall_enabled = True
        s.ip_firewall_mode = 'allowlist'
        s.save()
        FirewallIPRule.objects.all().delete()
        self.assertEqual(self.post('/payments/webhooks/stripe/999/', '8.8.8.8').status_code, 404)
        s.ip_firewall_mode = 'blocklist'
        s.save()
        FirewallIPRule.objects.create(ip_address='8.8.8.8', is_active=True)
        self.assertEqual(self.post('/payments/webhooks/stripe/999/', '8.8.8.8').status_code, 403)
