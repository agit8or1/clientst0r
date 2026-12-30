"""157.15: Snyk container scans name the image set on the Snyk page, and never lead to a fix on this server."""
import json
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.container_images import is_image_reference
from core.management.commands.run_snyk_scan import NO_IMAGE
from core.models import SnykScan, SystemSetting
from core.settings_views.snyk import snyk_fix_index
from core.tests.test_delivery_outbox import TEST_MIDDLEWARE
from core.tests.test_snyk_schedule_157 import configure, only_snyk

IMAGE = 'registry.example.com:5000/team/app:1.2'
FIXABLE = {'id': 'SNYK-9', 'title': 'Old', 'severity': 'high', 'moduleName': 'requests', 'packageName': 'requests',
           'version': '1', 'fixedIn': ['99.0']}


class ImageNameTests(SimpleTestCase):

    def test_image_names(self):
        for good in ('nginx', 'redis:7-alpine', IMAGE, 'ghcr.io/a/b_c/d-e:v1@sha256:' + 'a' * 64, 'localhost:5000/app'):
            self.assertTrue(is_image_reference(good), good)
        for bad in ('', '.', '-d', '--file=/etc/passwd', 'app --json', 'app\n', '/etc/passwd', '../app', 'https://x.example/app',
                    'user:pw@registry.example/app', 'app:', 'app@sha256:abc', '$(id)', 'docker-archive:a', 'a/b.tar',
                    'a' * 256, None):
            self.assertFalse(is_image_reference(bad), bad)


class ContainerScanTests(TestCase):

    def run_scan(self, answer):
        done = mock.Mock(returncode=1, stdout=json.dumps(answer), stderr='')
        with mock.patch('os.path.exists', only_snyk), mock.patch('subprocess.run', return_value=done) as cli:
            call_command('run_snyk_scan', scan_id='manual-c', scan_type='container', stdout=StringIO())
        return SnykScan.objects.get(scan_id='manual-c'), cli

    def test_the_image_is_scanned_and_its_applications_are_counted(self):
        configure(snyk_container_image=IMAGE)
        row, cli = self.run_scan({'vulnerabilities': [], 'applications': [{'vulnerabilities': [FIXABLE]}]})
        self.assertEqual(cli.call_args.args[0][1:3] + cli.call_args.args[0][-1:], ['container', 'test', IMAGE])
        self.assertEqual((row.status, row.total_vulnerabilities), ('completed', 1))

    def test_without_a_usable_image_nothing_is_started(self):
        for value in ('', '--file=/etc/passwd'):
            with self.subTest(value):
                SnykScan.objects.all().delete()
                configure(snyk_container_image=value)
                row, cli = self.run_scan({})
                cli.assert_not_called()
                self.assertEqual((row.status, row.error_message), ('failed', NO_IMAGE))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PageTests(TestCase):

    def setUp(self):
        configure(snyk_container_image=IMAGE)
        self.client.force_login(User.objects.create_superuser('snyk-image', 'si@example.test', 'pw'))

    def save(self, **data):
        response = self.client.post(reverse('core:settings_snyk'), {'snyk_enabled': 'on', **data}, follow=True)
        return response, SystemSetting.get_settings()

    def test_saving_the_image(self):
        self.assertContains(self.client.get(reverse('core:settings_snyk')), IMAGE)
        response, settings = self.save(snyk_container_image='nginx:1', snyk_test_container='on')
        self.assertEqual(settings.snyk_container_image, 'nginx:1')
        response, settings = self.save(snyk_container_image='--file=x', snyk_org_id='changed')
        self.assertContains(response, 'Nothing was saved')
        self.assertEqual((settings.snyk_container_image, settings.snyk_org_id), ('nginx:1', ''))
        response, settings = self.save(snyk_test_container='on')
        self.assertContains(response, 'no image is set')

    def test_findings_of_an_image_offer_no_fix_on_this_server(self):
        for scan_type, offered in (('container', False), ('open_source', True)):
            with self.subTest(scan_type):
                SnykScan.objects.all().delete()
                row = SnykScan.objects.create(scan_id=scan_type, scan_type=scan_type, status='completed',
                                              vulnerabilities={'vulnerabilities': [FIXABLE]})
                page = self.client.get(reverse('core:snyk_scan_detail', args=[row.pk])).content.decode()
                self.assertEqual('data-package="requests"' in page, offered)
                self.assertEqual('requests' in snyk_fix_index(), offered)
