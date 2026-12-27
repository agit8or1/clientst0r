"""A read-only member of a customer cannot change anything in network
configuration backup: baselines, snapshots, connection settings, collection."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from assets.models import Asset
from core.models import Organization
from netconfig.models import BackupTarget, ConfigBackup
from vault.tests_extension_gate import TEST_MIDDLEWARE


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ReadOnlyMemberTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='RO net', slug='ro-net')
        self.asset = Asset.objects.create(organization=self.org, name='core-sw', asset_type='switch')
        self.first = self._snapshot('hostname good\n')
        self.first.approve_as_baseline()
        self.second = self._snapshot('hostname changed\n')
        self.target = BackupTarget.objects.create(asset=self.asset, organization=self.org, host='192.0.2.5',
                                                  username='backup')

    def _snapshot(self, body):
        return ConfigBackup.record_for_asset(self.asset, body, source='manual', captured_at=timezone.now())[0]

    def _client(self, role):
        user = User.objects.create_user(f'ro-net-{role}', password='pw')
        Membership.objects.create(user=user, organization=self.org, role=role, is_active=True)
        client = Client()
        client.force_login(user)
        session = client.session
        session['current_organization_id'] = self.org.id
        session['2fa_prompted'] = True
        session.save()
        return client

    def _baseline(self):
        return ConfigBackup.approved_baseline(self.asset).pk

    def test_read_only_member_sees_the_device_but_cannot_approve_a_baseline(self):
        client = self._client(Role.READONLY)
        self.assertEqual(client.get(f'/netconfig/device/{self.asset.pk}/').status_code, 200)
        client.post(f'/netconfig/backup/{self.second.pk}/approve/')
        self.assertEqual(self._baseline(), self.first.pk)
        self.second.refresh_from_db()
        self.assertFalse(self.second.is_approved)

    def test_read_only_member_cannot_store_a_snapshot(self):
        self._client(Role.READONLY).post(f'/netconfig/device/{self.asset.pk}/capture/', {'body': 'hostname evil'})
        self.assertEqual(ConfigBackup.objects.filter(asset=self.asset).count(), 2)

    def test_read_only_member_cannot_change_or_delete_connection_settings(self):
        client = self._client(Role.READONLY)
        url = f'/netconfig/device/{self.asset.pk}/connection/'
        client.post(url, {'host': '203.0.113.9', 'username': 'x', 'port': '22'})
        client.post(url, {'action': 'delete'})
        self.target.refresh_from_db()  # still there
        self.assertEqual(self.target.host, '192.0.2.5')

    def test_read_only_member_cannot_start_a_collection(self):
        with patch('netconfig.views.collect_target') as collect:
            self._client(Role.READONLY).post(f'/netconfig/device/{self.asset.pk}/collect/')
        collect.assert_not_called()

    def test_editor_can_approve_a_baseline_and_collect(self):
        client = self._client(Role.EDITOR)
        client.post(f'/netconfig/backup/{self.second.pk}/approve/')
        self.assertEqual(self._baseline(), self.second.pk)
        with patch('netconfig.views.collect_target', return_value={'ok': True, 'message': 'ok'}) as collect:
            client.post(f'/netconfig/device/{self.asset.pk}/collect/')
        collect.assert_called_once()
