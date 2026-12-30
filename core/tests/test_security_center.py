"""Security Center (core.security_center, docs/SECURITY_CENTER.md)."""
import json
import re
import socket
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import (
    Organization,
    PythonPackageScan,
    ReadinessResult,
    SecurityCheckException,
    SystemSetting,
)
from core.security_center import base, engine, report
from core.security_center.catalog import AREAS, BY_ID, CHECKS
from core.tests._r681_fixture import TEST_MIDDLEWARE

PW = 'Correct-horse-battery-91!'
GET_URLS = ('core:security_center', 'core:security_center_report', 'core:security_center_export')
# Recorded ceilings: a run of every check, and a view of the stored result.
RUN_QUERIES = 175
VIEW_QUERIES = 20


def signed_in(user):
    c = Client()
    c.force_login(user)
    s = c.session
    s['2fa_prompted'] = True
    s['global_view_mode'] = bool(user.is_superuser)
    s.save()
    return c


def fixed(state, observed='Seen: 3.', details=()):
    return lambda: base.Finding(state, observed, 'Because.', details=details)


def only(check_id, run):
    """The catalogue with one check's function replaced."""
    changed = {**BY_ID, check_id: base.Check(**{**BY_ID[check_id].__dict__, 'run': run})}
    return mock.patch.multiple(engine, BY_ID=changed, CHECKS=tuple(changed.values()))


class CatalogTests(SimpleTestCase):

    def test_every_check_is_complete(self):
        self.assertEqual(len(BY_ID), len(CHECKS))
        areas = {key for key, _label in AREAS}
        for c in CHECKS:
            with self.subTest(check=c.id):
                self.assertIn(c.area, areas)
                self.assertIn(c.severity, base.SEVERITIES)
                self.assertTrue(c.steps and c.verify and c.rollback and c.scope and c.link_label)
                self.assertTrue(reverse(c.link))
        self.assertEqual(areas, {c.area for c in CHECKS})

    def test_states_are_told_apart_by_words(self):
        labels = [label for label, _tone, _meaning in base.STATES.values()]
        self.assertEqual(len(set(labels)), 5)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CenterBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Plantedcustomer Ltd', slug='planted')
        cls.admin = User.objects.create_superuser('plantedadmin', 'planted.admin@planted.example', PW)

    def setUp(self):
        cache.clear()
        # The update answer is kept in a file outside the database: none here, whatever this host has.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch('core.upgrade.channels.state_path', return_value=Path(folder.name) / 'state.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.c = signed_in(self.admin)

    def person(self, name, *, role=None, **flags):
        u = User.objects.create_user(name, f'{name}@planted.example', PW, **flags)
        if role:
            Membership.objects.update_or_create(user=u, organization=self.org,
                                                defaults={'role': role, 'is_active': True})
        return u

    def add(self, check='mfa_coverage', reason='Rollout planned with the team', days=30, owner=None):
        return self.c.post(reverse('core:security_center_exception_add'), {
            'check': check, 'reason': reason, 'days': days, 'owner': (owner or self.admin).pk})

    def row(self, check_id):
        return next(r for r in engine.overview()['rows'] if r['id'] == check_id)


