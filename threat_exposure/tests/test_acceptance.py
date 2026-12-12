"""118.22 risk acceptance and customer decisions: request rules (expiry
required), approval by someone other than the requester holding
threat_accept_risk, scenario 3 (a decision never changes the technical
score), expiry reopening the finding, reminders sent once, revoke and
re-review, the portal acknowledgement on and off with isolation, and the
register page."""
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import acceptance, recalc
from threat_exposure.models import Finding, RiskException, ThreatExposureSettings
from threat_exposure.tests.test_findings import PLAIN_CONTROL, answer
from threat_exposure.tests.test_foundation import make_tech, set_system


def switch(**values):
    st = ThreatExposureSettings.get()
    for k, v in values.items():
        setattr(st, k, v)
    st.save()


def days(n):
    return timezone.localdate() + timedelta(days=n)


def engine(org):
    row = recalc.recalculate(org, force=True)
    return row.engine_score, row.residual_estimate, row.final_score


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class AcceptanceBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='ACC-A', slug='acc-a')
        self.b = Organization.objects.create(name='ACC-B', slug='acc-b')
        self.su = User.objects.create_superuser('acc-su', 'su@example.invalid', 'pw')
        self.l1 = make_tech('acc-l1', 'tech_l1', [self.a])
        self.l1.email = 'l1@example.invalid'
        self.l1.save()
        self.l2 = make_tech('acc-l2', 'tech_l2', [self.a])
        self.mgr = make_tech('acc-mgr', 'service_manager', [self.a])
        self.mgr.email = 'mgr@example.invalid'
        self.mgr.save()
        self.mgr_b = make_tech('acc-mgr-b', 'service_manager', [self.b])

    def finding(self, org=None, **kw):
        values = dict(organization=org or self.a, dedup_key=f'manual:{Finding.objects.count() + 1}',
                      title='Legacy file server', category='endpoint', severity='high', status='confirmed')
        values.update(kw)
        return Finding.objects.create(**values)

    def data(self, **kw):
        d = {'requested_decision': 'accepted_risk', 'justification': 'Server retires next quarter',
             'expires_on': days(60), 'business_owner': 'Finance director'}
        d.update(kw)
        return d

    def approved(self, finding=None, **kw):
        f = finding or self.finding()
        exc = acceptance.request(self.l1, self.a, self.data(**kw), finding=f)
        return acceptance.approve(self.mgr, exc), f

    def go(self, user):
        c = Client()
        c.force_login(user)
        return c


class RequestTests(AcceptanceBase):
    def test_expiry_is_required_and_in_the_future(self):
        f = self.finding()
        with self.assertRaises(ValidationError):
            acceptance.request(self.l1, self.a, self.data(expires_on=None), finding=f)
        with self.assertRaises(ValidationError):
            acceptance.request(self.l1, self.a, self.data(expires_on=timezone.localdate()), finding=f)
        with self.assertRaises(ValidationError):
            acceptance.request(self.l1, self.a, self.data(justification=''), finding=f)
        with self.assertRaises(ValidationError):
            acceptance.request(self.l1, self.a, self.data(requested_decision='transferred'), finding=f)
        exc = acceptance.request(self.l1, self.a, self.data(requested_decision='transferred',
                                                            transferred_to='Cyber insurer'), finding=f)
        self.assertEqual((exc.decision, exc.requested_decision), ('pending_approval', 'transferred'))
        self.assertEqual(exc.created_by, self.l1)
        self.assertTrue(AuditLog.objects.filter(object_id=exc.pk, extra_data__event='threat_exception_requested')
                        .exists())

    def test_requesting_needs_a_working_permission_and_the_switch(self):
        f = self.finding()
        with self.assertRaises(PermissionDenied):
            acceptance.request(make_tech('acc-aud', 'auditor'), self.a, self.data(), finding=f)
        with self.assertRaises(PermissionDenied):  # scoped to another customer
            acceptance.request(self.mgr_b, self.a, self.data(), finding=f)
        switch(risk_acceptance_enabled=False)
        with self.assertRaises(acceptance.AcceptanceUnavailable):
            acceptance.request(self.l1, self.a, self.data(), finding=f)

    def test_request_form_page(self):
        f = self.finding()
        url = reverse('threat_exposure:acceptance_new', args=[self.a.pk])
        c = self.go(self.l1)
        self.assertEqual(c.get(url + f'?finding={f.pk}').status_code, 200)
        r = c.post(url, {'finding': f.pk, 'requested_decision': 'deferred', 'justification': 'Budget next year',
                         'expires_on': days(30).isoformat()})
        self.assertEqual(r.status_code, 302)
        exc = RiskException.objects.get(finding=f)
        self.assertEqual(exc.requested_decision, 'deferred')
        r = c.post(url, {'finding': f.pk, 'requested_decision': 'deferred', 'justification': 'x'})
        self.assertEqual(r.status_code, 200)  # no expiry: form error
        self.assertEqual(RiskException.objects.filter(finding=f).count(), 1)
        # a finding of another customer is 404 on this customer's page
        other = self.finding(self.b)
        self.assertEqual(c.get(url + f'?finding={other.pk}').status_code, 404)


