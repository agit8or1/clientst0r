"""The emergency stop covers drafts with AI and messages, and the beta label (158.1)."""
import re
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core import mail
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import delivery_outbox
from core.models import DeliveryOutbox
from crypto_security import alerts, assist, distribution, jobs, switches
from crypto_security.models import (
    AIText,
    Alert,
    CryptoReport,
    CryptoSecuritySettings,
    ReportDelivery,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_alerts import AlertTests
from .test_assist import AssistTests
from .test_distribution import DistributionTests
from .test_portal import PortalTests
from .test_views import PageTests

TEMPLATES = Path(settings.BASE_DIR) / 'templates' / 'crypto_security'
BADGE = re.compile(r'<h1[^>]*>(?:(?!</h1>).)*<span class="ui-badge ui-badge--info">Beta</span>', re.DOTALL)


def stop(on=True):
    CryptoSecuritySettings.objects.update(suspended_at=timezone.now() if on else None)


def due(kind):
    """Every waiting message of this kind has its turn now."""
    rows = DeliveryOutbox.objects.filter(kind=kind, status=DeliveryOutbox.STATUS_PENDING)
    rows.update(next_attempt_at=timezone.now() - timedelta(seconds=1))
    delivery_outbox.deliver_ids(list(rows.values_list('pk', flat=True)))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StoppedAiTests(TestCase):
    for name in ('draft', 'approved', 'url', 'technician', 'setUp', 'master', 'complete', 'new'):
        locals()[name] = getattr(AssistTests, name)
    del name

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def test_nothing_is_written_and_what_was_written_stays_readable(self):
        row = assist.write(self.root, self.org, 'executive')
        finding = self.url('finding_detail', self.org.pk, self.finding.number)
        self.assertContains(self.client.get(finding), 'Write with AI')
        stop()
        with self.assertRaisesMessage(assist.Refused, 'emergency stop is on'):
            assist.write(self.root, self.org, 'executive')
        for send in (self.client.get, self.client.post):
            self.assertContains(send(self.new('executive'), follow=True), 'Nothing is written with AI until it is lifted')
        self.assertEqual((len(self.sent), AIText.objects.count()), (1, 1))
        self.assertNotContains(self.client.get(finding), 'Write with AI')
        self.assertContains(self.client.get(self.url('ai_list', self.org.pk)), 'Emergency stop is on')
        self.assertContains(self.client.get(self.url('ai_text', self.org.pk, row.pk)), row.text)
        stop(False)
        self.client.post(self.new('executive'))
        self.assertEqual(AIText.objects.count(), 2)

    def test_an_answer_that_arrives_after_the_stop_is_not_kept(self):
        def pressed(*args):
            stop()
            return 'Replace the old algorithm.', 1, 1
        with mock.patch('psa_ai.services.policy_call.complete_for_org', pressed), \
                self.assertRaisesMessage(assist.Refused, 'thrown away'):
            assist.write(self.root, self.org, 'executive')
        self.assertFalse(AIText.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, DELIVERY_OUTBOX_ASYNC=False)
class StoppedAlertTests(TestCase):
    for name in ('draft', 'approved', 'url', 'technician', 'setUp', 'subscribe', 'smtp'):
        locals()[name] = getattr(AlertTests, name)
    del name

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def queued(self):
        self.smtp()
        self.subscribe(every='at_once', push=True)
        alerts.sync(self.org)
        stop()
        self.assertEqual(alerts.send_due(), 1)
        return DeliveryOutbox.objects.get(kind=alerts.KIND)

    def test_e_mail_and_push_wait_however_long_it_takes_and_go_out_once(self):
        row = self.queued()
        with mock.patch('psa.webpush.notify_user') as push:
            for _ in range(delivery_outbox.MAX_ATTEMPTS + 2):
                due(alerts.KIND)
            row.refresh_from_db()
            self.assertEqual((row.status, row.attempts, len(mail.outbox)), ('pending', 0, 0))
            self.assertIn('emergency stop', row.last_error)
            self.assertGreater(row.next_attempt_at, timezone.now())
            push.assert_not_called()
            stop(False)
            due(alerts.KIND)
            due(alerts.KIND)
        row.refresh_from_db()
        self.assertEqual((row.status, len(mail.outbox), push.call_count), ('delivered', 1, 1))

    def test_what_is_no_longer_true_is_not_sent_after_the_stop(self):
        row = self.queued()
        due(alerts.KIND)
        Alert.objects.update(status=Alert.ENDED, ended_at=timezone.now())
        stop(False)
        due(alerts.KIND)
        row.refresh_from_db()
        self.assertEqual((row.status, mail.outbox), ('cancelled', []))

    def test_switching_messages_off_during_the_stop_drops_them(self):
        row = self.queued()
        CryptoSecuritySettings.objects.update(notifications_enabled=False)
        due(alerts.KIND)
        row.refresh_from_db()
        self.assertEqual(row.status, 'cancelled')

    def test_the_stop_ends_a_run_on_its_way(self):
        with mock.patch('crypto_security.jobs.importing.run_queue', side_effect=lambda: stop() or 0), \
                mock.patch('crypto_security.jobs.retention.run') as cleaned, \
                mock.patch('crypto_security.jobs.reports.run_schedules') as reported:
            said = jobs.run()
        self.assertTrue(said.startswith('stopped; exceptions ended: 0, imports: 0'), said)
        cleaned.assert_not_called()
        reported.assert_not_called()

    def test_a_run_without_a_stop_does_every_part(self):
        said = jobs.run()
        for label, _part in jobs.PARTS:
            self.assertIn(f'{label}: ', said)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, DELIVERY_OUTBOX_ASYNC=False)