class AccessTests(CenterBase):

    def others(self):
        staff = self.person('tech')
        staff.profile.user_type = 'staff'
        staff.profile.save()
        return {'owner': self.person('orgowner', role=Role.OWNER), 'technician': staff,
                'django staff': self.person('djstaff', is_staff=True),
                'customer': self.person('customer', role=Role.READONLY), 'no role': self.person('nobody')}

    def requests(self, client):
        exc = SecurityCheckException.objects.first()
        yield from ((n, client.get(reverse(n))) for n in GET_URLS)
        yield 'recheck', client.post(reverse('core:security_center_recheck'))
        yield 'add', client.post(reverse('core:security_center_exception_add'), {'check': 'mfa_coverage'})
        yield 'end', client.post(reverse('core:security_center_exception_end', args=[exc.pk]))

    def test_only_superusers_reach_any_url(self):
        self.add(check='storage_encryption')
        engine.current()     # a stored result must not open the page to anyone else
        before = AuditLog.objects.filter(object_type='security_center').count()
        for who, user in self.others().items():
            for name, resp in self.requests(signed_in(user)):
                with self.subTest(who=who, url=name):
                    # 302: customer accounts are sent back to their portal before the view runs.
                    self.assertIn(resp.status_code, (302, 403))
                    self.assertNotIn(b'plantedadmin', resp.content)
                    self.assertNotIn(b'schemaVersion', resp.content)
        for name, resp in self.requests(Client()):
            with self.subTest(who='anonymous', url=name):
                self.assertEqual(resp.status_code, 302)
                self.assertIn('login', resp['Location'])
        self.assertIsNone(SecurityCheckException.objects.get().ended_at)
        self.assertEqual(AuditLog.objects.filter(object_type='security_center').count(), before)

    def test_a_disabled_superuser_loses_access(self):
        User.objects.create_superuser('second', 's@planted.example', PW)
        self.admin.is_active = False
        self.admin.save()
        self.assertEqual(self.c.get(reverse('core:security_center_export')).status_code, 302)

    def test_superuser_reaches_every_page_and_nothing_is_cacheable(self):
        for name in GET_URLS:
            resp = self.c.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)
            self.assertIn('no-store', resp['Cache-Control'])

    def test_changes_need_post(self):
        for name, args in (('recheck', []), ('exception_add', []), ('exception_end', [1])):
            self.assertEqual(self.c.get(reverse(f'core:security_center_{name}', args=args)).status_code, 405)

    def test_result_is_not_in_the_shared_cache(self):
        with mock.patch.object(cache, 'set', wraps=cache.set) as put:
            engine.run_all()
        self.assertFalse([c for c in put.call_args_list if 'security_center' in str(c.args[0])])