class ApprovalTests(AcceptanceBase):
    def test_approver_differs_from_requester_and_holds_accept_risk(self):
        f = self.finding()
        exc = acceptance.request(self.mgr, self.a, self.data(), finding=f)
        with self.assertRaises(PermissionDenied):
            acceptance.approve(self.mgr, exc)            # own request
        with self.assertRaises(PermissionDenied):
            acceptance.approve(self.l2, exc)             # no threat_accept_risk
        with self.assertRaises(PermissionDenied):
            acceptance.approve(self.mgr_b, exc)          # another customer's manager
        own = acceptance.request(self.su, self.a, self.data(), finding=self.finding())
        with self.assertRaises(PermissionDenied):
            acceptance.approve(self.su, own)             # no exception for superusers
        exc = acceptance.approve(make_tech('acc-mgr2', 'service_manager', [self.a]), exc, note='OK until Q3')
        self.assertEqual(exc.decision, 'accepted_risk')
        self.assertIsNotNone(exc.approved_at)
        self.assertEqual(exc.accepted_on, timezone.localdate())
        f.refresh_from_db()
        self.assertEqual(f.status, 'accepted_risk')

    def test_approve_and_reject_through_the_page(self):
        f = self.finding()
        exc = acceptance.request(self.l1, self.a, self.data(), finding=f)
        page = reverse('threat_exposure:acceptance_detail', args=[self.a.pk, exc.pk])
        self.assertContains(self.go(self.l1).get(page), 'Pending approval')
        self.assertEqual(self.go(self.mgr_b).get(page).status_code, 404)  # scenario 12
        url = reverse('threat_exposure:acceptance_action', args=[self.a.pk, exc.pk, 'approve'])
        self.go(self.l2).post(url, {})
        exc.refresh_from_db()
        self.assertEqual(exc.decision, 'pending_approval')
        self.assertEqual(self.go(self.mgr).post(url, {'note': 'fine'}).status_code, 302)
        exc.refresh_from_db()
        self.assertEqual((exc.decision, exc.approved_by), ('accepted_risk', self.mgr))
        other = acceptance.request(self.l1, self.a, self.data(), finding=self.finding())
        with self.assertRaises(ValidationError):
            acceptance.reject(self.mgr, other, '')
        other = acceptance.reject(self.mgr, other, 'Remediate instead')
        self.assertEqual(other.decision, 'rejected')

    def test_deferred_keeps_the_finding_open(self):
        exc, f = self.approved(requested_decision='deferred', next_review_on=days(20))
        f.refresh_from_db()
        self.assertEqual(exc.decision, 'deferred')
        self.assertEqual(f.status, 'confirmed')
        self.assertEqual(f.review_on, days(20))


