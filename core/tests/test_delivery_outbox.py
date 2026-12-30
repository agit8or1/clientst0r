"""Durable background deliveries (roadmap 59.19).

Web push, mobile (Expo) push and vault incident notifications are stored in
`core.DeliveryOutbox` with the change, tried right after commit and retried by
the scheduler; browser-started Snyk scans are queued `SnykScan` rows. No real
outbound call is made: HTTP is mocked throughout.
"""
import json
import shutil
import tempfile
import threading
import uuid
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connections, transaction
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import delivery_outbox, snyk_queue
from core import testing_scratch_db as scratch_db
from core.models import DeliveryOutbox, Organization, SnykScan, SystemSetting, WebhookOutbox
from core.tests.test_admin_settings_fixes import TEST_MIDDLEWARE
from core.webhook_outbox import MAX_ATTEMPTS


def _due_now(model=DeliveryOutbox, using='default'):
    model.objects.using(using).update(next_attempt_at=timezone.now() - timedelta(seconds=1))


class _Handler:
    """Records calls; behaviour set per test."""

    def __init__(self, effect=None):
        self.calls = []
        self.effect = effect

    def __call__(self, row):
        self.calls.append((row.pk, row.event_id, row.attempts))
        if self.effect is not None:
            raise self.effect


@override_settings(DELIVERY_OUTBOX_ASYNC=False)
class OutboxLifecycleTests(TestCase):

    def setUp(self):
        self.handler = _Handler()
        p = mock.patch.object(delivery_outbox, 'handler_for', return_value=self.handler)
        p.start()
        self.addCleanup(p.stop)

    def test_enqueue_is_part_of_the_transaction(self):
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    delivery_outbox.enqueue('webpush', {'subscription_id': 1, 'title': 'x'})
                    self.assertEqual(DeliveryOutbox.objects.count(), 1)
                    raise RuntimeError('change refused')
            except RuntimeError:
                pass
        self.assertEqual(DeliveryOutbox.objects.count(), 0)
        self.assertEqual(self.handler.calls, [])

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            delivery_outbox.enqueue('carrier_pigeon', {})

    def test_storage_failure_never_breaks_the_change(self):
        with transaction.atomic():
            Organization.objects.create(name='Kept', slug='kept-59-19')
            with mock.patch('django.db.models.query.QuerySet.create', side_effect=RuntimeError('db')):
                self.assertIsNone(delivery_outbox.enqueue('webpush', {}))
        self.assertTrue(Organization.objects.filter(slug='kept-59-19').exists())

    def test_immediate_attempt_then_scheduler_does_not_send_again(self):
        with self.captureOnCommitCallbacks(execute=True):
            pk = delivery_outbox.enqueue('webpush', {'subscription_id': 1})
        row = DeliveryOutbox.objects.get(pk=pk)
        self.assertEqual((row.status, row.attempts), ('delivered', 1))
        _due_now()
        self.assertEqual(delivery_outbox.tick()['due'], 0)
        self.assertEqual(len(self.handler.calls), 1)

    def test_lost_first_attempt_is_delivered_by_the_scheduler(self):
        with self.captureOnCommitCallbacks(execute=False):
            delivery_outbox.enqueue('webpush', {'subscription_id': 1})
        self.assertEqual(self.handler.calls, [])
        out = StringIO()
        call_command('delivery_outbox', stdout=out)
        self.assertIn('1 delivered', out.getvalue())
        self.assertEqual(DeliveryOutbox.objects.get().status, 'delivered')

    def test_in_flight_immediate_attempt_is_not_sent_by_the_scheduler(self):
        with self.captureOnCommitCallbacks(execute=False):
            pk = delivery_outbox.enqueue('webpush', {'subscription_id': 1})
        self.assertTrue(delivery_outbox._claim(pk, timezone.now()))  # the worker holds it
        self.assertEqual(delivery_outbox.tick()['due'], 0)
        self.assertEqual(delivery_outbox.deliver_one(pk), '')
        self.assertEqual(self.handler.calls, [])

    def test_retry_with_backoff_then_dead(self):
        self.handler.effect = delivery_outbox.Retry('push service down')
        with self.captureOnCommitCallbacks(execute=True):
            pk = delivery_outbox.enqueue('webpush', {'subscription_id': 1})
        row = DeliveryOutbox.objects.get(pk=pk)
        self.assertEqual((row.status, row.attempts, row.last_error), ('pending', 1, 'push service down'))
        self.assertGreater(row.next_attempt_at, timezone.now() + timedelta(seconds=50))
        self.assertEqual(delivery_outbox.tick()['due'], 0)  # not due yet
        for _ in range(MAX_ATTEMPTS - 1):
            _due_now()
            delivery_outbox.tick()
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('dead', MAX_ATTEMPTS))
        self.assertEqual({c[1] for c in self.handler.calls}, {row.event_id})  # same id every attempt
        _due_now()
        self.assertEqual(delivery_outbox.tick()['due'], 0)  # a dead row is never sent again

    def test_recovers_after_a_failure(self):
        self.handler.effect = delivery_outbox.Retry('down')
        with self.captureOnCommitCallbacks(execute=True):
            pk = delivery_outbox.enqueue('webpush', {})
        self.handler.effect = None
        _due_now()
        self.assertEqual(delivery_outbox.tick()['delivered'], 1)
        row = DeliveryOutbox.objects.get(pk=pk)
        self.assertEqual((row.status, row.attempts, row.last_error), ('delivered', 2, ''))

    def test_unexpected_error_is_retried(self):
        self.handler.effect = KeyError('bug')
        with self.captureOnCommitCallbacks(execute=True):
            pk = delivery_outbox.enqueue('webpush', {})
        row = DeliveryOutbox.objects.get(pk=pk)
        self.assertEqual(row.status, 'pending')
        self.assertIn('KeyError', row.last_error)

    def test_give_up_and_cancel_are_final(self):
        self.handler.effect = delivery_outbox.GiveUp('refused 400')
        with self.captureOnCommitCallbacks(execute=True):
            a = delivery_outbox.enqueue('webpush', {})
        self.handler.effect = delivery_outbox.Cancel('subscription removed')
        with self.captureOnCommitCallbacks(execute=True):
            b = delivery_outbox.enqueue('webpush', {})
        self.assertEqual(DeliveryOutbox.objects.get(pk=a).status, 'dead')
        self.assertEqual(DeliveryOutbox.objects.get(pk=b).status, 'cancelled')

    def test_expired_row_is_dead_not_sent(self):
        with self.captureOnCommitCallbacks(execute=False):
            pk = delivery_outbox.enqueue('webpush', {}, expires_in=timedelta(hours=1))
        DeliveryOutbox.objects.filter(pk=pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        delivery_outbox.tick()
        row = DeliveryOutbox.objects.get(pk=pk)
        self.assertEqual(row.status, 'dead')
        self.assertIn('Expired', row.last_error)
        self.assertEqual(self.handler.calls, [])

    def test_crash_between_send_and_mark_resends_with_the_same_id_after_the_lease(self):
        def send_then_die(row):
            self.handler.calls.append((row.pk, row.event_id, row.attempts))
            raise SystemExit('worker killed')  # BaseException: nothing records the outcome
        with self.captureOnCommitCallbacks(execute=False):
            pk = delivery_outbox.enqueue('webpush', {})
        with mock.patch.object(delivery_outbox, 'handler_for', return_value=send_then_die):
            with self.assertRaises(SystemExit):
                delivery_outbox.deliver_one(pk)
        row = DeliveryOutbox.objects.get(pk=pk)
        self.assertEqual((row.status, row.attempts), ('pending', 1))
        self.assertEqual(delivery_outbox.tick()['due'], 0)  # still leased
        DeliveryOutbox.objects.filter(pk=pk).update(claimed_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(delivery_outbox.tick()['delivered'], 1)
        self.assertEqual([c[1] for c in self.handler.calls], [row.event_id, row.event_id])

    def test_prune_keeps_recent_pending_and_dead(self):
        old = timezone.now() - timedelta(days=40)
        for status in ('delivered', 'cancelled', 'dead', 'pending'):
            r = DeliveryOutbox.objects.create(kind='webpush', status=status,
                                              next_attempt_at=timezone.now() + timedelta(days=1))
            DeliveryOutbox.objects.filter(pk=r.pk).update(created_at=old)
        self.assertEqual(delivery_outbox.prune(), 2)
        self.assertEqual(sorted(DeliveryOutbox.objects.values_list('status', flat=True)), ['dead', 'pending'])

    def test_scheduler_runs_the_outbox_and_the_snyk_queue(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS, LONG_TASKS
        from core.models import ScheduledTask
        self.assertEqual(COMMAND_TASKS['delivery_outbox'], ('delivery_outbox', []))
        self.assertEqual(COMMAND_TASKS['snyk_scan_queue'], ('snyk_scan_queue', []))
        self.assertIn('snyk_scan_queue', LONG_TASKS)
        defaults = {d['task_type']: d for d in ScheduledTask.PERIODIC_COMMAND_DEFAULTS}
        for name in ('delivery_outbox', 'snyk_scan_queue'):
            self.assertIn(name, dict(ScheduledTask.TASK_TYPES))
            self.assertEqual((defaults[name]['interval_minutes'], defaults[name]['enabled']), (1, True))

    def test_dead_rows_raise_a_system_warning(self):
        from core import system_warnings
        self.assertEqual(system_warnings._warnings_from_delivery_outbox(), [])
        DeliveryOutbox.objects.create(kind='webpush', status='dead', next_attempt_at=timezone.now())
        warnings = system_warnings._warnings_from_delivery_outbox()
        self.assertEqual(len(warnings), 1)
        self.assertIn('/admin/core/deliveryoutbox/', warnings[0]['action_url'])


@override_settings(SECURE_SSL_REDIRECT=False)
class OutboxAdminTests(TestCase):

    def test_superuser_sees_and_requeues_dead_rows(self):
        admin = User.objects.create_superuser('outbox-admin', 'a@example.test', 'pw')
        row = DeliveryOutbox.objects.create(kind='webpush', status='dead', attempts=MAX_ATTEMPTS,
                                            next_attempt_at=timezone.now(), last_error='gone')
        from django.contrib.admin.sites import site
        from django.test import RequestFactory
        model_admin = site._registry[DeliveryOutbox]
        request = RequestFactory().post('/admin/core/deliveryoutbox/')
        request.user = admin
        request._messages = mock.Mock()
        self.assertFalse(model_admin.has_change_permission(request, row))
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertTrue(model_admin.has_retry_permission(request))
        with mock.patch('core.admin.messages'):
            model_admin.retry_now(request, DeliveryOutbox.objects.filter(pk=row.pk))
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('pending', 0))
        self.assertIn(WebhookOutbox, site._registry)
        staff = User.objects.create_user('outbox-staff', 'b@example.test', 'pw', is_staff=True)
        request.user = staff
        self.assertFalse(model_admin.has_retry_permission(request))


SCRATCH = 'delivery_outbox_file'


class ConcurrentDrainerTests(SimpleTestCase):
    """Two drainers on separate connections (file SQLite with production
    options, or a scratch MariaDB database) never send one row twice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.mkdtemp(prefix='delivery-outbox-')
        cls.databases = frozenset({SCRATCH})
        try:
            scratch_db.add(SCRATCH, cls.tmp, 'outbox', (DeliveryOutbox,))
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        scratch_db.remove(SCRATCH)
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def test_two_drainers_send_each_row_once(self):
        now = timezone.now()
        DeliveryOutbox.objects.using(SCRATCH).bulk_create([
            DeliveryOutbox(kind='webpush', payload={'n': i}, next_attempt_at=now, event_id=uuid.uuid4())
            for i in range(20)])
        ids = list(DeliveryOutbox.objects.using(SCRATCH).values_list('pk', flat=True))
        sent, lock, errors = [], threading.Lock(), []
        barrier = threading.Barrier(2)

        def handler(row):
            with lock:
                sent.append(row.pk)

        def drainer():
            try:
                barrier.wait(30)
                delivery_outbox.deliver_ids(ids, using=SCRATCH)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connections[SCRATCH].close()

        with mock.patch.object(delivery_outbox, 'handler_for', return_value=handler):
            threads = [threading.Thread(target=drainer) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        if errors:
            raise errors[0]
        self.assertEqual(sorted(sent), sorted(ids))  # every row once, none twice
        self.assertEqual(set(DeliveryOutbox.objects.using(SCRATCH).values_list('status', flat=True)),
                         {'delivered'})


# --------------------------------------------------------------------------
# Per kind, HTTP mocked
# --------------------------------------------------------------------------

FCM = 'https://fcm.googleapis.com/fcm/send/outbox-test'


def _ua_keys():
    import os
    from cryptography.hazmat.primitives.asymmetric import ec
    from psa import webpush
    key = ec.generate_private_key(ec.SECP256R1())
    return webpush.b64u_encode(webpush._public_bytes(key.public_key())), webpush.b64u_encode(os.urandom(16))


@override_settings(DELIVERY_OUTBOX_ASYNC=False)
class WebPushKindTests(TestCase):

    def setUp(self):
        from psa.models import WebPushSubscription
        self.user = User.objects.create_user('push-outbox', 'p@example.test', 'pw')
        p256dh, auth = _ua_keys()
        self.sub = WebPushSubscription.objects.create(user=self.user, endpoint=FCM, p256dh_key=p256dh,
                                                      auth_secret=auth)

    def _notify(self, status_code=201, execute=True):
        from psa import webpush
        with mock.patch('requests.Session.post', return_value=mock.Mock(status_code=status_code)) as post:
            with self.captureOnCommitCallbacks(execute=execute):
                n = webpush.notify_user(self.user, 'Ticket T-1 assigned', 'body', url='/psa/t/T-1/', tag='t')
        return n, post

    def test_stored_without_keys_and_sent_with_topic(self):
        n, post = self._notify()
        self.assertEqual(n, 1)
        row = DeliveryOutbox.objects.get()
        self.assertEqual(row.kind, 'webpush')
        self.assertEqual(row.payload['subscription_id'], self.sub.pk)
        stored = json.dumps(row.payload)
        self.assertNotIn(self.sub.p256dh_key, stored)
        self.assertNotIn(self.sub.auth_secret, stored)
        self.assertIsNotNone(row.expires_at)
        self.assertEqual(row.status, 'delivered')
        self.assertEqual(post.call_args.kwargs['headers']['Topic'], row.event_id.hex)
        self.assertEqual(post.call_args.kwargs['timeout'], (3.05, 6))

    def test_gone_subscription_cancels(self):
        self._notify(status_code=410)
        self.sub.refresh_from_db()
        self.assertFalse(self.sub.is_active)
        self.assertEqual(DeliveryOutbox.objects.get().status, 'cancelled')

    def test_server_error_retries_and_client_error_gives_up(self):
        self._notify(status_code=503)
        self.assertEqual(DeliveryOutbox.objects.get().status, 'pending')
        DeliveryOutbox.objects.all().delete()
        self._notify(status_code=400)
        self.assertEqual(DeliveryOutbox.objects.get().status, 'dead')

    def test_network_error_retries(self):
        import requests
        from psa import webpush
        with mock.patch('requests.Session.post', side_effect=requests.ConnectTimeout('slow')):
            with self.captureOnCommitCallbacks(execute=True):
                webpush.notify_user(self.user, 'x')
        row = DeliveryOutbox.objects.get()
        self.assertEqual((row.status, row.attempts), ('pending', 1))
        self.assertIn('unreachable', row.last_error)

    def test_unsubscribed_before_the_retry_is_cancelled(self):
        self._notify(execute=False)
        self.sub.is_active = False
        self.sub.save()
        with mock.patch('requests.Session.post') as post:
            delivery_outbox.tick()
        post.assert_not_called()
        self.assertEqual(DeliveryOutbox.objects.get().status, 'cancelled')


class _ExpoResponse:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@override_settings(DELIVERY_OUTBOX_ASYNC=False)
class ExpoPushKindTests(TestCase):

    TOKEN = 'ExponentPushToken[outbox-test-token]'

    def setUp(self):
        from field_ops.models import MobileDevice
        self.user = User.objects.create_user('expo-outbox', 'e@example.test', 'pw')
        self.device = MobileDevice.objects.create(user=self.user, device_id=uuid.uuid4(), platform='android',
                                                  expo_push_token=self.TOKEN)

    def _send(self, urlopen_effect=None, execute=True):
        from api_mobile.push import send_push_to_user
        with mock.patch('urllib.request.urlopen', side_effect=urlopen_effect or (lambda *a, **k: _ExpoResponse())) \
                as urlopen:
            with self.captureOnCommitCallbacks(execute=execute):
                n = send_push_to_user(self.user, 'Assigned', 'T-1', data={'kind': 'ticket', 'id': 7})
        return n, urlopen

    def test_stored_without_token_and_sent_with_delivery_id(self):
        n, urlopen = self._send()
        self.assertEqual(n, 1)
        row = DeliveryOutbox.objects.get()
        self.assertNotIn(self.TOKEN, json.dumps(row.payload))
        self.assertEqual(row.payload['device_ids'], [self.device.pk])
        self.assertEqual(row.status, 'delivered')
        req = urlopen.call_args.args[0]
        body = json.loads(req.data)
        self.assertEqual(body[0]['to'], self.TOKEN)
        self.assertEqual(body[0]['data'], {'kind': 'ticket', 'id': 7, 'delivery_id': str(row.event_id)})
        self.assertEqual(urlopen.call_args.kwargs['timeout'], 8)

    def test_nothing_happens_before_commit_and_rollback_stores_nothing(self):
        from api_mobile.push import send_push_to_user
        with mock.patch('urllib.request.urlopen') as urlopen:
            with self.captureOnCommitCallbacks(execute=True):
                try:
                    with transaction.atomic():
                        send_push_to_user(self.user, 'x', 'y')
                        raise RuntimeError('refused')
                except RuntimeError:
                    pass
        urlopen.assert_not_called()
        self.assertFalse(DeliveryOutbox.objects.exists())

    def test_server_error_retries_client_error_gives_up(self):
        import urllib.error

        def err(code):
            def raise_(*a, **k):
                raise urllib.error.HTTPError('https://exp.host', code, 'x', {}, None)
            return raise_
        self._send(urlopen_effect=err(503))
        self.assertEqual(DeliveryOutbox.objects.get().status, 'pending')
        DeliveryOutbox.objects.all().delete()
        self._send(urlopen_effect=err(400))
        self.assertEqual(DeliveryOutbox.objects.get().status, 'dead')

    def test_revoked_device_before_the_retry_is_cancelled(self):
        self._send(execute=False)
        self.device.revoked = True
        self.device.save()
        with mock.patch('urllib.request.urlopen') as urlopen:
            delivery_outbox.tick()
        urlopen.assert_not_called()
        self.assertEqual(DeliveryOutbox.objects.get().status, 'cancelled')


@override_settings(DELIVERY_OUTBOX_ASYNC=False, VAULT_NOTIFY_ASYNC=False, WEBHOOK_DELIVERY_ASYNC=False)
class VaultIncidentKindTests(TestCase):

    def setUp(self):
        from vault.models_security import VaultSecurityIncident
        self.org = Organization.objects.create(name='Vault outbox', slug='vault-outbox-59-19')
        self.admin = User.objects.create_superuser('vault-outbox-admin', 'va@example.test', 'pw')
        self.incident = VaultSecurityIncident.objects.create(
            rule_key='customer_spread', severity='high', actor_id=self.admin.pk, organization=self.org,
            dedupe_key='outbox-59-19', summary='5 customers in 5 minutes')

    def test_stored_in_the_transaction_with_ids_only(self):
        from vault import notify
        with self.captureOnCommitCallbacks(execute=False):
            notify.incident_opened(self.incident.pk)
        row = DeliveryOutbox.objects.get()
        self.assertEqual((row.kind, row.payload), ('vault_incident', {'event': 'opened',
                                                                      'incident_id': self.incident.pk}))
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    notify.incident_resolved(self.incident.pk)
                    raise RuntimeError('refused')
            except RuntimeError:
                pass
        self.assertEqual(DeliveryOutbox.objects.count(), 1)

    def test_lost_notification_is_sent_by_the_scheduler_once(self):
        from vault import notify
        with self.captureOnCommitCallbacks(execute=False):
            notify.incident_opened(self.incident.pk)
        with mock.patch('vault.notify._send_email', return_value=1) as email, \
                mock.patch('vault.notify._push_all', return_value=1) as push:
            delivery_outbox.tick()
            _due_now()
            delivery_outbox.tick()
        row = DeliveryOutbox.objects.get(kind='vault_incident')
        self.assertEqual(row.status, 'delivered')
        self.assertEqual((email.call_count, push.call_count), (1, 1))
        self.assertTrue({'push', 'email', 'webhook', 'mirror'} <= set(row.progress))

    def test_failed_email_retries_without_repeating_done_channels(self):
        from vault import notify
        with self.captureOnCommitCallbacks(execute=False):
            notify.incident_opened(self.incident.pk)
        with mock.patch('core.mailer.get_smtp_connection', side_effect=OSError('smtp down')), \
                mock.patch('vault.notify._push_all', return_value=1) as push, \
                mock.patch('core.webhook_events.fire') as fire:
            from vault.models_security import VaultSecuritySettings
            sec = VaultSecuritySettings.get_solo()
            sec.notify_email = True
            sec.save()
            delivery_outbox.tick()
            row = DeliveryOutbox.objects.get(kind='vault_incident')
            self.assertEqual(row.status, 'pending')
            self.assertIn('e-mail', row.last_error)
            self.assertNotIn('email', row.progress)
            self.assertIn('push', row.progress)
            _due_now()
            with mock.patch('vault.notify._send_email', return_value=1) as email:
                delivery_outbox.tick()
        row.refresh_from_db()
        self.assertEqual(row.status, 'delivered')
        self.assertEqual(email.call_count, 1)
        self.assertEqual(push.call_count, 1)  # not repeated by the retry
        self.assertEqual(fire.call_count, 1)

    def test_pushes_of_the_notification_are_their_own_rows(self):
        from psa.models import WebPushSubscription
        from vault import notify
        p256dh, auth = _ua_keys()
        WebPushSubscription.objects.create(user=self.admin, endpoint=FCM, p256dh_key=p256dh, auth_secret=auth)
        with mock.patch('requests.Session.post', return_value=mock.Mock(status_code=201)) as post:
            with self.captureOnCommitCallbacks(execute=True):
                notify.incident_opened(self.incident.pk)
        kinds = sorted(DeliveryOutbox.objects.values_list('kind', 'status'))
        self.assertEqual(kinds, [('vault_incident', 'delivered'), ('webpush', 'delivered')])
        self.assertEqual(post.call_count, 1)


@override_settings(SNYK_QUEUE_ASYNC=False)
class SnykQueueTests(TestCase):

    def setUp(self):
        s = SystemSetting.get_settings()
        s.snyk_enabled = True
        s.snyk_api_token = 'snyk-test-token'
        s.save()
        self.user = User.objects.create_superuser('snyk-queue', 's@example.test', 'pw')

    def test_queued_in_the_transaction_and_started_after_commit(self):
        with mock.patch('django.core.management.call_command') as cmd:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                scan = snyk_queue.queue_scan('open_source', self.user)
            self.assertEqual(SnykScan.objects.get().status, 'pending')
            cmd.assert_not_called()
            for cb in callbacks:
                cb()
        cmd.assert_called_once_with('run_snyk_scan', scan_id=scan.scan_id, user_id=self.user.pk,
                                    scan_type='open_source')
        scan.refresh_from_db()
        self.assertEqual((scan.status, scan.attempts), ('running', 1))
        self.assertIsNotNone(scan.claimed_until)

    def test_rolled_back_request_queues_nothing(self):
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    snyk_queue.queue_scan('code', self.user)
                    raise RuntimeError('refused')
            except RuntimeError:
                pass
        self.assertFalse(SnykScan.objects.exists())

    def test_scheduler_runs_a_scan_no_web_process_started(self):
        with self.captureOnCommitCallbacks(execute=False):
            scan = snyk_queue.queue_scan('iac', self.user)
        with mock.patch('django.core.management.call_command') as cmd:
            out = StringIO()
            call_command('snyk_scan_queue', stdout=out)
        self.assertIn('1 run', out.getvalue())
        self.assertEqual(cmd.call_args.kwargs['scan_id'], scan.scan_id)

    def test_one_claim_wins_and_a_dead_worker_lease_is_taken_over(self):
        with self.captureOnCommitCallbacks(execute=False):
            scan = snyk_queue.queue_scan('open_source', self.user)
        now = timezone.now()
        self.assertTrue(snyk_queue.claim(scan.pk, now))
        self.assertFalse(snyk_queue.claim(scan.pk, now))  # the second worker does not run it
        with mock.patch('django.core.management.call_command') as cmd:
            self.assertEqual(snyk_queue.tick()['due'], 0)
            cmd.assert_not_called()
            SnykScan.objects.filter(pk=scan.pk).update(claimed_until=now - timedelta(seconds=1))
            self.assertEqual(snyk_queue.tick()['ran'], 1)  # the worker died: run again
        scan.refresh_from_db()
        self.assertEqual(scan.attempts, 2)
        SnykScan.objects.filter(pk=scan.pk).update(claimed_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(snyk_queue.tick()['failed'], 1)  # interrupted twice: failed, not looping
        scan.refresh_from_db()
        self.assertEqual((scan.status, scan.error_message), ('failed', snyk_queue.INTERRUPTED))

    def test_scans_not_from_the_queue_are_never_picked_up(self):
        # A scan the scheduled security scan runs directly has no lease.
        SnykScan.objects.create(scan_id='scan-direct', scan_type='open_source', status='running')
        with mock.patch('django.core.management.call_command') as cmd:
            self.assertEqual(snyk_queue.tick(), {'due': 0, 'ran': 0, 'failed': 0})
        cmd.assert_not_called()

    def test_cancelled_or_switched_off_is_not_run(self):
        with self.captureOnCommitCallbacks(execute=False):
            a = snyk_queue.queue_scan('open_source', self.user)
            b = snyk_queue.queue_scan('code', self.user)
        SnykScan.objects.filter(pk=a.pk).update(status='cancelled', cancel_requested=True)
        s = SystemSetting.get_settings()
        s.snyk_enabled = False
        s.save()
        with mock.patch('django.core.management.call_command') as cmd:
            snyk_queue.tick()
        cmd.assert_not_called()
        b.refresh_from_db()
        self.assertEqual((b.status, b.error_message), ('failed', snyk_queue.SWITCHED_OFF))

    def test_command_runs_the_claimed_row_instead_of_creating_one(self):
        with self.captureOnCommitCallbacks(execute=False):
            scan = snyk_queue.queue_scan('open_source', self.user)
        self.assertTrue(snyk_queue.claim(scan.pk))
        with mock.patch('shutil.which', return_value=None), mock.patch('os.path.exists', return_value=False):
            call_command('run_snyk_scan', scan_id=scan.scan_id, scan_type='open_source', stdout=StringIO())
        self.assertEqual(SnykScan.objects.count(), 1)
        scan.refresh_from_db()
        self.assertEqual(scan.status, 'failed')  # no CLI here; the point is the same row


@override_settings(SNYK_QUEUE_ASYNC=True, SECURE_SSL_REDIRECT=False, MIDDLEWARE=TEST_MIDDLEWARE)
class SnykViewTests(TestCase):

    def setUp(self):
        s = SystemSetting.get_settings()
        s.snyk_enabled = True
        s.snyk_api_token = 'snyk-test-token'
        s.save()
        self.admin = User.objects.create_superuser('snyk-view', 'sv@example.test', 'pw')

    def _post(self, user, name='core:run_snyk_scan', query='?scan_type=code'):
        c = Client()
        c.force_login(user)
        with mock.patch('core.snyk_queue.start_now') as start, self.captureOnCommitCallbacks(execute=True):
            r = c.post(reverse(name) + query)
        return r, start

    def test_run_scan_queues_a_row_and_never_runs_on_the_request(self):
        r, start = self._post(self.admin)
        self.assertEqual(r.status_code, 200, r.content[:300])
        scan = SnykScan.objects.get(scan_id=r.json()['scan_id'])
        self.assertEqual((scan.status, scan.scan_type, scan.triggered_by_id), ('pending', 'code', self.admin.pk))
        start.assert_called_once_with(scan.pk)

    def test_full_scan_queues_the_types_ticked_on_the_snyk_page(self):
        SystemSetting.objects.update(snyk_test_code=True, snyk_test_container=False, snyk_test_iac=True)
        with mock.patch('core.delivery_outbox._kick') as kick:  # the OS package scan row (59.23)
            r, start = self._post(self.admin, 'core:run_full_scan', '')
        self.assertEqual(r.status_code, 200, r.content[:300])
        ids = r.json()['snyk_scan_ids']
        self.assertEqual(set(ids), {'open_source', 'code', 'iac'})
        self.assertEqual(SnykScan.objects.filter(status='pending', scan_id__in=ids.values()).count(), 3)
        self.assertEqual(start.call_count, 3)
        self.assertEqual(DeliveryOutbox.objects.filter(kind='package_scan', status='pending').count(), 1)
        kick.assert_called_once()

    def test_non_superuser_cannot_queue(self):
        staff = User.objects.create_user('snyk-staff', 'st@example.test', 'pw')
        r, start = self._post(staff)
        self.assertIn(r.status_code, (302, 403))
        self.assertFalse(SnykScan.objects.exists())
        start.assert_not_called()