class ResultTests(CenterBase):

    def test_fresh_install_runs_every_check(self):
        SystemSetting.objects.all().delete()
        data = engine.run_all()
        self.assertEqual(set(data['results']), set(BY_ID))
        broken = {k: r['reason'] for k, r in data['results'].items() if r['observed'] == 'The check could not run.'}
        self.assertEqual(broken, {})
        for unseen in ('storage_encryption', 'proxy_tls', 'certificate', 'network_restriction', 'python_packages',
                       'system_packages', 'app_version'):
            self.assertEqual(data['results'][unseen]['state'], 'unknown', unseen)
        self.assertEqual(data['results']['stale_api_keys']['state'], 'not_applicable')

    def test_a_check_that_raises_is_unknown_and_hides_its_message(self):
        def broken():
            raise RuntimeError('db.internal.example refused planted-secret')
        for run in (broken, lambda: None, fixed('green')):
            with only('mfa_required', run):
                engine.run_all()
                row = self.row('mfa_required')
            self.assertEqual(row['state'], 'unknown')
            self.assertNotIn('planted-secret', json.dumps(row['result']))

    def test_every_check_is_unknown_when_its_source_fails(self):
        with mock.patch('core.security_center.engine.transaction.atomic', side_effect=OSError('down')):
            results = {c.id: engine.run_one(c)['state'] for c in CHECKS}
        self.assertEqual(set(results.values()), {'unknown'})

    def test_stored_result_is_used_until_old_or_from_another_version(self):
        engine.run_all()
        row = ReadinessResult.objects.get(key=engine.KEY)
        with mock.patch.object(engine, 'run_all', wraps=engine.run_all) as run:
            engine.current()
            run.assert_not_called()
            # After an upgrade: another version, then a result kept from a version with fewer checks.
            row.data['version'] = '3.17.1'
            row.save()
            engine.current()
            row.refresh_from_db()
            row.data['results'].pop('mfa_required')
            row.save()
            engine.current()
            self.assertEqual(run.call_count, 2)
            row.refresh_from_db()
            row.data['results']['mfa_required']['checked_at'] = (timezone.now() - timedelta(hours=25)).isoformat()
            row.save()
            engine.current()
            self.assertEqual(run.call_count, 3)
            for damaged in ({'results': 'damaged'}, {}, []):
                row.data = damaged
                row.save()
                self.assertEqual(set(engine.current()['results']), set(BY_ID))

    def test_recheck_one_keeps_the_others(self):
        engine.run_all()
        before = engine.current()['results']
        PythonPackageScan.objects.create(total_packages=5)
        resp = self.c.post(reverse('core:security_center_recheck'), {'check': 'python_packages'})
        self.assertRedirects(resp, reverse('core:security_center') + '#check-python_packages',
                             fetch_redirect_response=False)
        after = engine.current()['results']
        self.assertEqual(after['python_packages']['state'], 'ok')
        self.assertEqual({k: v for k, v in after.items() if k != 'python_packages'},
                         {k: v for k, v in before.items() if k != 'python_packages'})
        self.c.post(reverse('core:security_center_recheck'), {'check': 'no_such_check'})
        self.assertNotIn('no_such_check', engine.current()['results'])

    def test_nothing_is_changed_by_the_checks(self):
        engine.run_all()
        setting = SystemSetting.get_settings()
        stamp = {f.name: getattr(setting, f.attname) for f in setting._meta.concrete_fields}
        users = list(User.objects.values())
        engine.run_all()
        setting = SystemSetting.objects.get(pk=setting.pk)
        self.assertEqual(stamp, {f.name: getattr(setting, f.attname) for f in setting._meta.concrete_fields})
        self.assertEqual(users, list(User.objects.values()))

    def test_no_network_call(self):
        def refuse(*a, **kw):
            raise AssertionError('outbound call')
        with mock.patch.object(socket.socket, 'connect', refuse), mock.patch.object(socket, 'getaddrinfo', refuse), \
                mock.patch('core.upgrade.channels._fetch_remote_state', refuse):
            data = engine.run_all()
            self.assertFalse([k for k, r in data['results'].items() if r['observed'] == 'The check could not run.'])
            for name in GET_URLS:
                self.assertEqual(self.c.get(reverse(name)).status_code, 200)

    def test_query_ceilings(self):
        self.c.get(reverse('core:security_center'))
        with CaptureQueriesContext(connection) as run:
            engine.run_all()
        with CaptureQueriesContext(connection) as view:
            self.c.get(reverse('core:security_center'))
        self.assertLessEqual(len(run), RUN_QUERIES)
        self.assertLessEqual(len(view), VIEW_QUERIES)

    def test_queries_do_not_grow_with_accounts_or_keys(self):
        from api.models import APIKey
        from integrations.models import RMMConnection

        def grow(tag, count):
            for i in range(count):
                u = self.person(f'{tag}{i}', role=Role.EDITOR)
                u.profile.user_type = 'staff'
                u.profile.save()
                APIKey.create_key(self.org, u, f'{tag} key {i}')
                RMMConnection.objects.create(organization=self.org, name=f'{tag} {i}', provider_type='tactical_rmm')
        grow('a', 2)
        engine.run_all()
        with CaptureQueriesContext(connection) as few:
            engine.run_all()
        grow('b', 8)
        with CaptureQueriesContext(connection) as many:
            engine.run_all()
        self.assertEqual(len(few), len(many))


