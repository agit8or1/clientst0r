"""42.5: GET /health/ for container HEALTHCHECK and uptime monitors."""
from django.test import TestCase, override_settings

from config.version import VERSION


@override_settings(SECURE_SSL_REDIRECT=False)
class HealthEndpointTests(TestCase):

    def test_anonymous_get_returns_ok_and_version_json(self):
        r = self.client.get('/health/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'].split(';')[0], 'application/json')
        self.assertEqual(r.json(), {'ok': True, 'version': VERSION})

    def test_leaks_nothing_beyond_ok_and_version(self):
        self.assertEqual(set(self.client.get('/health/').json()), {'ok', 'version'})
