"""51.93 / CS-1212-02: vault changes require a durable audit record.

Every vault change (mobile create / edit / rotate / asset link and unlink,
REST create / update / delete, web create / edit / delete / access rules)
writes its audit entry in the same transaction as the change. When the entry
cannot be written the change is rolled back, the caller gets a 5xx with a
generic message (never a success), the failure is reported to the
administrators (audit.health) and logged without secret values. Audit rows
never contain the secret. The external audit copy (audit.shipping, 94.1) is
the transactional outbox: it ships only committed rows, retries with backoff
and never sends a row twice.
"""
import json
import logging
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from api.models import APIKey
from api_mobile.tests import NO_THROTTLE_REST, TEST_MIDDLEWARE, _clear_throttle_cache, _post
from assets.models import Asset
from audit import chain, health, shipping
from audit.models import AuditLog, AuditShipTarget
from core.models import Organization
from vault.models import Password, PasswordRelation, VaultAccessRule

OLD_SECRET = 'Old-S3cret-cs121202'
NEW_SECRET = 'N3w-S3cret-cs121202-rotated'
CREATE_SECRET = 'Cr3ate-S3cret-cs121202'
SECRETS = (OLD_SECRET, NEW_SECRET, CREATE_SECRET)


class _AuditDown(Exception):
    pass


def _audit_down():
    return patch.object(AuditLog.objects, 'create', side_effect=_AuditDown('database is locked'))


def _vault_audit_down():
    """Only the vault change's own audit entry fails (the API's request-level
    `api_write` entry, 117.10, still succeeds), so the change itself reaches
    the point where its durable entry is written."""
    real = AuditLog.objects.create

    def create(**kw):
        if str((kw.get('extra_data') or {}).get('operation', '')).startswith('vault_'):
            raise _AuditDown('database is locked')
        return real(**kw)
    return patch.object(AuditLog.objects, 'create', side_effect=create)


def _rows_text(qs):
    return json.dumps([{f.name: str(getattr(r, f.name)) for f in AuditLog._meta.fields} for r in qs])


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Durable Audit A', slug='cs121202-a')
        cls.other = Organization.objects.create(name='Durable Audit B', slug='cs121202-b')
        cls.tpl = RoleTemplate.objects.create(
            name='cs121202 vault full', vault_view=True, vault_create=True, vault_edit=True,
            vault_delete=True, vault_view_password=True, vault_manage_access_rules=True,
            assets_view=True, assets_edit=True, api_access=True)
        cls.tech = User.objects.create_user('cs121202-tech', password='hunter2')
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.ADMIN,
                                  role_template=cls.tpl, is_active=True)
        cls.outsider = User.objects.create_user('cs121202-outsider', password='hunter2')
        Membership.objects.create(user=cls.outsider, organization=cls.other, role=Role.ADMIN,
                                  role_template=cls.tpl, is_active=True)
        User.objects.create_superuser('cs121202-root', 'root@example.com', 'pw')
        cls.entry = Password.objects.create(organization=cls.org, title='Core switch', username='admin')
        cls.entry.set_password(OLD_SECRET)
        cls.entry.save()
        cls.asset = Asset.objects.create(organization=cls.org, name='sw-core-1', asset_type='switch')

    def setUp(self):
        _clear_throttle_cache()
        health.reset_for_tests()
        self.addCleanup(health.reset_for_tests)   # leave no failure count for later tests
        mail.outbox = []
        self.setUp_alert_spy()

    def _entry_rows(self, pk=None):
        return AuditLog.objects.filter(object_type='password', object_id=pk or self.entry.pk)

    def assert_no_secret_anywhere(self, logs=()):
        text = _rows_text(AuditLog.objects.all()) + '\n'.join(logs)
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def setUp_alert_spy(self):
        spy = patch('audit.health.note_failure', wraps=health.note_failure)
        self.noted = spy.start()
        self.addCleanup(spy.stop)

    def assert_alerted(self, operation=None):
        """The failure went to audit.health (CRITICAL log, administrator
        alert, system warning) as a refused sensitive operation."""
        required = [c for c in self.noted.call_args_list if c.kwargs.get('required')]
        self.assertTrue(required, self.noted.call_args_list)
        if operation:
            self.assertIn(operation, [c.kwargs.get('operation') for c in required])
        for m in mail.outbox:
            for secret in SECRETS:
                self.assertNotIn(secret, m.body)


