"""Snyk remediation only upgrades packages that are already installed (117.14).

A superuser session could previously pip-install any package and version from
the index; now a new package or a downgrade is refused before pip runs."""
from importlib import metadata
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.settings_views import _pip_upgrade_refusal

TEST_MIDDLEWARE = [m for m in django_settings.MIDDLEWARE
                   if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]


class PipUpgradeRefusalTests(SimpleTestCase):
    def test_unknown_package_refused(self):
        self.assertIn('not installed', _pip_upgrade_refusal('surely-not-an-installed-package-x9', '1.0'))

    def test_downgrade_and_same_version_refused(self):
        installed = metadata.version('Django')
        self.assertIn('not newer', _pip_upgrade_refusal('Django', installed))
        self.assertIn('not newer', _pip_upgrade_refusal('Django', '1.0'))

    def test_upgrade_allowed(self):
        self.assertIsNone(_pip_upgrade_refusal('Django', '999.0'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RemediationViewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root-snyk', 'r@example.com', 'pw-Very-Long-123!')
        self.client.force_login(self.admin)

    def test_new_package_is_not_installed(self):
        # A recent scan reports this version as the fix, so only the
        # installed-package rule can refuse it.
        from core.models import SnykScan
        SnykScan.objects.create(scan_id='s-new-pkg', status='completed', vulnerabilities={'vulnerabilities': [
            {'moduleName': 'surely-not-an-installed-package-x9', 'fixedIn': ['1.0']}]})
        with mock.patch('subprocess.run') as run:
            resp = self.client.post(reverse('core:apply_snyk_remediation'),
                                    {'package': 'surely-not-an-installed-package-x9', 'version': '1.0'})
        run.assert_not_called()
        self.assertFalse(resp.json()['success'])
        self.assertIn('not installed', resp.json()['message'])