class CheckTests(CenterBase):
    """The checks answer to the data they name."""

    def state(self, check_id):
        return engine.run_one(BY_ID[check_id])

    def test_mfa(self):
        self.assertEqual(self.state('mfa_coverage')['state'], 'critical')
        self.admin.totpdevice_set.create(name='default', confirmed=True)
        self.assertEqual(self.state('mfa_coverage')['state'], 'ok')
        with override_settings(REQUIRE_2FA=False):
            self.assertEqual(self.state('mfa_required')['state'], 'attention')
        with override_settings(AZURE_SSO_TRUSTED_AS_2FA=True):
            self.assertEqual(self.state('mfa_exceptions')['state'], 'attention')

    def test_accounts(self):
        self.assertEqual(self.state('superusers')['state'], 'attention')      # one administrator
        User.objects.create_superuser('second', 's@planted.example', PW)
        self.assertEqual(self.state('superusers')['state'], 'ok')
        self.assertEqual(self.state('inactive_privileged')['state'], 'ok')
        self.person('gone', is_staff=True, is_active=False)
        self.assertEqual(self.state('inactive_privileged')['state'], 'attention')
        self.assertEqual(self.state('dormant_privileged')['state'], 'ok')
        User.objects.filter(username='second').update(last_login=timezone.now() - timedelta(days=91))
        self.assertEqual(self.state('dormant_privileged')['details'][0].split(':')[0], 'second')
        self.assertEqual(self.state('django_staff_flag')['state'], 'ok')
        self.person('flagged', is_staff=True)
        self.assertEqual(self.state('django_staff_flag')['state'], 'attention')

    def test_api_keys(self):
        from api.models import APIKey
        key, _raw = APIKey.create_key(self.org, self.admin, 'Export', resource_scopes={'assets': 'read'})
        self.assertEqual(self.state('stale_api_keys')['state'], 'ok')
        self.assertEqual(self.state('broad_api_keys')['state'], 'ok')
        APIKey.objects.filter(pk=key.pk).update(last_used_at=timezone.now() - timedelta(days=100), resource_scopes=None)
        self.assertEqual(self.state('stale_api_keys')['state'], 'attention')
        self.assertEqual(self.state('broad_api_keys')['state'], 'attention')

    def test_credential_age_uses_the_newest_recorded_change(self):
        from integrations.models import RMMConnection
        conn = RMMConnection.objects.create(organization=self.org, name='Old one', provider_type='tactical_rmm')
        self.assertEqual(self.state('integration_credentials')['state'], 'ok')
        RMMConnection.objects.filter(pk=conn.pk).update(created_at=timezone.now() - timedelta(days=500))
        self.assertEqual(self.state('integration_credentials')['state'], 'attention')
        entry = {'user': self.admin, 'action': 'update', 'object_type': 'integrations.RMMConnection',
                 'object_id': conn.pk}
        AuditLog.log(**entry, extra_data={'changed_fields': ['name']})
        self.assertEqual(self.state('integration_credentials')['state'], 'attention')
        AuditLog.log(**entry, extra_data={'changed_fields': ['encrypted_credentials']})
        self.assertEqual(self.state('integration_credentials')['state'], 'ok')

    def test_installed_version(self):
        for info, expected in (({'channels': {'never_checked': True}}, 'unknown'),
                               ({'channels': {}, 'update_available': True, 'target': {'version': '9.9.9'}}, 'attention'),
                               ({'channels': {}, 'update_available': False, 'stale': True}, 'unknown'),
                               ({'channels': {}, 'update_available': False, 'stale': False}, 'ok')):
            with mock.patch('core.updater.UpdateService.check_for_updates', return_value=info) as asked:
                self.assertEqual(self.state('app_version')['state'], expected)
                asked.assert_called_once_with(fetch=False)

    def test_scans(self):
        scan = PythonPackageScan.objects.create(total_packages=9)
        self.assertEqual(self.state('python_packages')['state'], 'ok')
        PythonPackageScan.objects.filter(pk=scan.pk).update(scan_date=timezone.now() - timedelta(days=30))
        self.assertEqual(self.state('python_packages')['state'], 'unknown')
        PythonPackageScan.objects.create(scan_succeeded=False, scan_error='/srv/planted failed')
        self.assertEqual(self.state('python_packages')['state'], 'unknown')
        PythonPackageScan.objects.create(critical_count=1, total_vulnerabilities=1, vulnerable_packages=1)
        self.assertEqual(self.state('python_packages')['state'], 'critical')

    def test_certificate(self):
        from monitoring.models import WebsiteMonitor
        SystemSetting.objects.update_or_create(pk=1, defaults={'site_url': 'https://msp.planted.example'})
        now = timezone.now()
        other = WebsiteMonitor.objects.create(organization=self.org, name='o', ssl_enabled=True, last_checked_at=now,
                                              url='https://x.example/?u=msp.planted.example',
                                              ssl_expires_at=now + timedelta(days=80))
        self.assertEqual(self.state('certificate')['state'], 'unknown')
        for expires, checked, expected in ((80, 0, 'ok'), (5, 0, 'attention'), (-1, 0, 'critical'), (80, 5, 'unknown')):
            WebsiteMonitor.objects.filter(pk=other.pk).update(
                url='https://msp.planted.example/', ssl_expires_at=now + timedelta(days=expires),
                last_checked_at=now - timedelta(days=checked))
            self.assertEqual(self.state('certificate')['state'], expected)

    def test_backup(self):
        self.assertEqual(self.state('offsite_backup')['state'], 'attention')
        for state, expected in (('ok', 'ok'), ('unverified', 'attention'), ('stale', 'critical'),
                                ('something new', 'unknown')):
            with mock.patch('core.offhost_backup.service.health', return_value={'state': state, 'detail': 'x'}):
                self.assertEqual(self.state('offsite_backup')['state'], expected)
        from vault.models_rotation import VaultMigrationRun
        self.assertEqual(self.state('restore_evidence')['state'], 'attention')
        run = VaultMigrationRun.objects.create(stage='restore_test', ok=True)
        self.assertEqual(self.state('restore_evidence')['state'], 'ok')
        VaultMigrationRun.objects.filter(pk=run.pk).update(at=timezone.now() - timedelta(days=100))
        self.assertEqual(self.state('restore_evidence')['state'], 'attention')

    def test_audit_chain(self):
        from audit.models import AuditChainState
        self.assertEqual(self.state('audit_chain')['state'], 'unknown')
        AuditChainState.objects.update_or_create(pk=1, defaults={'head_seq': 4, 'verify_ok': True,
                                                                 'verified_at': timezone.now()})
        self.assertEqual(self.state('audit_chain')['state'], 'ok')
        AuditChainState.objects.update(verified_at=timezone.now() - timedelta(days=3))
        self.assertEqual(self.state('audit_chain')['state'], 'attention')
        AuditChainState.objects.update(verify_ok=False)
        self.assertEqual(self.state('audit_chain')['state'], 'critical')

    def test_approvals_grants_and_links(self):
        from core.models import SecureNote
        from vault.models import Password, VaultRevealRequest
        entry = Password.objects.create(organization=self.org, title='Planted entry')
        self.assertEqual(self.state('reveal_approvals')['state'], 'ok')
        req = VaultRevealRequest.objects.create(password=entry, requester=self.admin, justification='x')
        self.assertEqual(self.state('reveal_approvals')['state'], 'ok')
        VaultRevealRequest.objects.filter(pk=req.pk).update(requested_at=timezone.now() - timedelta(hours=30))
        self.assertEqual(self.state('reveal_approvals')['state'], 'attention')
        self.assertEqual(self.state('reveal_grants')['state'], 'ok')
        self.assertEqual(self.state('public_links')['state'], 'ok')
        SecureNote.objects.create(sender=self.admin, title='t', link_only=True, access_token_hash='h' * 64)
        self.assertEqual(self.state('public_links')['state'], 'attention')


