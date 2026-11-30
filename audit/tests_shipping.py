"""94.1: the external copy of the audit chain (audit.shipping)."""
import json
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit import chain, shipping
from audit.models import AuditChainState, AuditLog, AuditShipTarget
from core.tests.test_navbar_grouping import TEST_MIDDLEWARE


def _log(n):
    rows = [AuditLog.objects.create(action='update', username='u', description=f'entry {i}') for i in range(n)]
    chain.seal()
    return rows


class FakeSock:
    def __init__(self):
        self.data = b''
        self.closed = False

    def sendall(self, b):
        self.data += b

    def close(self):
        self.closed = True


def _frames(data):
    """Split RFC 5425 octet-counted frames."""
    out = []
    while data:
        n, rest = data.split(b' ', 1)
        out.append(rest[:int(n)].decode('utf-8'))
        data = rest[int(n):]
    return out


class _Resp:
    def __init__(self, code):
        self.status_code = code


class FakeSession:
    def __init__(self, codes=(200,)):
        self.codes, self.calls = list(codes), []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return _Resp(self.codes.pop(0) if len(self.codes) > 1 else self.codes[0])


class SyslogTests(TestCase):
    def setUp(self):
        self.t = AuditShipTarget.objects.create(name='siem', kind='syslog_tls', host='logs.example.com', port=6514)

    def test_every_sealed_entry_goes_out_in_order_with_its_seal(self):
        rows = _log(3)
        sock = FakeSock()
        with mock.patch.object(shipping, '_open_syslog', return_value=sock):
            self.assertEqual(shipping.ship_target(self.t), 3)
        frames = _frames(sock.data)
        self.assertEqual(len(frames), 3)
        for frame, row in zip(frames, AuditLog.objects.filter(pk__in=[r.pk for r in rows]).order_by('chain_seq')):
            self.assertTrue(frame.startswith('<110>1 '))
            self.assertIn(f'seq="{row.chain_seq}" mac="{row.chain_mac}"', frame)
            body = json.loads(frame.split('﻿', 1)[1])
            self.assertEqual((body['chain_seq'], body['description'], body['format']),
                             (row.chain_seq, row.description, shipping.FORMAT))
        self.t.refresh_from_db()
        self.assertEqual(self.t.shipped_through_seq, AuditChainState.get().head_seq)
        self.assertIsNotNone(self.t.last_ok_at)
        self.assertTrue(sock.closed)

    def test_only_new_entries_are_sent_next_time(self):
        _log(2)
        with mock.patch.object(shipping, '_open_syslog', return_value=FakeSock()):
            shipping.ship_target(self.t)
        _log(1)
        sock = FakeSock()
        self.t.refresh_from_db()
        with mock.patch.object(shipping, '_open_syslog', return_value=sock):
            self.assertEqual(shipping.ship_target(self.t), 1)
        self.assertEqual(len(_frames(sock.data)), 1)

    def test_batches_resume_where_they_stopped(self):
        _log(5)
        with mock.patch.object(shipping, 'BATCH', 2), \
                mock.patch.object(shipping, '_open_syslog', side_effect=lambda t: FakeSock()):
            self.assertEqual(shipping.ship_target(self.t), 5)

    def test_cloud_metadata_and_unresolvable_hosts_are_refused(self):
        with self.assertRaises(shipping.ShipError):
            shipping._resolve('169.254.169.254', 6514)
        with mock.patch('socket.getaddrinfo', side_effect=OSError('nx')):
            with self.assertRaises(shipping.ShipError):
                shipping._resolve('nowhere.invalid', 6514)

    def test_a_failure_is_recorded_and_backs_off_without_losing_place(self):
        _log(2)
        with mock.patch.object(shipping, '_open_syslog', side_effect=shipping.ShipError('refused')):
            self.assertEqual(shipping.ship_target(self.t), 0)
        self.t.refresh_from_db()
        self.assertEqual((self.t.shipped_through_seq, self.t.failures, self.t.last_error), (0, 1, 'refused'))
        self.assertGreater(self.t.next_attempt_at, timezone.now())
        # Not due yet: the tick skips it.
        with mock.patch.object(shipping, '_open_syslog') as opened:
            shipping.tick()
        opened.assert_not_called()
        # Due again: it catches up and clears the error.
        AuditShipTarget.objects.filter(pk=self.t.pk).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        with mock.patch.object(shipping, '_open_syslog', return_value=FakeSock()):
            self.assertEqual(shipping.tick(), {'siem': 2})
        self.t.refresh_from_db()
        self.assertEqual((self.t.failures, self.t.last_error), (0, ''))

    def test_backoff_doubles_up_to_an_hour(self):
        self.assertEqual(shipping._backoff(1), timedelta(minutes=2))
        self.assertEqual(shipping._backoff(3), timedelta(minutes=8))
        self.assertEqual(shipping._backoff(20), timedelta(minutes=60))

    def test_one_failing_destination_does_not_stop_the_others(self):
        other = AuditShipTarget.objects.create(name='web', kind='https', url='https://collector.example.com/in')
        _log(2)
        with mock.patch.object(shipping, '_open_syslog', side_effect=RuntimeError('boom')), \
                mock.patch.object(shipping, '_session', return_value=FakeSession()), \
                mock.patch('core.safe_http.validate_url', return_value='ok'):
            out = shipping.tick()
        self.assertEqual(out, {'siem': 0, 'web': 2})
        self.t.refresh_from_db()
        self.assertIn('RuntimeError', self.t.last_error)
        other.refresh_from_db()
        self.assertEqual(other.last_error, '')

    def test_chain_tick_ships(self):
        _log(1)
        with mock.patch.object(shipping, '_open_syslog', return_value=FakeSock()) as opened:
            chain.tick()
        opened.assert_called()


