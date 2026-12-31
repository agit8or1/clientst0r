from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from core import delivery_outbox
from core.models import DeliveryOutbox, SystemSetting
from crypto_security import distribution, reports
from crypto_security.models import (
    CryptoReport,
    CryptoSecuritySettings,
    ReportDelivery,
    ReportSchedule,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_reports import ReportTests


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, DELIVERY_OUTBOX_ASYNC=False)
class DistributionTests(TestCase):
    draft, approved, url, make = ReportTests.draft, ReportTests.approved, ReportTests.url, ReportTests.make
    technician = ReportTests.technician

    @classmethod
    def setUpTestData(cls):
        ReportTests.setUpTestData.__func__(cls)
        User.objects.filter(pk=cls.root.pk).update(email='root@example.invalid')
        cls.root.refresh_from_db()

    def setUp(self):
        ReportTests.setUp(self)
        row = SystemSetting.get_settings()
        row.smtp_enabled, row.smtp_host = True, 'mail.example.invalid'
        row.save()
        patch = mock.patch('core.mailer.get_smtp_connection', return_value=mail.get_connection())
        patch.start()
        self.addCleanup(patch.stop)

    def reader(self):
        user = self.technician('crypto_view', 'crypto_view_findings')
        User.objects.filter(pk=user.pk).update(email='rita@example.invalid')
        return User.objects.get(pk=user.pk)

    def deliver(self):
        delivery_outbox.deliver_ids(list(DeliveryOutbox.objects.filter(kind=distribution.KIND).values_list('pk', flat=True)))

    def test_the_message_has_a_link_and_nothing_from_the_report(self):
        report = self.make()
        with self.captureOnCommitCallbacks():
            self.client.post(self.url('report_tell', self.org.pk, report.pk), {'person': [self.root.pk]})
        self.deliver()
        self.deliver()
        self.assertEqual([m.to for m in mail.outbox], [['root@example.invalid']])
        self.assertIn(self.url('report_detail', self.org.pk, report.pk), mail.outbox[0].body)
        self.assertNotIn('RSA', mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].attachments, [])
        self.assertEqual(ReportDelivery.objects.get().status, 'sent')
        self.assertContains(self.client.get(self.url('report_detail', self.org.pk, report.pk)), 'Already told')

    def test_only_people_who_can_open_it_can_be_chosen(self):
        report = self.make()
        User.objects.filter(pk=self.plain.pk).update(email='plain@example.invalid')
        self.assertNotIn(self.plain, distribution.candidates(report))
        with self.assertRaises(ValidationError):
            distribution.send(report, [self.root, User.objects.get(pk=self.plain.pk)], self.root)
        self.assertFalse(ReportDelivery.objects.exists())

    def test_access_is_checked_again_when_it_goes_out(self):
        report, user = self.make(), self.reader()
        self.assertIn(user, distribution.candidates(report))
        distribution.send(report, [user], self.root)
        User.objects.filter(pk=user.pk).update(is_active=False)
        self.deliver()
        self.assertEqual((ReportDelivery.objects.get().status, mail.outbox), ('refused', []))

    def test_a_withdrawn_report_is_not_announced(self):
        report = self.make()
        distribution.send(report, [self.root], self.root)
        CryptoReport.objects.update(status='withdrawn')
        self.deliver()
        self.assertEqual(mail.outbox, [])

    def test_a_schedule_tells_its_people(self):
        row = ReportSchedule.objects.create(organization=self.org, source_key='r1', next_on=timezone.localdate(), owner=self.root)
        row.recipients.set([self.root, self.plain])
        self.assertEqual(reports.run_schedules(), 1)
        row.refresh_from_db()
        self.assertIn('told: 1, without access now: 1', row.last_result)
        self.assertGreater(row.next_on, timezone.localdate() + timedelta(days=20))

    def test_the_schedule_form_offers_only_readers(self):
        user = self.reader()
        User.objects.filter(pk=self.plain.pk).update(email='plain@example.invalid')
        page = self.client.get(self.url('schedule_list', self.org.pk))
        offered = set(page.context['form'].fields['recipients'].queryset)
        self.assertEqual(offered, {self.root, user})

    def test_switched_off_or_without_the_permission_nothing_is_sent(self):
        report, url = self.make(), None
        url = self.url('report_tell', self.org.pk, report.pk)
        self.client.force_login(self.reader())
        self.assertIn(self.client.post(url, {'person': [self.root.pk]}).status_code, (403, 404))
        CryptoSecuritySettings.objects.update(notifications_enabled=False)
        self.client.force_login(self.root)
        self.client.post(url, {'person': [self.root.pk]})
        self.assertFalse(ReportDelivery.objects.exists())