class ExceptionTests(CenterBase):

    def setUp(self):
        super().setUp()
        patcher = only('mfa_coverage', fixed('attention'))
        patcher.start()
        self.addCleanup(patcher.stop)
        engine.run_all()

    def test_covers_one_check_and_keeps_its_state(self):
        before = engine.overview()
        self.add()
        after = engine.overview()
        row = self.row('mfa_coverage')
        self.assertEqual((row['state'], row['open']), ('attention', False))
        self.assertEqual((after['open'], after['covered']), (before['open'] - 1, 1))
        self.assertEqual(after['counts'], before['counts'])

    def test_expires_on_its_own(self):
        self.add(days=2)
        exc = SecurityCheckException.objects.get()
        with mock.patch('core.security_center.engine.timezone.now', return_value=exc.expires_at):
            self.assertTrue(self.row('mfa_coverage')['open'])
        SecurityCheckException.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertTrue(self.row('mfa_coverage')['open'])
        self.assertEqual(SecurityCheckException.objects.get().status(), 'expired')
        self.assertContains(self.c.get(reverse('core:security_center')), 'Rollout planned with the team')

    def test_stops_when_the_owner_leaves(self):
        owner = User.objects.create_superuser('second', 's@planted.example', PW)
        self.add(owner=owner)
        self.assertFalse(self.row('mfa_coverage')['open'])
        owner.is_superuser = False
        owner.save()
        self.assertTrue(self.row('mfa_coverage')['open'])
        owner.delete()
        exc = SecurityCheckException.objects.get()
        self.assertEqual((exc.owner, exc.owner_name, exc.status()), (None, 'second', 'no_owner'))

    def test_a_result_that_turns_critical_counts_again(self):
        self.add()
        with only('mfa_coverage', fixed('critical')):
            engine.run_all()
            self.assertTrue(self.row('mfa_coverage')['open'])
            self.add()
        self.assertEqual(SecurityCheckException.objects.count(), 1)

    def test_required_and_bounded_fields(self):
        outsider = self.person('outsider')
        for bad in ({'reason': ''}, {'reason': 'short'}, {'reason': 'x' * 501}, {'days': ''}, {'days': 0},
                    {'days': engine.MAX_EXCEPTION_DAYS + 1}, {'days': '-5'}, {'days': '²'}, {'owner': outsider},
                    {'check': 'nothing'}, {'check': 'default_password'}):
            with self.subTest(bad=bad):
                self.add(**bad)
                self.assertEqual(SecurityCheckException.objects.count(), 0)

    def test_history_is_kept(self):
        self.add()
        self.add(reason='A second and better reason')
        first, second = SecurityCheckException.objects.order_by('pk')
        self.assertEqual((first.status(), second.status()), ('ended', 'active'))
        self.c.post(reverse('core:security_center_exception_end', args=[second.pk]))
        second.refresh_from_db()
        self.assertEqual((second.status(), second.ended_by_name), ('ended', 'plantedadmin'))
        ended = second.ended_at
        self.c.post(reverse('core:security_center_exception_end', args=[second.pk]))
        second.refresh_from_db()
        self.assertEqual(second.ended_at, ended)
        self.assertEqual(SecurityCheckException.objects.count(), 2)