class ScoreTests(AcceptanceBase):
    def test_scenario_3_a_decision_never_changes_the_technical_score(self):
        row = answer(self.a, PLAIN_CONTROL, 'missing')
        before = engine(self.a)
        exc = acceptance.request(self.l2, self.a, self.data(), control_assessment=row)
        self.assertEqual(engine(self.a), before)
        exc = acceptance.approve(self.mgr, exc)
        row.refresh_from_db()
        self.assertTrue(row.accepted_risk)
        self.assertEqual(row.state, 'missing')
        self.assertEqual(engine(self.a), before)
        acceptance.revoke(self.mgr, exc, 'Customer changed their mind')
        row.refresh_from_db()
        self.assertFalse(row.accepted_risk)
        self.assertEqual(engine(self.a), before)


class ExpiryAndReminderTests(AcceptanceBase):
    def test_expired_is_shown_before_the_job_and_the_job_reopens(self):
        exc, f = self.approved()
        f2 = Finding.objects.get(pk=f.pk)
        self.assertEqual(f2.status, 'accepted_risk')
        RiskException.objects.filter(pk=exc.pk).update(expires_on=days(-1))
        exc.refresh_from_db()
        self.assertEqual(exc.effective_decision, 'expired')       # never silently kept
        self.assertFalse(exc.in_force)
        page = self.go(self.l1).get(reverse('threat_exposure:acceptance_register', args=[self.a.pk]) + '?group=expired')
        self.assertContains(page, 'Legacy file server')
        call_command('threat_exposure_maintenance', stdout=StringIO())
        exc.refresh_from_db()
        f.refresh_from_db()
        self.assertEqual(exc.decision, 'expired')
        self.assertIsNotNone(exc.expired_at)
        self.assertEqual((f.status, f.reopened_count), ('reopened', 1))
        self.assertTrue(AuditLog.objects.filter(object_id=exc.pk, extra_data__event='threat_exception_expired')
                        .exists())
        # renewal: a new pending request linked to the expired one
        new = acceptance.renew(self.l1, exc)
        self.assertEqual((new.decision, new.renewed_from_id, new.finding_id), ('pending_approval', exc.pk, f.pk))

    def test_reminders_are_sent_once_per_date(self):
        exc, _f = self.approved(next_review_on=days(-0) + timedelta(days=1))
        RiskException.objects.filter(pk=exc.pk).update(expires_on=days(5), next_review_on=days(0))
        mail.outbox = []
        call_command('threat_exposure_maintenance', stdout=StringIO())
        subjects = [m.subject for m in mail.outbox]
        self.assertEqual(sum('expires in 5 days' in s for s in subjects), 2)   # requester and approver
        self.assertEqual(sum('review due' in s for s in subjects), 2)
        call_command('threat_exposure_maintenance', stdout=StringIO())
        self.assertEqual(len(mail.outbox), len(subjects))                     # nothing again
        # a review sets new dates, so a new reminder may follow for them
        exc.refresh_from_db()
        acceptance.review(make_tech('acc-mgr3', 'service_manager', [self.a]), exc, expires_on=days(10),
                          next_review_on=days(8), note='Still valid')
        exc.refresh_from_db()
        self.assertIsNotNone(exc.last_reviewed_at)
        call_command('threat_exposure_maintenance', stdout=StringIO())
        self.assertEqual(sum('expires in 10 days' in m.subject for m in mail.outbox), 2)

    def test_reviewer_is_not_the_requester(self):
        exc, _f = self.approved()
        exc = RiskException.objects.get(pk=exc.pk)
        RiskException.objects.filter(pk=exc.pk).update(created_by=self.mgr)
        exc.refresh_from_db()
        with self.assertRaises(PermissionDenied):
            acceptance.review(self.mgr, exc, expires_on=days(90), note='extend')

    def test_module_off_expires_nothing(self):
        exc, _f = self.approved()
        RiskException.objects.filter(pk=exc.pk).update(expires_on=days(-1))
        set_system(threat_exposure_enabled=False)
        call_command('threat_exposure_maintenance', stdout=StringIO())
        exc.refresh_from_db()
        self.assertEqual(exc.decision, 'accepted_risk')
        self.assertEqual(exc.effective_decision, 'expired')


