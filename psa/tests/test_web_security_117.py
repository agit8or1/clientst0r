"""117.24: approval decisions are recorded once; e-mail ingestion connects only to allowed addresses."""
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings

from core.models import Organization
from psa import imap_guard
from psa.models import ApprovalAlreadyDecided, PSAApproval


class ApprovalDecisionRaceTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='RaceCo', slug='race-co')
        self.a = User.objects.create_user('approver_a', password='x-Password-117')
        self.b = User.objects.create_user('approver_b', password='x-Password-117')
        self.approval = PSAApproval.objects.create(organization=self.org, kind='expense',
                                                   object_type='psa.Expense', object_id=1, object_repr='Hotel')

    def test_concurrent_approve_and_deny_record_only_the_first(self):
        first = PSAApproval.objects.get(pk=self.approval.pk)
        second = PSAApproval.objects.get(pk=self.approval.pk)  # loaded while still pending
        first.decide(user=self.a, approved=True)
        with self.assertRaises(ApprovalAlreadyDecided):
            second.decide(user=self.b, approved=False)
        self.approval.refresh_from_db()
        self.assertEqual(self.approval.status, 'approved')
        self.assertEqual(self.approval.decided_by, self.a)

    def test_already_decided_is_a_value_error_for_existing_callers(self):
        self.assertTrue(issubclass(ApprovalAlreadyDecided, ValueError))


class ImapDestinationTests(SimpleTestCase):
    @override_settings(ALLOW_PRIVATE_IP_INTEGRATIONS=False)
    def test_loopback_and_metadata_are_refused_before_connecting(self):
        with mock.patch('psa.imap_guard.socket.create_connection') as connect:
            for host in ('127.0.0.1', 'localhost', '169.254.169.254'):
                with self.assertRaises(imap_guard.ImapDestinationError):
                    imap_guard.open_mailbox(host, 993, True)
        connect.assert_not_called()

    @override_settings(ALLOW_PRIVATE_IP_INTEGRATIONS=False)
    def test_lan_mail_server_connects_to_the_checked_address_with_a_timeout(self):
        with mock.patch('psa.imap_guard.socket.create_connection', side_effect=OSError('refused')) as connect:
            with self.assertRaises(imap_guard.ImapDestinationError):
                imap_guard.open_mailbox('192.168.10.5', 143, False)
        connect.assert_called_once_with(('192.168.10.5', 143), imap_guard.CONNECT_TIMEOUT)
