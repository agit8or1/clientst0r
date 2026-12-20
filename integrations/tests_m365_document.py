"""Roadmap 117.136: characterization of the Microsoft 365 tenant document that
m365_sync writes. The section builders moved out of the view
(integrations/m365_document.py); the document must stay byte-identical. The
SHA-256 values below were recorded from the code before the move.
"""
import hashlib
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE

from .models import M365Connection

NOW = datetime(2026, 12, 20, 15, 4, 5, tzinfo=dt_timezone.utc)

FULL = {
    'users': [{'displayName': 'Ann <A>', 'userPrincipalName': 'ann@x.test', 'jobTitle': 'CFO', 'department': ''},
              {'displayName': None}],
    'licenses': [{'skuPartNumber': 'E5', 'consumedUnits': 3, 'prepaidUnits': {'enabled': 5}}, {}],
    'mailbox_usage': [
        {'displayName': 'Ann', 'userPrincipalName': 'ann@x.test', 'recipientType': 'User',
         'storageUsedInBytes': 2_147_483_648, 'itemCount': 12, 'lastActivityDate': '2026-12-01'},
        {'displayName': 'A1B2', '_anonymized': True, 'storageUsedInBytes': 5_242_880},
        {'displayName': 'Bad', 'storageUsedInBytes': 'n/a'}],
    'shared_mailboxes': [{'displayName': 'Sales', 'mail': 'sales@x.test'}, {'userPrincipalName': 'hr@x.test'}],
    'teams': [{'displayName': 'Ops', 'visibility': 'Public', 'description': 'x' * 100}, {}],
    'sharepoint_sites': [{'displayName': 'Intranet', 'webUrl': 'https://x.sharepoint.test/"a"'}],
    'roles': [{'displayName': 'Global Administrator',
               'members': [{'displayName': f'M{i}'} for i in range(7)]}, {'displayName': 'Empty'}],
    'conditional_access_policies': [
        {'displayName': 'MFA', 'state': 'enabled', 'modifiedDateTime': '2026-11-02T10:00:00Z'},
        {'displayName': 'Report', 'state': 'enabledForReportingButNotEnforced', 'createdDateTime': '2026-10-01'},
        'not-a-dict', {}],
    'secure_score': {'currentScore': 41.6, 'maxScore': 80, 'createdDateTime': '2026-12-19T00:00:00Z'},
    'devices': [{'displayName': 'PC1', 'operatingSystem': 'Windows', 'operatingSystemVersion': '11',
                 'trustType': 'AzureAd', 'isCompliant': True},
                {'displayName': 'PC2', 'isManaged': True}, {}],
    'sharepoint_usage': [{'siteUrl': 'https://x/s1', 'ownerDisplayName': 'Ann', 'storageUsedInBytes': 5_368_709_120,
                          'storageAllocatedInBytes': 10_737_418_240},
                         {'siteName': 'small', 'storageUsedInBytes': 2048, 'storageAllocatedInBytes': 0}],
    'onedrive_usage': [{'displayName': 'Ann', 'userPrincipalName': 'ann@x.test', 'storageUsedInBytes': 9_000_000_000,
                        'storageAllocatedInBytes': 1_099_511_627_776, 'fileCount': 12345,
                        'lastActivityDate': '2026-12-18'},
                       {'userPrincipalName': 'bob@x.test', 'storageUsedInBytes': 1000}],
    'defender_alerts': [{'title': 'Phish', 'severity': 'High', 'status': 'new', 'serviceSource': 'MDO',
                         'createdDateTime': '2026-12-18T09:30:00Z', 'assignedTo': 'soc@x.test'},
                        {'title': 'Odd', 'userStates': [{'accountName': 'bob'}]}, {}],
}

ERRORS = {
    'licenses': ['not-a-dict'],          # a section that raises is replaced by a warning
    'mailbox_usage': [{'permission_error': True, 'required': 'Reports.Read.All'}],
    'sharepoint_usage': [{'permission_error': True, 'required': 'Sites.Read.All'}],
    'onedrive_usage': [{'permission_error': True, 'required': 'Reports.Read.All'}],
    'defender_alerts': [{'unavailable': True, 'reason': 'Not licensed <x>'}],
    'secure_score': {'currentScore': 5, 'maxScore': 0},
}

OTHER_ERRORS = {
    'mailbox_usage': [],
    'sharepoint_usage': [{'no_sites': True}],
    'defender_alerts': [{'permission_error': True, 'required': 'SecurityAlert.Read.All'}],
    'secure_score': {'currentScore': 90, 'maxScore': 100, 'percentageScore': 90},
}

EXPECTED = {
    'full': '2400e3133e87f01c6e1e63d315c5a59c31ffcd9973fdd71ec3e8f2211e45860e',
    'errors': '7670e3e8c772e29f3a039c07a176d0f3bbc1b9a74be39de021be1b97372d2d2e',
    'other_errors': '32d7e41a5aa2be51acc4925781f9747b3cb4895b751e73cc8ec6e951ae28fd72',
    'empty': '6d5cbac7f0f69790d05b4930cd97ea2fb5efe6c28aaffde41d7adcff26309f3b',
}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class M365DocumentCharacterizationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='M365 Doc Co', slug='m365-doc-co')
        cls.admin = User.objects.create_superuser('m365doc', 'm@x.test', 'pw-m365-123', first_name='Max',
                                                  last_name='Admin')

    def _sync(self, data):
        conn = M365Connection.objects.create(organization=self.org, name=f'Tenant {len(data)}',
                                             tenant_id='abcdef0123456789')
        c = Client()
        c.force_login(self.admin)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        with mock.patch('integrations.providers.m365.M365Provider.sync', return_value=data), \
                mock.patch('django.utils.timezone.now', return_value=NOW):
            r = c.post(reverse('integrations:m365_sync', args=[conn.pk]))
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertEqual(conn.last_sync_status, 'ok')
        return conn.doc.body

    def _check(self, name, data):
        body = self._sync(data)
        digest = hashlib.sha256(body.encode()).hexdigest()
        self.assertEqual(digest, EXPECTED[name], f'{name}: document changed\n{body[:2000]}')
        return body

    def test_full_tenant(self):
        body = self._check('full', FULL)
        for text in ('Licensed Users (2)', 'Ann &lt;A&gt;', '+2 more', 'Report-only', '1 of 3 mailbox rows',
                     'Microsoft Defender Alerts (3)', 'by <strong>Max Admin</strong>'):
            self.assertIn(text, body)

    def test_error_sections(self):
        body = self._check('errors', ERRORS)
        self.assertIn('Could not render <strong>Licenses</strong> section', body)

    def test_other_error_sections(self):
        self._check('other_errors', OTHER_ERRORS)

    def test_empty_tenant(self):
        self._check('empty', {})
