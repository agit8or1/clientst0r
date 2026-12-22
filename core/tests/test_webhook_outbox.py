"""Durable outbound webhook delivery (roadmap 51.98 for vault events, every event since 59.19).

`password.*` and `vault.*` events are stored in `WebhookOutbox` with the
change, delivered after commit, and retried by the scheduler with backoff
until the receiver accepts them; every attempt carries the same event id.
"""
import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from core import webhook_outbox
from core.models import WebhookDelivery, WebhookOutbox

from .test_webhook_events import WebhookEventTestBase

SECRET = 'Hunter2-Plaintext!'


@override_settings(WEBHOOK_DELIVERY_ASYNC=False)
class WebhookOutboxTests(WebhookEventTestBase):

    def make_password(self, title='Router admin'):
        from vault.models import Password
        pw = Password(organization=self.org, title=title, username='admin-user', notes='private note')
        pw.set_password(SECRET)
        pw.save()
        return pw

    def _due_now(self):
        WebhookOutbox.objects.update(next_attempt_at=timezone.now() - timedelta(seconds=1))

    def test_stored_with_the_change_and_delivered_after_commit(self):
        hook = self.hook(['password.created'], secret='s3cret')
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            pw = self.make_password()
            row = WebhookOutbox.objects.get()
        self.assertEqual((row.webhook_id, row.event_type, row.status), (hook.pk, 'password.created', 'pending'))
        self.assertEqual(row.data, {'password_id': pw.pk, 'title': 'Router admin',
                                    'password_type': pw.password_type, 'folder_id': None})
        self.assertEqual(self.session.calls, [])  # nothing sent before commit
        for cb in callbacks:
            cb()
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('delivered', 1))
        call = self.session.calls[0]
        body = json.loads(call['data'])
        self.assertEqual(body['event_id'], str(row.event_id))
        self.assertEqual(call['headers']['X-Webhook-Event-Id'], str(row.event_id))
        self.assertEqual(body['timestamp'], int(row.created_at.timestamp()))
        for needle in (SECRET, 'admin-user', 'private note'):
            self.assertNotIn(needle, call['data'])
            self.assertNotIn(needle, json.dumps(row.data))

    def test_rolled_back_change_stores_and_sends_nothing(self):
        self.hook(['password.created'])
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    self.make_password()
                    self.assertEqual(WebhookOutbox.objects.count(), 1)
                    raise RuntimeError('change refused')
            except RuntimeError:
                pass
        self.assertEqual(WebhookOutbox.objects.count(), 0)
        self.assertEqual(self.session.calls, [])

    def test_lost_first_attempt_is_delivered_by_the_scheduler(self):
        # A restart between commit and delivery: the on-commit callback never runs.
        self.hook(['password.updated', 'password.created'])
        with self.captureOnCommitCallbacks(execute=False):
            self.make_password()
        self.assertEqual(self.session.calls, [])
        out = StringIO()
        call_command('webhook_outbox', stdout=out)
        self.assertIn('1 delivered', out.getvalue())
        self.assertEqual(WebhookOutbox.objects.get().status, 'delivered')
        self.assertEqual(len(self.session.calls), 1)

    def test_retries_with_backoff_keep_the_event_id_then_give_up(self):
        self.hook(['password.created'])
        self.session.fail = True
        self.run_commit(self.make_password)
        row = WebhookOutbox.objects.get()
        self.assertEqual((row.status, row.attempts), ('pending', 1))
        self.assertGreater(row.next_attempt_at, timezone.now() + timedelta(seconds=50))
        self.assertIn('receiver unreachable', row.last_error)
        # Not due yet: nothing is sent.
        self.assertEqual(webhook_outbox.tick()['due'], 0)
        for _ in range(webhook_outbox.MAX_ATTEMPTS - 1):
            self._due_now()
            webhook_outbox.tick()
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('dead', webhook_outbox.MAX_ATTEMPTS))
        ids = {json.loads(c['data'])['event_id'] for c in self.session.calls}
        self.assertEqual(ids, {str(row.event_id)})
        self.assertEqual(len(self.session.calls), webhook_outbox.MAX_ATTEMPTS)
        self.assertEqual(WebhookDelivery.objects.filter(status='failed').count(), webhook_outbox.MAX_ATTEMPTS)
        # A dead row is never sent again.
        self._due_now()
        self.assertEqual(webhook_outbox.tick()['due'], 0)

    def test_recovers_after_a_failure(self):
        self.hook(['password.created'])
        self.session.fail = True
        self.run_commit(self.make_password)
        self.session.fail = False
        self._due_now()
        self.assertEqual(webhook_outbox.tick()['delivered'], 1)
        row = WebhookOutbox.objects.get()
        self.assertEqual((row.status, row.attempts, row.last_error), ('delivered', 2, ''))

    def test_a_claimed_row_is_not_sent_twice(self):
        self.hook(['password.created'])
        with self.captureOnCommitCallbacks(execute=False):
            self.make_password()
        row = WebhookOutbox.objects.get()
        now = timezone.now()
        self.assertTrue(webhook_outbox._claim(row.pk, now))
        self.assertFalse(webhook_outbox._claim(row.pk, now))
        self.assertEqual(webhook_outbox.deliver_one(row.pk), '')
        self.assertEqual(self.session.calls, [])
        # The lease runs out (a worker died mid-send): another worker may take it.
        self.assertTrue(webhook_outbox._claim(row.pk, now + webhook_outbox.LEASE + timedelta(seconds=1)))

    def test_switched_off_webhook_is_cancelled_not_sent(self):
        hook = self.hook(['password.created'])
        with self.captureOnCommitCallbacks(execute=False):
            self.make_password()
        hook.is_active = False
        hook.save()
        webhook_outbox.tick()
        self.assertEqual(WebhookOutbox.objects.get().status, 'cancelled')
        self.assertEqual(self.session.calls, [])

    def test_only_subscribed_hooks_of_the_customer_get_rows(self):
        self.hook(['password.created'], org=self.other)
        self.hook(['password.deleted'])
        self.run_commit(self.make_password)
        self.assertEqual(WebhookOutbox.objects.count(), 0)

    def test_other_events_are_stored_too(self):
        # 59.19: every event goes through the outbox, not only vault events.
        from assets.models import Asset
        self.hook(['asset.created'])
        with self.captureOnCommitCallbacks(execute=False):
            Asset.objects.create(organization=self.org, name='S1', asset_type='server')
        row = WebhookOutbox.objects.get()
        self.assertEqual((row.event_type, row.status), ('asset.created', 'pending'))
        self.assertEqual(self.session.calls, [])  # the process "died" before the first attempt
        webhook_outbox.tick()
        row.refresh_from_db()
        self.assertEqual(row.status, 'delivered')
        self.assertEqual(json.loads(self.session.calls[0]['data'])['event_id'], str(row.event_id))
        self.assertEqual(self.session.calls[0]['headers']['X-Webhook-Event-Id'], str(row.event_id))

    def test_rolled_back_asset_stores_and_sends_nothing(self):
        from assets.models import Asset
        self.hook(['asset.created'])
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    Asset.objects.create(organization=self.org, name='S1', asset_type='server')
                    raise RuntimeError('refused')
            except RuntimeError:
                pass
        self.assertEqual(WebhookOutbox.objects.count(), 0)
        self.assertEqual(self.session.calls, [])

    def test_crash_after_send_before_mark_redelivers_with_the_same_event_id(self):
        # The receiver got the event, then the worker died before recording it:
        # the lease runs out and the retry carries the same id for the receiver to drop.
        from assets.models import Asset
        from core import webhook_sender
        self.hook(['asset.created'])
        with self.captureOnCommitCallbacks(execute=False):
            Asset.objects.create(organization=self.org, name='S1', asset_type='server')
        row = WebhookOutbox.objects.get()
        real = webhook_sender.deliver_webhook

        def send_then_die(*args, **kwargs):
            real(*args, **kwargs)
            raise SystemExit('worker killed')  # not an Exception: nothing records the outcome
        with mock.patch('core.webhook_sender.deliver_webhook', side_effect=send_then_die):
            with self.assertRaises(SystemExit):
                webhook_outbox.deliver_one(row.pk)
        row.refresh_from_db()
        self.assertEqual((row.status, row.attempts), ('pending', 1))
        self.assertEqual(webhook_outbox.tick()['due'], 0)  # still leased
        WebhookOutbox.objects.filter(pk=row.pk).update(claimed_until=timezone.now() - timedelta(seconds=1))
        webhook_outbox.tick()
        row.refresh_from_db()
        self.assertEqual(row.status, 'delivered')
        ids = [c['headers']['X-Webhook-Event-Id'] for c in self.session.calls]
        self.assertEqual(ids, [str(row.event_id)] * 2)

    def test_storage_failure_never_breaks_the_change(self):
        self.hook(['password.created'])
        with mock.patch.object(WebhookOutbox.objects, 'create', side_effect=RuntimeError('db')):
            pw = self.run_commit(self.make_password)
        from vault.models import Password
        self.assertTrue(Password.objects.filter(pk=pw.pk).exists())

    def test_prune_keeps_recent_and_dead_rows(self):
        hook = self.hook(['password.created'])
        old = timezone.now() - timedelta(days=40)
        for status in ('delivered', 'dead', 'pending'):
            r = WebhookOutbox.objects.create(webhook=hook, event_type='password.created', status=status,
                                             next_attempt_at=timezone.now() + timedelta(days=1))
            WebhookOutbox.objects.filter(pk=r.pk).update(created_at=old)
        self.assertEqual(webhook_outbox.prune(), 1)
        self.assertEqual(sorted(WebhookOutbox.objects.values_list('status', flat=True)), ['dead', 'pending'])

    def test_scheduler_runs_the_outbox(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        self.assertEqual(COMMAND_TASKS['webhook_outbox'], ('webhook_outbox', []))
        self.assertIn('webhook_outbox', dict(ScheduledTask.TASK_TYPES))
        self.assertTrue(any(d['task_type'] == 'webhook_outbox' for d in ScheduledTask.PERIODIC_COMMAND_DEFAULTS))

