"""94.2: deleting audit log entries is a protected change.

The Maintenance page only requests a clean-up; a different approver
re-authenticates and approves it, and only then are the entries archived
and deleted (audit.chain.prune_before). On the host, `manage.py audit_chain
prune` still works and is recorded and announced."""
import io
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit import chain
from audit.models import AuditLog
from core.tests.test_navbar_grouping import TEST_MIDDLEWARE
from tech_access import protected, services
from tech_access.models import ProtectedChange, ProtectionSettings
from tech_access.testing import FakeRequest, approve_change


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AuditPruneApprovalTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name)
        p = mock.patch('audit.chain.archive_dir', return_value=self.archive)
        p.start()
        self.addCleanup(p.stop)
        self.alice = User.objects.create_superuser('alice', 'alice@msp.test', 'pw-alice')
        self.bob = User.objects.create_superuser('bob', 'bob@msp.test', 'pw-bob')
        ProtectionSettings.objects.update_or_create(pk=1, defaults={
            'recovery_email': 'security@msp.test', 'recovery_verified_at': timezone.now()})
        self.old = [AuditLog.log(user=self.alice, action='update', description=f'old {i}') for i in range(3)]
        AuditLog.objects.filter(pk__lte=self.old[-1].pk).update(timestamp=timezone.now() - timedelta(days=200))
        self.recent = AuditLog.log(user=self.alice, action='update', description='recent')

    def request_cleanup(self, user=None, days='90'):
        self.client.force_login(user or self.alice)
        return self.client.post(reverse('core:maintenance'), {'action': 'cleanup_audit_logs', 'days': days},
                                follow=True)

    def test_the_maintenance_page_only_requests_it(self):
        r = self.request_cleanup()
        self.assertContains(r, 'nothing is deleted yet')
        self.assertTrue(AuditLog.objects.filter(pk=self.old[0].pk).exists())
        change = services.pending_audit_prune()
        self.assertEqual(change.requested_by, self.alice)
        self.assertEqual(change.payload['days'], 90)
        self.assertIn('older than 90 days', change.summary)
        self.assertEqual(list(self.archive.iterdir()), [])
        # The page shows the pending request instead of a second form.
        page = self.client.get(reverse('core:maintenance')).content.decode()
        self.assertIn(f'Clean-up request #{change.pk} is waiting for approval', page)
        self.assertNotIn('name="action" value="cleanup_audit_logs"', page)
        # The recovery contact hears about the request.
        self.assertTrue(any('security@msp.test' in m.to for m in mail.outbox))

    def test_a_second_administrator_approves_and_it_runs(self):
        self.request_cleanup()
        change = approve_change(services.pending_audit_prune(), self.alice, 'pw-alice', self.bob, 'pw-bob')
        self.assertEqual(change.status, ProtectedChange.APPLIED)
        self.assertFalse(AuditLog.objects.filter(pk__in=[r.pk for r in self.old]).exists())
        self.assertTrue(AuditLog.objects.filter(pk=self.recent.pk).exists())
        self.assertEqual(len(list(self.archive.glob('audit-*.jsonl.gz'))), 1)
        rec = AuditLog.objects.get(extra_data__event='audit_log_cleanup')
        self.assertEqual((rec.extra_data['requested_by'], rec.extra_data['approved_by']), ('alice', 'bob'))
        self.assertGreaterEqual(rec.extra_data['deleted'], 3)
        self.assertTrue(chain.verify()[0])

    def test_the_cutoff_is_the_one_requested(self):
        """An entry that ages past 90 days while the request waits is not
        swept in: the approver approves what was asked."""
        self.request_cleanup()
        change = services.pending_audit_prune()
        # Two days later, the "recent" entry is 91 days old by a fresh
        # count but younger than the cut-off fixed at the request.
        AuditLog.objects.filter(pk=self.recent.pk).update(timestamp=timezone.now() - timedelta(days=89))
        from types import SimpleNamespace
        later = SimpleNamespace(now=lambda: timezone.now() + timedelta(days=2))
        with mock.patch('tech_access.services.timezone', later):
            approve_change(change, self.alice, 'pw-alice', self.bob, 'pw-bob')
        self.assertTrue(AuditLog.objects.filter(pk=self.recent.pk).exists())

    def test_the_requester_cannot_approve_it(self):
        self.request_cleanup()
        change = services.pending_audit_prune()
        r = FakeRequest(self.alice)
        protected.reauthenticate(r, 'pw-alice')
        protected.confirm(change, r)
        with self.assertRaises(protected.ProtectedChangeError):
            protected.approve(ProtectedChange.objects.get(pk=change.pk), r)
        self.assertTrue(AuditLog.objects.filter(pk=self.old[0].pk).exists())

    def test_one_administrator_cannot_request_it(self):
        self.bob.delete()
        r = self.request_cleanup()
        self.assertContains(r, 'no other eligible administrator exists')
        self.assertIsNone(services.pending_audit_prune())
        self.assertTrue(AuditLog.objects.filter(pk=self.old[0].pk).exists())

    def test_one_request_at_a_time(self):
        self.request_cleanup()
        r = self.request_cleanup(self.bob, days='30')
        self.assertContains(r, 'is already waiting for approval')
        self.assertEqual(ProtectedChange.objects.filter(kind='audit_prune').count(), 1)

    def test_a_broken_chain_refuses_at_approval_and_the_request_stays_pending(self):
        self.request_cleanup()
        chain.seal()
        AuditLog.objects.filter(pk=self.old[0].pk).update(description='edited')
        with self.assertRaises(protected.ProtectedChangeError):
            approve_change(services.pending_audit_prune(), self.alice, 'pw-alice', self.bob, 'pw-bob')
        self.assertEqual(AuditLog.objects.filter(pk__in=[r.pk for r in self.old]).count(), 3)
        self.assertEqual(ProtectedChange.objects.get(kind='audit_prune').status, ProtectedChange.PENDING)

    def test_the_host_command_still_works_and_is_recorded_and_announced(self):
        mail.outbox.clear()
        call_command('audit_chain', 'prune', '--days', '90', stdout=io.StringIO())
        self.assertFalse(AuditLog.objects.filter(pk=self.old[0].pk).exists())
        rec = AuditLog.objects.get(extra_data__event='audit_log_cleanup')
        self.assertEqual(rec.extra_data['source'], 'host command')
        to = {a for m in mail.outbox for a in m.to}
        self.assertTrue({'security@msp.test', 'alice@msp.test', 'bob@msp.test'} <= to)
