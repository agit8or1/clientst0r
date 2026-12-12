import os
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import TestCase

from .disclosure import VaultAccessDenied, record_disclosure
from .security import change_lock, login_stamp, mark_key, protect
from .security_models import VaultEvent


class Session(dict):
    session_key = 'test-session'


@patch.dict(os.environ, {'VAULT_APPROVED_KEY_HASHES': ''})
class GuardTests(TestCase):
    def setUp(self):
        self.r = SimpleNamespace(user=SimpleNamespace(pk=12), session=Session())

    def test_burst_and_suspension(self):
        for i in range(25):
            protect(self.r, i % 5, 'web')
        self.assertEqual(VaultEvent.objects.exclude(kind='access').count(), 3)
        with self.assertRaises(PermissionDenied):
            protect(self.r, 8, 'api')
        protect(SimpleNamespace(user=SimpleNamespace(pk=13)), 1, 'api')

    def test_lock_and_recovery(self):
        login_stamp(None, self.r)
        change_lock(True, 0)
        for channel in ['web', 'api', 'mobile', 'extension', 'portal']:
            with self.assertRaises(VaultAccessDenied):
                record_disclosure(self.r, SimpleNamespace(organization_id=1, pk=1),
                                  channel=channel, description='Synthetic')
        change_lock(False, 0)
        with self.assertRaises(PermissionDenied):
            protect(self.r, 1, 'web')
        login_stamp(None, self.r)
        protect(self.r, 1, 'web')

    def test_optional_key(self):
        protect(self.r, 1, 'web')
        os.environ['VAULT_APPROVED_KEY_HASHES'] = 'approved'
        with self.assertRaises(PermissionDenied):
            protect(self.r, 1, 'web')
        cred = SimpleNamespace(pk=1, backup_eligible=True, backup_state=False, clone_warning=False)
        mark_key(self.r, cred)
        self.assertNotIn('vault_proof', self.r.session)
        cred.backup_eligible = False
        mark_key(self.r, cred)
        with patch('accounts.models.PasskeyCredential.objects.filter') as keys:
            keys.return_value.exists.return_value = True
            protect(self.r, 1, 'web')
            self.assertEqual(keys.call_args.kwargs['credential_hash__in'], ['approved'])
            with self.assertRaises(PermissionDenied):
                protect(self.r, 1, 'api')
            self.r.session['vault_proof'][1] -= 61
            with self.assertRaises(PermissionDenied):
                protect(self.r, 1, 'web')