class AuditTests(CenterBase):

    def entries(self):
        return AuditLog.objects.filter(object_type='security_center')

    def test_views_exports_and_exceptions_are_recorded_without_content(self):
        with only('mfa_coverage', fixed('attention', 'Planted observation 77.')):
            for name in GET_URLS:
                self.c.get(reverse(name))
            self.c.post(reverse('core:security_center_recheck'))
            self.add(reason='Planted reason for the audit')
            self.c.post(reverse('core:security_center_exception_end', args=[SecurityCheckException.objects.get().pk]))
        rows = list(self.entries().order_by('pk'))
        self.assertEqual([r.extra_data['operation'] for r in rows], [
            'security_center_view', 'security_center_report', 'security_center_export', 'security_center_recheck',
            'security_center_exception', 'security_center_exception'])
        self.assertEqual([r.action for r in rows], ['read', 'export', 'export', 'read', 'create', 'update'])
        text = ' '.join(f'{r.description} {r.object_repr} {json.dumps(r.extra_data)}' for r in rows)
        self.assertNotIn('Planted', text)

    def test_no_file_and_no_exception_without_an_audit_entry(self):
        with only('mfa_coverage', fixed('attention')):
            engine.run_all()
            with mock.patch('audit.guard._write', side_effect=OSError('audit down')):
                for name in GET_URLS[1:]:
                    resp = self.c.get(reverse(name))
                    self.assertEqual(resp.status_code, 503)
                    self.assertNotIn(b'mfa_coverage', resp.content)
                self.assertEqual(self.add().status_code, 503)
        self.assertEqual(SecurityCheckException.objects.count(), 0)