class RevokeTests(AcceptanceBase):
    def test_revoke_reopens_and_needs_accept_risk(self):
        exc, f = self.approved()
        with self.assertRaises(PermissionDenied):
            acceptance.revoke(self.l1, exc, 'no longer valid')
        with self.assertRaises(ValidationError):
            acceptance.revoke(self.mgr, exc, '')
        exc = acceptance.revoke(self.mgr, exc, 'Customer will remediate')
        f.refresh_from_db()
        self.assertEqual((exc.decision, f.status), ('revoked', 'reopened'))
        self.assertIsNotNone(exc.revoked_at)
        with self.assertRaises(ValidationError):
            acceptance.revoke(self.mgr, exc, 'again')

    def test_requester_withdraws_own_request(self):
        exc = acceptance.request(self.l1, self.a, self.data(), finding=self.finding())
        exc = acceptance.revoke(self.l1, exc, 'Raised by mistake')
        self.assertEqual(exc.decision, 'revoked')
        self.assertTrue(RiskException.objects.filter(pk=exc.pk).exists())  # kept as history


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalAcknowledgementTests(AcceptanceBase):
    def setUp(self):
        super().setUp()
        from psa.models import ClientPSASettings
        set_system(threat_exposure_enabled=True, psa_enabled=True)
        for o in (self.a, self.b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True)
        self.cust = User.objects.create_user('acc-cust', 'c@example.invalid', 'pw')
        Membership.objects.create(user=self.cust, organization=self.a, role=Role.READONLY, is_active=True)
        self.cust2 = User.objects.create_user('acc-cust2', 'c2@example.invalid', 'pw')
        Membership.objects.create(user=self.cust2, organization=self.a, role=Role.READONLY, is_active=True)
        self.outsider = User.objects.create_user('acc-out', 'o@example.invalid', 'pw')
        Membership.objects.create(user=self.outsider, organization=self.b, role=Role.READONLY, is_active=True)
        self.exc, _f = self.approved()

    def send(self, **kw):
        return acceptance.request_acknowledgement(self.mgr, self.exc, kw.get('recipient', self.cust),
                                                  kw.get('text', 'We accept the legacy server risk.'),
                                                  reviewed=kw.get('reviewed', True))

    def test_off_by_default(self):
        self.assertFalse(acceptance.ack_enabled())
        with self.assertRaises(acceptance.AcceptanceUnavailable):
            self.send()
        self.assertEqual(self.go(self.cust).get('/portal/risk-decisions/').status_code, 404)

    def test_staff_review_recipient_and_isolation(self):
        switch(electronic_ack_enabled=True)
        with self.assertRaises(ValidationError):
            self.send(reviewed=False)                      # staff must review the text
        with self.assertRaises(ValidationError):
            self.send(recipient=self.outsider)             # another customer's user
        with self.assertRaises(ValidationError):
            self.send(recipient=self.l1)                   # MSP staff are not portal users
        with self.assertRaises(PermissionDenied):
            acceptance.request_acknowledgement(self.l1, self.exc, self.cust, 'x', reviewed=True)
        self.assertNotContains(self.go(self.cust).get('/portal/'), '/portal/risk-decisions/')
        exc = self.send()
        self.assertEqual(exc.ack_status, 'requested')
        self.assertEqual(exc.ack_text_hash, acceptance.text_hash('We accept the legacy server risk.'))
        url = f'/portal/risk-decisions/{exc.pk}/'
        self.assertContains(self.go(self.cust).get('/portal/'), '/portal/risk-decisions/')
        r = self.go(self.cust).get(url)
        self.assertContains(r, 'We accept the legacy server risk.')
        self.assertContains(r, 'not legal protection')
        self.assertEqual(self.go(self.cust2).get(url).status_code, 404)      # not addressed to them
        self.assertEqual(self.go(self.outsider).get(url).status_code, 404)   # another customer
        self.assertNotContains(self.go(self.cust2).get('/portal/risk-decisions/'), 'Legacy file server')

    def test_customer_acknowledges_with_name_ip_and_text(self):
        switch(electronic_ack_enabled=True)
        exc = self.send()
        url = f'/portal/risk-decisions/{exc.pk}/'
        c = self.go(self.cust)
        c.post(url, {'answer': 'acknowledge', 'name': 'Pat Customer', 'text_hash': 'stale'})
        exc.refresh_from_db()
        self.assertEqual(exc.ack_status, 'requested')                       # text changed: refused
        c.post(url, {'answer': 'acknowledge', 'name': '', 'text_hash': exc.ack_text_hash})
        exc.refresh_from_db()
        self.assertEqual(exc.ack_status, 'requested')                       # name required
        r = c.post(url, {'answer': 'acknowledge', 'name': 'Pat Customer', 'text_hash': exc.ack_text_hash},
                   REMOTE_ADDR='203.0.113.9', HTTP_USER_AGENT='TestBrowser/1')
        self.assertEqual(r.status_code, 302)
        exc.refresh_from_db()
        self.assertEqual((exc.ack_status, exc.acknowledged_name, exc.acknowledged_by), ('acknowledged',
                                                                                        'Pat Customer', self.cust))
        self.assertIsNotNone(exc.acknowledged_at)
        self.assertIsNotNone(exc.acknowledged_ip)
        log = AuditLog.objects.get(object_id=exc.pk, extra_data__event='threat_exception_acknowledged')
        self.assertEqual(log.extra_data['text_sha256'], exc.ack_text_hash)
        self.assertEqual(log.extra_data['text'], 'We accept the legacy server risk.')
        self.assertEqual(log.user, self.cust)

    def test_revoked_decision_cannot_be_acknowledged(self):
        switch(electronic_ack_enabled=True)
        exc = self.send()
        acceptance.revoke(self.mgr, exc, 'Remediating now')
        exc.refresh_from_db()
        self.assertEqual(exc.ack_status, 'withdrawn')
        self.assertEqual(self.go(self.cust).get(f'/portal/risk-decisions/{exc.pk}/').status_code, 404)