class HttpsTests(TestCase):
    def setUp(self):
        self.t = AuditShipTarget.objects.create(name='web', kind='https', url='https://collector.example.com/in',
                                                token='s3cret-token')
        p = mock.patch('core.safe_http.validate_url', return_value='ok')
        p.start()
        self.addCleanup(p.stop)

    def test_json_lines_with_bearer_and_no_redirects(self):
        _log(2)
        session = FakeSession()
        with mock.patch.object(shipping, '_session', return_value=session):
            self.assertEqual(shipping.ship_target(self.t), 2)
        url, kw = session.calls[0]
        self.assertEqual(url, 'https://collector.example.com/in')
        self.assertEqual(kw['headers']['Authorization'], 'Bearer s3cret-token')
        self.assertEqual(kw['headers']['Content-Type'], 'application/x-ndjson')
        self.assertFalse(kw['allow_redirects'])
        self.assertEqual(kw['timeout'], (shipping.CONNECT_TIMEOUT, shipping.IO_TIMEOUT))
        lines = [json.loads(x) for x in kw['data'].decode().strip().split('\n')]
        self.assertEqual([x['chain_seq'] for x in lines], [1, 2])

    def test_splunk_hec_format(self):
        self.t.http_format = 'splunk_hec'
        self.t.save()
        _log(1)
        session = FakeSession()
        with mock.patch.object(shipping, '_session', return_value=session):
            shipping.ship_target(self.t)
        kw = session.calls[0][1]
        self.assertEqual(kw['headers']['Authorization'], 'Splunk s3cret-token')
        self.assertEqual(json.loads(kw['data'].decode())['event']['chain_seq'], 1)

    def test_a_non_2xx_answer_is_a_failure(self):
        _log(1)
        with mock.patch.object(shipping, '_session', return_value=FakeSession([503])):
            shipping.ship_target(self.t)
        self.t.refresh_from_db()
        self.assertEqual(self.t.shipped_through_seq, 0)
        self.assertIn('HTTP 503', self.t.last_error)

    def test_plain_http_is_refused(self):
        self.t.url = 'http://collector.example.com/in'
        with self.assertRaises(shipping.ShipError):
            shipping.send_https(self.t, [{'chain_seq': 1}])

    def test_the_token_is_stored_encrypted(self):
        from django.db import connection
        with connection.cursor() as c:
            c.execute('SELECT token FROM audit_ship_targets WHERE id = %s', [self.t.pk])
            raw = c.fetchone()[0]
        self.assertTrue(raw.startswith('enc2$'))
        self.assertNotIn('s3cret', raw)


class PruneAndWarningTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch('audit.chain.archive_dir', return_value=Path(tmp.name))
        p.start()
        self.addCleanup(p.stop)
        # Aged before sealing: the timestamp is part of the seal.
        self.rows = [AuditLog.objects.create(action='update', username='u', description=f'old {i}')
                     for i in range(4)]
        AuditLog.objects.filter(pk__in=[r.pk for r in self.rows]).update(
            timestamp=timezone.now() - timedelta(days=400))
        chain.seal()
        self.t = AuditShipTarget.objects.create(name='siem', kind='syslog_tls', host='logs.example.com')

    def test_nothing_is_pruned_before_the_copy_has_it(self):
        with self.assertRaises(chain.PruneRefused):
            chain.prune_before(timezone.now() - timedelta(days=365))
        self.assertEqual(AuditLog.objects.count(), 4)

    def test_pruning_stops_at_what_every_copy_has(self):
        AuditShipTarget.objects.filter(pk=self.t.pk).update(shipped_through_seq=2)
        deleted, _ = chain.prune_before(timezone.now() - timedelta(days=365))
        self.assertEqual(deleted, 2)
        self.assertEqual(AuditChainState.get().base_seq, 2)
        self.assertTrue(chain.verify()[0])

    def test_a_disabled_copy_does_not_hold_pruning(self):
        AuditShipTarget.objects.filter(pk=self.t.pk).update(enabled=False)
        deleted, _ = chain.prune_before(timezone.now() - timedelta(days=365))
        self.assertEqual(deleted, 4)

    def test_a_copy_an_hour_behind_is_a_system_warning(self):
        from core.system_warnings import _warnings_from_audit_shipping
        w = _warnings_from_audit_shipping()
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]['severity'], 'high')
        self.assertIn('4 entries behind', w[0]['title'])
        AuditShipTarget.objects.filter(pk=self.t.pk).update(shipped_through_seq=4)
        self.assertEqual(_warnings_from_audit_shipping(), [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ExternalCopyPageTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser('ec_su', 'su@msp.test', 'pw-ec-1!')
        self.other = User.objects.create_superuser('ec_other', 'other@msp.test', 'pw-ec-2!')
        self.client.force_login(self.su)
        self.url = reverse('audit:external_copy')

    def test_superusers_only(self):
        u = User.objects.create_user('ec_staff', 'st@msp.test', 'pw', is_staff=True)
        self.client.force_login(u)
        r = self.client.get(self.url)
        self.assertNotEqual(r.status_code, 200)

    def test_add_starts_from_the_retained_chain_and_hides_the_token(self):
        _log(3)
        AuditChainState.objects.filter(pk=1).update(base_seq=1)
        with mock.patch('core.safe_http.validate_url', return_value='ok'):
            self.client.post(self.url, {'action': 'add', 'name': 'web', 'kind': 'https',
                                        'url': 'https://collector.example.com/in', 'http_format': 'ndjson',
                                        'token': 'tok-never-shown'})
        t = AuditShipTarget.objects.get(name='web')
        self.assertEqual(t.shipped_through_seq, 1)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='audit_copy_added').exists())
        page = self.client.get(self.url).content.decode()
        self.assertIn('collector.example.com', page)
        self.assertNotIn('tok-never-shown', page)

    def test_bad_input_is_refused(self):
        for data in ({'kind': 'syslog_tls', 'name': 'x', 'host': ''},
                     {'kind': 'https', 'name': 'x', 'url': 'http://plain.example.com'},
                     {'kind': 'https', 'name': 'x', 'url': 'https://c.example.com', 'http_format': 'splunk_hec'},
                     {'kind': 'syslog_tls', 'name': 'x', 'host': 'h', 'ca_pem': 'not a cert'},
                     {'kind': 'ftp', 'name': 'x'}):
            with self.subTest(data=data):
                self.client.post(self.url, {'action': 'add', **data})
        self.assertFalse(AuditShipTarget.objects.exists())

    def test_rendering_the_page_contacts_nothing(self):
        AuditShipTarget.objects.create(name='siem', kind='syslog_tls', host='logs.example.com')
        with mock.patch.object(shipping, 'send', side_effect=AssertionError('sent on render')):
            self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_disable_and_remove_are_recorded_and_announced(self):
        t = AuditShipTarget.objects.create(name='siem', kind='syslog_tls', host='logs.example.com')
        mail.outbox.clear()
        self.client.post(self.url, {'action': 'disable', 'target': t.pk})
        t.refresh_from_db()
        self.assertFalse(t.enabled)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='audit_copy_disabled').exists())
        self.assertTrue(any('other@msp.test' in m.to for m in mail.outbox))
        self.client.post(self.url, {'action': 'delete', 'target': t.pk})
        self.assertFalse(AuditShipTarget.objects.exists())
        self.assertTrue(AuditLog.objects.filter(extra_data__event='audit_copy_removed').exists())
        self.assertEqual(sum('removed' in m.subject for m in mail.outbox), 1)

    def test_test_button(self):
        t = AuditShipTarget.objects.create(name='siem', kind='syslog_tls', host='logs.example.com')
        sock = FakeSock()
        with mock.patch.object(shipping, '_open_syslog', return_value=sock):
            r = self.client.post(self.url, {'action': 'test', 'target': t.pk}, follow=True)
        self.assertContains(r, 'Test message accepted')
        self.assertIn('seq="0"', _frames(sock.data)[0])
        with mock.patch.object(shipping, '_open_syslog', side_effect=shipping.ShipError('no route')):
            r = self.client.post(self.url, {'action': 'test', 'target': t.pk}, follow=True)
        self.assertContains(r, 'no route')