@override_settings(REQUIRE_2FA=False, MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   REST_FRAMEWORK=NO_THROTTLE_REST, AUDIT_ALERT_SYNC=True)
class MobileVaultDurableAuditTests(_Base):
    def _token(self, username='cs121202-tech'):
        c = Client()
        resp = _post(c, '/api/mobile/v1/auth/login/', {'username': username, 'password': 'hunter2'})
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()['token']

    def _call(self, method, path, token, payload=None):
        c = Client()
        kw = {'HTTP_AUTHORIZATION': f'Token {token}'}
        if payload is not None:
            kw.update(data=json.dumps(payload), content_type='application/json')
        return getattr(c, method)(path, **kw)

    def _patch(self, token, payload):
        return self._call('patch', f'/api/mobile/v1/vault/{self.entry.pk}/', token, payload)

    # --- audit DB failure: rollback, never 2xx ---------------------------------

    def test_rotate_rolls_back_when_the_audit_write_fails(self):
        token = self._token()
        with self.assertLogs(level='DEBUG') as logs, _audit_down():
            resp = self._patch(token, {'password': NEW_SECRET, 'title': 'Renamed'})
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()['code'], 'audit_unavailable')
        self.assertNotIn(NEW_SECRET.encode(), resp.content)
        fresh = Password.objects.get(pk=self.entry.pk)
        self.assertEqual(fresh.get_password(), OLD_SECRET)   # password unchanged
        self.assertEqual(fresh.title, 'Core switch')
        self.assertFalse(self._entry_rows().filter(action='update').exists())
        self.assert_alerted('vault_rotate')
        self.assertTrue(any('refused for entry' in line for line in logs.output))
        self.assert_no_secret_anywhere(logs.output)

    def test_field_edit_rolls_back_when_the_audit_write_fails(self):
        token = self._token()
        with _audit_down():
            resp = self._patch(token, {'notes': 'changed'})
        self.assertGreaterEqual(resp.status_code, 500)
        self.assertEqual(Password.objects.get(pk=self.entry.pk).notes, '')

    def test_create_rolls_back_when_the_audit_write_fails(self):
        token = self._token()
        before = Password.objects.count()
        with self.assertLogs(level='DEBUG') as logs, _audit_down():
            resp = self._call('post', '/api/mobile/v1/vault/', token,
                              {'organization_id': self.org.pk, 'title': 'New entry', 'password': CREATE_SECRET})
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(Password.objects.count(), before)
        self.assertFalse(Password.objects.filter(title='New entry').exists())
        self.assert_alerted()
        self.assert_no_secret_anywhere(logs.output)

    def test_asset_link_and_unlink_roll_back_when_the_audit_write_fails(self):
        token = self._token()
        path = f'/api/mobile/v1/assets/{self.asset.pk}/vault-links/'
        with _audit_down():
            resp = self._call('post', path, token, {'password_id': self.entry.pk})
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(PasswordRelation.objects.filter(password=self.entry, relation_id=self.asset.pk).exists())
        PasswordRelation.objects.create(password=self.entry, relation_type='asset', relation_id=self.asset.pk)
        with _audit_down():
            resp = self._call('delete', f'{path}?password_id={self.entry.pk}', token)
        self.assertEqual(resp.status_code, 503)
        self.assertTrue(PasswordRelation.objects.filter(password=self.entry, relation_id=self.asset.pk).exists())

    def test_reveal_refusal_audit_failure_is_reported_not_swallowed(self):
        Password.objects.filter(pk=self.entry.pk).update(requires_reveal_approval=True)
        token = self._token()
        with _audit_down():
            resp = self._call('post', f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertEqual(resp.status_code, 403)   # refusal stands, nothing disclosed (403 since 151.5, was 202)
        self.assertNotIn(OLD_SECRET.encode(), resp.content)
        reported = {c.kwargs.get('operation'): c.kwargs.get('required') for c in self.noted.call_args_list}
        self.assertIn('credential_reveal_refused', reported)
        self.assertFalse(reported['credential_reveal_refused'])

    def test_reveal_is_refused_when_its_audit_cannot_be_written(self):
        token = self._token()
        with _audit_down():
            resp = self._call('post', f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn(OLD_SECRET.encode(), resp.content)

    # --- success: one audit row per change, no secret --------------------------

    def test_each_change_is_audited_once_without_secrets(self):
        token = self._token()
        with self.assertLogs(level='DEBUG') as logs:
            logging.getLogger('cs121202').debug('start')
            created = self._call('post', '/api/mobile/v1/vault/', token,
                                 {'organization_id': self.org.pk, 'title': 'Created', 'password': CREATE_SECRET})
            rotated = self._patch(token, {'password': NEW_SECRET})
            linked = self._call('post', f'/api/mobile/v1/assets/{self.asset.pk}/vault-links/', token,
                                {'password_id': self.entry.pk})
            revealed = self._call('post', f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertEqual((created.status_code, rotated.status_code, linked.status_code, revealed.status_code),
                         (201, 200, 201, 200))
        new_pk = created.json()['id']
        create_row = self._entry_rows(new_pk).get(action='create')
        self.assertEqual(create_row.extra_data['operation'], 'vault_create')
        self.assertEqual(create_row.extra_data['channel'], 'mobile')
        self.assertIn('password', create_row.extra_data['fields'])
        self.assertTrue(create_row.extra_data.get('correlation_id'))
        self.assertEqual(self._entry_rows().filter(extra_data__operation='vault_rotate').count(), 1)
        self.assertEqual(self._entry_rows().filter(extra_data__operation='vault_asset_link').count(), 1)
        self.assertEqual(Password.objects.get(pk=self.entry.pk).get_password(), NEW_SECRET)
        # Audit rows and logs carry no secret (the reveal response itself does).
        self.assert_no_secret_anywhere(logs.output)

    def test_relinking_an_existing_link_writes_no_duplicate_entry(self):
        token = self._token()
        path = f'/api/mobile/v1/assets/{self.asset.pk}/vault-links/'
        for _ in range(2):
            self.assertEqual(self._call('post', path, token, {'password_id': self.entry.pk}).status_code, 201)
        self.assertEqual(self._entry_rows().filter(extra_data__operation='vault_asset_link').count(), 1)

    def test_two_concurrent_updates_are_each_audited_once(self):
        t1, t2 = self._token(), self._token()
        r1 = self._patch(t1, {'title': 'Edit one'})
        r2 = self._patch(t2, {'password': NEW_SECRET})
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        rows = list(self._entry_rows().filter(action='update').order_by('pk'))
        self.assertEqual([r.extra_data['operation'] for r in rows], ['vault_update', 'vault_rotate'])
        self.assertEqual(len({r.extra_data['correlation_id'] for r in rows}), 2)
        self.assert_no_secret_anywhere()

    # --- tenant isolation -------------------------------------------------------

    def test_other_customer_cannot_change_or_audit_this_entry(self):
        token = self._token('cs121202-outsider')
        before = self._entry_rows().count()
        resp = self._patch(token, {'password': NEW_SECRET})
        self.assertEqual(resp.status_code, 404)
        resp = self._call('post', f'/api/mobile/v1/vault/{self.entry.pk}/reveal/', token)
        self.assertEqual(resp.status_code, 404)
        resp = self._call('post', '/api/mobile/v1/vault/', token,
                          {'organization_id': self.org.pk, 'title': 'x', 'password': CREATE_SECRET})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(Password.objects.get(pk=self.entry.pk).get_password(), OLD_SECRET)
        self.assertEqual(self._entry_rows().count(), before)
        # No audit entry about this customer's credential was attributed to the outsider.
        self.assertFalse(AuditLog.objects.filter(user=User.objects.get(username='cs121202-outsider'),
                                                 organization=self.org).exists())

    # --- outbox: external copy ships committed rows once ------------------------

    def test_external_copy_retries_without_duplicates_and_never_ships_rolled_back_changes(self):
        target = AuditShipTarget.objects.create(name='siem', kind='syslog_tls', host='logs.example.com',
                                                port=6514)
        token = self._token()
        with _audit_down():
            self.assertEqual(self._patch(token, {'password': NEW_SECRET}).status_code, 503)
        self.assertEqual(self._patch(token, {'title': 'Committed edit'}).status_code, 200)
        chain.seal()
        sent = []

        class Sock:
            def sendall(self, b):
                sent.append(b)

            def close(self):
                pass

        with patch.object(shipping, '_open_syslog', side_effect=shipping.ShipError('down')):
            self.assertEqual(shipping.ship_target(target), 0)
        target.refresh_from_db()
        self.assertEqual(target.failures, 1)
        self.assertGreater(target.next_attempt_at, target.last_attempt_at)
        with patch.object(shipping, '_open_syslog', return_value=Sock()):
            shipping.ship_target(target)
        target.refresh_from_db()
        with patch.object(shipping, '_open_syslog', return_value=Sock()):
            self.assertEqual(shipping.ship_target(target), 0)   # caught up: nothing re-sent
        payload = b''.join(sent).decode()
        row = self._entry_rows().get(extra_data__operation='vault_update')
        self.assertEqual(payload.count(f'seq="{row.chain_seq}"'), 1)   # idempotency key: chain_seq
        self.assertNotIn('"operation":"vault_rotate"', payload)         # rolled back: never shipped
        self.assertIn('"event":"audit_write_failed"', payload)         # the gap itself is recorded
        for secret in SECRETS:
            self.assertNotIn(secret, payload)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AUDIT_ALERT_SYNC=True)
class RestVaultDurableAuditTests(_Base):
    def _client(self, user=None, org=None):
        _, raw = APIKey.create_key(organization=org or self.org, user=user or self.tech, name='k',
                                   role=Role.OWNER)
        return Client(HTTP_AUTHORIZATION=f'Bearer {raw}')

    def test_create_update_delete_roll_back_when_the_audit_write_fails(self):
        c = self._client()
        before = Password.objects.count()
        with self.assertLogs(level='DEBUG') as logs, _vault_audit_down():
            created = c.post('/api/passwords/', {'title': 'API entry', 'password_type': 'website'},
                             content_type='application/json')
            updated = c.patch(f'/api/passwords/{self.entry.pk}/', {'title': 'API rename'},
                              content_type='application/json')
            deleted = c.delete(f'/api/passwords/{self.entry.pk}/')
        for resp in (created, updated, deleted):
            self.assertEqual(resp.status_code, 503, resp.content)
        self.assertEqual(Password.objects.count(), before)
        fresh = Password.objects.get(pk=self.entry.pk)
        self.assertEqual((fresh.title, fresh.get_password()), ('Core switch', OLD_SECRET))
        self.assert_alerted('vault_create')
        self.assert_alerted('vault_update')
        self.assert_alerted('vault_delete')
        self.assertTrue(any('refused for entry' in line for line in logs.output))
        self.assert_no_secret_anywhere(logs.output)

    def test_api_write_audit_failure_refuses_before_the_change(self):
        c = self._client()
        with _audit_down():
            resp = c.patch(f'/api/passwords/{self.entry.pk}/', {'title': 'API rename'},
                           content_type='application/json')
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(Password.objects.get(pk=self.entry.pk).title, 'Core switch')

    def test_changes_are_audited_once_in_the_same_transaction(self):
        c = self._client()
        created = c.post('/api/passwords/', {'title': 'API entry', 'password_type': 'website'},
                         content_type='application/json')
        self.assertEqual(created.status_code, 201, created.content)
        new_pk = created.json()['id']
        self.assertEqual(c.patch(f'/api/passwords/{new_pk}/', {'title': 'API rename'},
                                 content_type='application/json').status_code, 200)
        self.assertEqual(c.delete(f'/api/passwords/{new_pk}/').status_code, 204)
        ops = list(self._entry_rows(new_pk).filter(extra_data__channel='api')
                   .order_by('pk').values_list('extra_data__operation', flat=True))
        self.assertEqual(ops, ['vault_create', 'vault_update', 'vault_delete'])
        self.assert_no_secret_anywhere()

    def test_other_customer_key_cannot_change_this_entry(self):
        c = self._client(user=self.outsider, org=self.other)
        before = self._entry_rows().count()
        self.assertEqual(c.patch(f'/api/passwords/{self.entry.pk}/', {'title': 'x'},
                                 content_type='application/json').status_code, 404)
        self.assertEqual(c.delete(f'/api/passwords/{self.entry.pk}/').status_code, 404)
        self.assertTrue(Password.objects.filter(pk=self.entry.pk, title='Core switch').exists())
        self.assertEqual(self._entry_rows().count(), before)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AUDIT_ALERT_SYNC=True,
                   HIBP_CHECK_ON_SAVE=False)
class WebVaultDurableAuditTests(_Base):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.tech)
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()

    FORM = {'title': 'Core switch', 'password_type': 'website', 'username': 'admin',
            'hibp_scan_frequency': '24', 'client_access_mode': 'none'}

    def test_edit_rolls_back_when_the_audit_write_fails(self):
        with self.assertLogs(level='DEBUG') as logs, _audit_down():
            resp = self.c.post(reverse('vault:password_edit', args=[self.entry.pk]),
                               {**self.FORM, 'title': 'Web rename', 'plaintext_password': NEW_SECRET})
        self.assertEqual(resp.status_code, 503)
        fresh = Password.objects.get(pk=self.entry.pk)
        self.assertEqual((fresh.title, fresh.get_password()), ('Core switch', OLD_SECRET))
        self.assert_alerted('vault_update')
        self.assert_no_secret_anywhere(logs.output)

    def test_create_rolls_back_when_the_audit_write_fails(self):
        before = Password.objects.count()
        with _audit_down():
            resp = self.c.post(reverse('vault:password_create'),
                               {**self.FORM, 'title': 'Web new', 'plaintext_password': CREATE_SECRET})
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(Password.objects.count(), before)

    def test_create_is_audited_without_the_secret(self):
        resp = self.c.post(reverse('vault:password_create'),
                           {**self.FORM, 'title': 'Web new', 'plaintext_password': CREATE_SECRET})
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context', None) and resp.context['form'].errors)
        pw = Password.objects.get(title='Web new')
        self.assertEqual(self._entry_rows(pw.pk).filter(extra_data__operation='vault_create').count(), 1)
        self.assert_no_secret_anywhere()

    def test_delete_rolls_back_when_the_audit_write_fails(self):
        with _audit_down():
            resp = self.c.post(reverse('vault:password_delete', args=[self.entry.pk]))
        self.assertEqual(resp.status_code, 503)
        self.assertTrue(Password.objects.filter(pk=self.entry.pk).exists())

    def test_access_rule_change_rolls_back_when_the_audit_write_fails(self):
        with _audit_down():
            resp = self.c.post(reverse('vault:access_rule_create'), {
                'name': 'Office only', 'effect': 'deny', 'scope': 'organization',
                'priority': '50', 'is_active': 'on'})
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(VaultAccessRule.objects.filter(name='Office only').exists())
        rule = VaultAccessRule.objects.create(organization=self.org, name='Keep me', effect='deny',
                                              scope='organization')
        with _audit_down():
            resp = self.c.post(reverse('vault:access_rule_delete', args=[rule.pk]))
        self.assertEqual(resp.status_code, 503)
        self.assertTrue(VaultAccessRule.objects.filter(pk=rule.pk).exists())