class RegisterTests(AcceptanceBase):
    def test_register_filters_and_permissions(self):
        self.approved()
        self.approved(requested_decision='transferred', transferred_to='Cyber insurer', finding=self.finding(
            title='Ransomware exposure'))
        acceptance.request(self.l1, self.a, self.data(requested_decision='declined'),
                           finding=self.finding(title='No EDR on kiosks'))
        url = reverse('threat_exposure:acceptance_register', args=[self.a.pk])
        c = self.go(self.l1)
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['counts']['transferred'], 1)
        self.assertEqual(r.context['counts']['pending'], 1)
        r = c.get(url + '?group=transferred')
        self.assertContains(r, 'Ransomware exposure')
        self.assertNotContains(r, 'No EDR on kiosks')
        self.assertEqual(self.go(self.mgr_b).get(url).status_code, 404)
        self.assertEqual(self.go(make_tech('acc-none', 'customer_readonly')).get(url).status_code, 404)

    def test_customer360_section_links_the_register(self):
        from threat_exposure import overview
        nav = overview.section_nav(self.a)
        row = next(i for g in nav for i in g['items'] if i['key'] == 'acceptance')
        self.assertEqual(row['kind'], 'page')
        self.assertEqual(row['url'], reverse('threat_exposure:acceptance_register', args=[self.a.pk]))
        self.assertIsNone(overview.later_section('acceptance'))

    def test_summary_counts_accepted_and_expired(self):
        from threat_exposure import overview
        exc, _f = self.approved()
        s = overview.risk_summary(self.a, staff=True)
        self.assertEqual((s['accepted'], s['acceptance_expired']), (1, 0))
        RiskException.objects.filter(pk=exc.pk).update(expires_on=days(-1))
        s = overview.risk_summary(self.a, staff=True)
        self.assertEqual((s['accepted'], s['acceptance_expired']), (0, 1))