class RedactionTests(CenterBase):
    PLANTED = ('plantedadmin', 'planted.admin@planted.example', 'Plantedcustomer', 'msp.planted.example',
               'portal.planted.example', '203.0.113.77', '2001:db8::77', '/srv/planted/keys.env', 'plantedreason',
               'planted-detail')

    def setUp(self):
        super().setUp()
        SystemSetting.objects.update_or_create(pk=1, defaults={
            'site_url': 'https://msp.planted.example', 'portal_hostname': 'portal.planted.example'})
        text = ('Host msp.planted.example and PORTAL.planted.example at 203.0.113.77 and 2001:db8::77, mail '
                'planted.admin@planted.example, file /srv/planted/keys.env, link https://msp.planted.example/x?t=1.')
        patcher = only('mfa_coverage', fixed('attention', text, details=['planted-detail', 'plantedadmin']))
        patcher.start()
        self.addCleanup(patcher.stop)
        engine.run_all()
        self.add(reason='plantedreason at 203.0.113.77 for Plantedcustomer')

    def test_report_and_export_hold_no_planted_value(self):
        for name in GET_URLS[1:]:
            body = self.c.get(reverse(name)).content.decode()
            for value in self.PLANTED:
                with self.subTest(url=name, value=value):
                    self.assertNotIn(value.lower(), body.lower())
        # The administrators' page does show the details and the reason.
        page = self.c.get(reverse('core:security_center'))
        self.assertContains(page, 'planted-detail')
        self.assertContains(page, 'plantedreason')

    def test_export_contract(self):
        resp = self.c.get(reverse('core:security_center_export'))
        self.assertIn('attachment', resp['Content-Disposition'])
        data = resp.json()
        self.assertEqual((data['schemaVersion'], data['redacted'], data['summary']['total']), (1, True, len(CHECKS)))
        for key in ('version', 'commit', 'generatedAt', 'oldestCheckAt', 'scope', 'limitations', 'exceptions'):
            self.assertIn(key, data)
        self.assertIn('not a certification', data['statement'])
        for c in data['checks']:
            for key in ('severity', 'affectedScope', 'state', 'observed', 'checkedAt', 'recommendedSteps',
                        'verification', 'rollback'):
                self.assertTrue(c[key], (c['id'], key))
        exc = data['exceptions'][0]
        self.assertEqual((exc['checkId'], exc['status'], exc['reasonRecorded']), ('mfa_coverage', 'active', True))
        self.assertIn('storage_encryption', data['notMeasured'])

    def test_ordinary_text_survives(self):
        for text in ('Installed version 3.17.930.', 'Last check 2026-12-29 22:10.', '3 of 4 accounts and/or keys.',
                     '2026-12-29T22:10:44+00:00'):
            self.assertEqual(report.scrub(text), text)

    def test_catalogue_text_is_not_redacted(self):
        self.assertNotIn(report.WITHHELD, json.dumps([c for c in report.build()['checks'] if c['id'] != 'mfa_coverage']))


class PageTests(CenterBase):

    def body(self, name):
        return self.c.get(reverse(name)).content.decode()

    def test_page_basics(self):
        html = self.body('core:security_center')
        self.assertEqual(check_html(html), [])
        main = html.split('id="main-content"', 1)[1]
        self.assertEqual(len(re.findall(r'<h1\b', main)), 1)
        for c in CHECKS:
            self.assertIn(f'id="check-{c.id}"', main)
        # Every result is written out, not only coloured.
        for state, label in re.findall(r'data-state="(\w+)">.*?ui-badge--\w+">([^<]+)<', main, re.DOTALL):
            self.assertEqual(label, base.STATES[state][0])
        ids = re.findall(r'\bid="([^"]+)"', main)
        self.assertEqual(sorted(i for i in set(ids) if ids.count(i) > 1), [])

    def test_report_basics(self):
        html = self.body('core:security_center_report')
        self.assertEqual(check_html(html), [])
        self.assertIn('<html lang="en">', html)
        self.assertEqual(html.count('<h1'), 1)
        self.assertNotRegex(html, r'<th(?![^>]*scope=)[ >]')
        self.assertNotIn('<script', html)
        self.assertIn('not a certification', html)

    def test_evidence_configuration_and_customers_are_apart(self):
        html = self.body('core:security_center')
        for anchor in ('sc-installation', 'sc-release', 'sc-customers'):
            self.assertIn(f'aria-labelledby="{anchor}"', html)

    def test_listed_in_the_security_settings(self):
        self.assertIn(reverse('core:security_center'), self.body('core:security_features'))
