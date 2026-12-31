from datetime import datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, RoleTemplate
from audit.models import AuditLog
from core import delivery_outbox
from core.models import DeliveryOutbox, SystemSetting
from crypto_security import alerts, exceptions, plans, portal, snapshots
from crypto_security.ingest import Fact, store
from crypto_security.models import (
    Alert,
    AlertSubscription,
    CryptoRecord,
    CryptoSecuritySettings,
    CustomerRequest,
    Estimate,
    Finding,
    ImportRun,
    MigrationPlan,
    ScopeSwitch,
    VendorProduct,
)
from psa.tests._base import TEST_MIDDLEWARE

from .test_authorization import turn_on
from .test_reports import ReportTests
from .test_views import PageTests

DAY = timedelta(days=1)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AlertTests(TestCase):
    draft, approved, url, technician = PageTests.draft, PageTests.approved, PageTests.url, ReportTests.technician

    @classmethod
    def setUpTestData(cls):
        PageTests.setUpTestData.__func__(cls)

    def setUp(self):
        turn_on(self.org)
        self.approved(all_assets=True)
        self.client.force_login(self.root)
        self.root.email = 'root@example.invalid'
        self.root.save()
        store(self.org, [Fact('vpn', 'RSA-1024', 'key_establishment', 'enabled', 'high', self.asset, 'Portal', vendor='Acme')],
              source='import')
        snapshots.assess(self.org)
        self.finding = Finding.objects.get()
        self.now = timezone.make_aware(datetime(2026, 12, 30, 12))   # a Wednesday

    def codes(self, **filters):
        return set(Alert.objects.filter(**filters).values_list('code', flat=True))

    def subscribe(self, user=None, **fields):
        return AlertSubscription.objects.create(user=user or self.root, sent_until=timezone.now() - 90 * DAY, **fields)

    def deliver(self):
        for row in DeliveryOutbox.objects.filter(kind=alerts.KIND, status=DeliveryOutbox.STATUS_PENDING):
            delivery_outbox.deliver_one(row.pk)

    def smtp(self):
        row = SystemSetting.get_settings()
        row.smtp_enabled, row.smtp_host = True, 'mail.example.invalid'
        row.save()
        patch = mock.patch('core.mailer.get_smtp_connection', return_value=mail.get_connection())
        patch.start()
        self.addCleanup(patch.stop)

    def test_each_condition_opens_and_ends(self):
        now, today = timezone.now(), timezone.localdate()
        VendorProduct.objects.create(vendor='Acme', product='Portal', status='upgrade', source='x', end_of_support=today)
        Finding.objects.filter(pk=self.finding.pk).update(level='critical', deadline=today + 10 * DAY)
        plan = MigrationPlan.objects.create(organization=self.org, name='Move', budget=Decimal(1))
        Estimate.objects.create(finding=self.finding, actual_cost=Decimal(5))
        plan = plans.approve(plan, self.root)
        ImportRun.objects.create(organization=self.org, source='import', filename='a.csv', sha256='x', status='failed')
        CustomerRequest.objects.create(organization=self.org, kind='question', title='Q', text='t', status='answered',
                                       answered_at=now)
        alerts.sync(self.org, now)
        self.assertEqual(self.codes(status='open'), {
            'finding_new', 'deadline', 'vendor_upgrade', 'vendor_ends', 'uncovered', 'plan_budget', 'import_failed',
            'customer_answer', 'scope_ends'})
        self.assertEqual(self.codes(severity='urgent'), {'finding_new'})
        later = now + 400 * DAY
        alerts.sync(self.org, later)
        self.assertLessEqual({'overdue', 'stale', 'plan_late'}, self.codes(status='open'))
        self.assertLessEqual({'deadline', 'import_failed', 'customer_answer'}, self.codes(status='ended'))
        self.assertNotIn('5', Alert.objects.get(code='plan_budget').text)

    def test_exception_and_authorization_endings(self):
        row = exceptions.ask(self.finding, self.asker, justification='x', risk_description='y', responsible_owner='z',
                             expires_on=timezone.localdate() + 40 * DAY)
        exceptions.decide(row, self.boss, True)
        alerts.sync(self.org)
        self.assertNotIn('exception_ends', self.codes())
        self.assertNotIn('finding_new', self.codes())
        alerts.sync(self.org, timezone.now() + 20 * DAY)
        self.assertIn('exception_ends', self.codes(status='open'))

    def test_the_same_condition_is_one_alert_and_comes_back_open(self):
        for _ in range(3):
            alerts.sync(self.org)
        row = Alert.objects.get(code='finding_new')
        Alert.objects.filter(pk=row.pk).update(status='acknowledged')
        alerts.sync(self.org)
        row.refresh_from_db()
        self.assertEqual(row.status, 'acknowledged')
        Finding.objects.update(status='confirmed')
        alerts.sync(self.org)
        Finding.objects.update(status='new')
        alerts.sync(self.org)
        row.refresh_from_db()
        self.assertEqual((row.status, row.acknowledged_by), ('open', None))

    def test_a_message_goes_out_once_and_only_with_something_new(self):
        self.smtp()
        self.subscribe(every='at_once')
        alerts.sync(self.org)
        self.assertEqual((alerts.send_due(), alerts.send_due()), (1, 0))
        self.deliver()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(str(self.finding), mail.outbox[0].body)
        self.assertIn('Alder', mail.outbox[0].body)
        self.assertEqual(alerts.send_due(timezone.now() + DAY), 0)

    def test_what_a_person_may_see_is_checked_when_it_is_sent(self):
        self.smtp()
        user = self.technician('crypto_view', 'crypto_view_findings')
        user.email = 'rita@example.invalid'
        user.save()
        self.subscribe(user, every='at_once')
        self.subscribe(self.plain, every='at_once')
        alerts.sync(self.org)
        self.assertEqual(alerts.send_due(), 1)
        RoleTemplate.objects.filter(memberships__user=user).update(crypto_view_findings=False)
        self.deliver()
        self.assertEqual(mail.outbox, [])
        self.assertEqual(DeliveryOutbox.objects.get(kind=alerts.KIND).status, 'cancelled')
        self.assertTrue(Membership.objects.filter(user=user).exists())

    def test_daily_weekly_quiet_hours_and_pause(self):
        conf, row = CryptoSecuritySettings.get(), self.subscribe(every='daily')
        at = lambda hour, day=30: timezone.make_aware(datetime(2026, 12, day, hour))
        self.assertFalse(alerts._due(row, conf, at(6)))
        self.assertTrue(alerts._due(row, conf, at(7)))
        row.last_sent_on = at(7).date()
        self.assertFalse(alerts._due(row, conf, at(9)))
        row.every = 'weekly'
        self.assertEqual([alerts._due(row, conf, at(9, day)) for day in (28, 29)], [True, False])
        conf.quiet_from, conf.quiet_until = 22, 6
        self.assertEqual([alerts.quiet(conf, hour) for hour in (21, 22, 3, 6)], [False, True, True, False])
        AlertSubscription.objects.update(every='at_once')
        alerts.sync(self.org)
        ScopeSwitch.objects.update(alerts_paused_until=timezone.now() + DAY)
        self.assertFalse(alerts.news(AlertSubscription.objects.get(), timezone.now()).exists())

    def test_urgent_alerts_nobody_saw_are_passed_on_once(self):
        CryptoSecuritySettings.objects.update(escalate_days=2, escalate_to=self.root)
        Finding.objects.update(level='critical')
        alerts.sync(self.org)
        self.assertEqual(alerts.send_due(), 0)
        later = timezone.now() + 3 * DAY
        self.assertEqual((alerts.send_due(later), alerts.send_due(later)), (1, 0))

    def test_many_downloads_are_reported_to_the_installation(self):
        for _ in range(26):
            AuditLog.log(user=self.plain, action='export', object_type='x', description='y',
                         extra_data={'event': 'crypto_report_downloaded'})
        alerts.sync(None)
        self.assertEqual(self.codes(organization=None), {'exports'})
        self.assertNotIn('exports', {row.code for row in alerts.visible(self.technician('crypto_view', 'crypto_view_findings'))})

    def test_check_due_runs_hourly_and_only_when_switched_on(self):
        self.assertEqual((alerts.check_due(), alerts.check_due()), (1, 0))
        self.assertEqual(alerts.check_due(timezone.now() + DAY), 1)
        CryptoSecuritySettings.objects.update(notifications_enabled=False)
        self.assertEqual((alerts.check_due(timezone.now() + 2 * DAY), alerts.send_due()), (0, 0))

    def test_pages(self):
        alerts.sync(self.org)
        row = Alert.objects.get(code='finding_new')
        self.assertContains(self.client.get(self.url('alert_list')), str(self.finding))
        self.client.post(self.url('alert_work'), {'alert': [row.pk, 'x'], 'action': 'take'})
        self.client.post(self.url('alert_work'), {'alert': [row.pk], 'action': 'seen'})
        row.refresh_from_db()
        self.assertEqual((row.status, row.assignee, row.acknowledged_by), ('acknowledged', self.root, self.root))
        new = self.url('subscription_new')
        self.client.post(new, {'every': 'daily'})
        self.assertContains(self.client.post(new, {'every': 'weekly'}), 'You already receive')
        mine = self.url('subscription_edit', AlertSubscription.objects.get().pk)
        self.assertEqual(self.client.get(mine).status_code, 200)
        pause = self.url('alert_pause', self.org.pk)
        self.client.post(pause, {'until': str(timezone.localdate() + 5 * DAY)})
        self.assertContains(self.client.get(self.url('customer', self.org.pk)), 'No alerts are sent until')
        self.client.post(pause, {})
        self.assertIsNone(ScopeSwitch.objects.get().alerts_paused_until)
        user = self.technician('crypto_view', 'crypto_view_findings')
        self.client.force_login(user)
        self.assertEqual(self.client.get(mine).status_code, 404)
        self.assertEqual(self.client.post(pause, {}).status_code, 403)
        Alert.objects.update(status='open')
        self.client.post(self.url('alert_work'), {'alert': [row.pk], 'action': 'seen'})
        self.assertFalse(Alert.objects.filter(status='acknowledged').exists())
        self.client.force_login(self.root)
        self.client.post(mine, {'action': 'delete'})
        self.assertFalse(AlertSubscription.objects.exists())
        CryptoSecuritySettings.objects.update(notifications_enabled=False)
        self.assertEqual(self.client.get(self.url('alert_list')).status_code, 404)

    def test_the_answer_of_a_customer_and_a_changed_record(self):
        row = portal.ask(self.root, self.org, 'question', 'Keys', 'Who?')
        portal.answer(self.plain, row, '', 'Ada', 'We', row.sha256)
        CryptoRecord.objects.first().current.__class__.objects.update(state='disabled')
        snapshots.assess(self.org, timezone.now() + timedelta(minutes=1))
        alerts.sync(self.org, timezone.now() + timedelta(minutes=2))
        self.assertLessEqual({'customer_answer', 'changed'}, self.codes(status='open'))
