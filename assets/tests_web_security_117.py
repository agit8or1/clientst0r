"""117.24: the network-scan upload refuses oversized files and device lists before parsing them all."""
import json

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase

from assets import views
from core.models import Organization


def _inner(view):
    while hasattr(view, '__wrapped__'):
        view = view.__wrapped__
    return view


class ScanUploadLimitTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='ScanCo', slug='scan-co')
        self.user = User.objects.create_user('scan117', password='x-Password-117')
        from accounts.models import Membership, Role
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)

    def _post(self, payload):
        upload = SimpleUploadedFile('scan.json', payload, content_type='application/json')
        request = RequestFactory().post('/assets/scan/upload/', {'scan_file': upload})
        request.user = self.user
        request.session = SessionStore()
        request.current_organization = self.org
        return _inner(views.network_scan_upload)(request)

    def test_oversized_file_is_refused(self):
        response = self._post(b'{"devices": []}' + b' ' * (5 * 1024 * 1024))
        self.assertEqual(response.status_code, 400)

    def test_too_many_devices_is_refused(self):
        payload = json.dumps({'devices': [{'ip': f'10.0.{i // 250}.{i % 250}'} for i in range(5001)]}).encode()
        response = self._post(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn('5000', response.content.decode())

    def test_wrong_shape_is_refused(self):
        self.assertEqual(self._post(b'[1, 2, 3]').status_code, 400)
        self.assertEqual(self._post(b'{"devices": "x"}').status_code, 400)