class StoppedReportTests(TestCase):
    for name in ('draft', 'approved', 'url', 'make', 'technician', 'setUp'):
        locals()[name] = getattr(DistributionTests, name)
    del name

    @classmethod
    def setUpTestData(cls):
        DistributionTests.setUpTestData.__func__(cls)

    def test_reports_by_hand_go_on_and_their_messages_wait(self):
        stop()
        report = self.make()
        tell = self.url('report_tell', self.org.pk, report.pk)
        page = self.client.post(tell, {'person': [self.root.pk]}, follow=True)
        self.assertContains(page, 'Messages that wait until the emergency stop is lifted: 1.')
        due(distribution.KIND)
        self.assertEqual((ReportDelivery.objects.get().status, mail.outbox), ('waiting', []))
        stop(False)
        due(distribution.KIND)
        self.assertEqual((ReportDelivery.objects.get().status, len(mail.outbox)), ('sent', 1))

    def test_a_report_withdrawn_during_the_stop_is_not_announced(self):
        distribution.send(self.make(), [self.root], self.root)
        stop()
        due(distribution.KIND)
        CryptoReport.objects.update(status='withdrawn')
        stop(False)
        due(distribution.KIND)
        self.assertEqual((ReportDelivery.objects.get().status, mail.outbox), ('refused', []))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WordsTests(TestCase):
    draft, approved, url, setUp, every_page = (PageTests.draft, PageTests.approved, PageTests.url, PageTests.setUp,
                                               PageTests.every_page)

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def test_settings_and_banner_say_what_stops_and_what_does_not(self):
        for page in ('settings', 'overview'):
            if page == 'overview':
                stop()
            got = self.client.get(self.url(page))
            for words in ('drafts written with AI', 'e-mails and push messages of this module', 'Not stopped:',
                          'that someone makes by hand'):
                self.assertContains(got, words)
        self.assertNotContains(got, 'Stop everything')
        self.assertTrue(switches.suspended())

    def test_every_page_says_beta_in_its_title(self):
        for page in self.every_page():
            self.assertRegex(self.client.get(page).content.decode(), BADGE, page)
        for page in ('overview', 'settings'):
            self.assertContains(self.client.get(self.url(page)), 'This module is a beta.')

    def test_other_modules_have_no_badge(self):
        self.assertNotRegex(self.client.get(reverse('locations:location_list')).content.decode(), BADGE)


class TemplateTests(SimpleTestCase):
    def test_every_page_uses_the_shared_header_that_carries_the_badge(self):
        pages = [path for path in TEMPLATES.glob('*.html') if not path.name.startswith('_')]
        self.assertGreater(len(pages), 30)
        for path in pages:
            self.assertIn('{% page_header ', path.read_text(), path.name)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalLabelTests(TestCase):
    draft, approved, url, setUp, person, page = (PortalTests.draft, PortalTests.approved, PortalTests.url,
                                                 PortalTests.setUp, PortalTests.person, PortalTests.page)

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def test_customers_see_no_beta_label(self):
        got = self.page('crypto_home')
        self.assertEqual(got.status_code, 200)
        self.assertNotRegex(got.content.decode(), BADGE)
