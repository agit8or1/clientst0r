"""118.17 findings and remediation: generation (dedup, reopen, clearing,
switches), the actions (no duplicate tickets, verify permissions, accepted
risk), scenario 3 (accepting a risk keeps its score), scenario 7 (a closed
ticket is not a verified remediation) and scenario 12 (isolation)."""
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _setup_seed
from threat_exposure import findings_generate, recalc, remediation
from threat_exposure.models import ControlAssessment, ControlDefinition, Finding, RiskException, ThreatExposureSettings
from threat_exposure.tests.test_foundation import make_tech, set_system

OVERRIDE_CONTROL = 'remote-access-no-public-remote-desktop-without-mfa'
PLAIN_CONTROL = 'identity-mfa-enforcement'


def set_switch(**values):
    st = ThreatExposureSettings.get()
    for k, v in values.items():
        setattr(st, k, v)
    st.save()


def answer(org, key, state, **extra):
    ctl = ControlDefinition.objects.get(key=key)
    row, _ = ControlAssessment.objects.update_or_create(
        organization=org, control=ctl, scope_key='customer',
        defaults=dict(scope_kind='customer', state=state, provenance='manual', observed_at=timezone.now(),
                      **extra))
    return row


def score(org, category='endpoint'):
    """(residual estimate, engine score, the category's residual) from a fresh stored result."""
    row = recalc.recalculate(org, force=True)
    cat = next((c for c in row.breakdown.get('categories', []) if c['category'] == category), {})
    return row.residual_estimate, row.engine_score, cat.get('residual')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FindingsBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='FND-A', slug='fnd-a')
        self.b = Organization.objects.create(name='FND-B', slug='fnd-b')
        self.su = User.objects.create_superuser('fnd-su', 'su@example.invalid', 'pw')
        self.client = Client()
        self.client.force_login(self.su)

    def login(self, user):
        self.client = Client()
        self.client.force_login(user)

    def generate(self, org=None):
        org = org or self.a
        recalc.recalculate(org, force=True)
        return findings_generate.sync(org)

    def manual(self, org=None, **kw):
        values = dict(organization=org or self.a, dedup_key=f'manual:{Finding.objects.count() + 1}',
                      title='Unpatched server', category='endpoint', severity='high', status='confirmed')
        values.update(kw)
        return Finding.objects.create(**values)


class GenerationTests(FindingsBase):
    def test_control_gap_and_override_make_one_finding_each_and_dedup(self):
        answer(self.a, OVERRIDE_CONTROL, 'failed')
        answer(self.a, PLAIN_CONTROL, 'missing')
        summary = self.generate()
        self.assertEqual(summary['created'], 2)
        over = Finding.objects.get(organization=self.a, dedup_key=f'control:{OVERRIDE_CONTROL}@customer')
        self.assertEqual(over.severity, 'critical')  # the override merged into the control's finding
        self.assertIsNotNone(over.override_rule)
        self.assertEqual(over.origin, 'control_gap')
        plain = Finding.objects.get(organization=self.a, dedup_key=f'control:{PLAIN_CONTROL}@customer')
        self.assertEqual(plain.status, 'new')
        # Running again updates in place: no duplicates.
        summary = self.generate()
        self.assertEqual(summary['created'], 0)
        self.assertEqual(Finding.objects.filter(organization=self.a).count(), 2)

    def test_unknown_is_never_a_finding(self):
        answer(self.a, PLAIN_CONTROL, 'unknown')
        self.generate()
        self.assertFalse(Finding.objects.filter(organization=self.a).exists())

    def test_cleared_condition_awaits_verification_and_returning_condition_reopens(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        self.generate()
        f = Finding.objects.get(organization=self.a)
        answer(self.a, PLAIN_CONTROL, 'verified_effective')
        self.generate()
        f.refresh_from_db()
        self.assertEqual(f.status, 'pending_verification')  # never remediated by itself
        self.assertIsNotNone(f.condition_cleared_at)
        remediation.verify(f, self.su, 'MFA enforcement checked in the tenant')
        f.refresh_from_db()
        self.assertEqual(f.status, 'remediated')
        self.assertIsNotNone(f.verified_at)
        answer(self.a, PLAIN_CONTROL, 'failed')
        summary = self.generate()
        f.refresh_from_db()
        self.assertEqual(summary['reopened'], 1)
        self.assertEqual(f.status, 'reopened')
        self.assertEqual(f.reopened_count, 1)
        self.assertIsNone(f.verified_at)
        self.assertEqual(Finding.objects.filter(organization=self.a).count(), 1)

    def test_endpoint_candidate_becomes_a_finding(self):
        from threat_exposure.models import Observation
        Observation.objects.create(
            organization=self.a, source='integration', adapter_key='endpoint_candidates', normalized_status='failed',
            raw_payload={'finding_candidate': True, 'endpoint_key': 'srv1', 'endpoint_name': 'SRV1',
                         'is_server': True, 'reasons': ['av_stale'], 'reason_labels': ['Definitions out of date'],
                         'severity': 'high', 'dedup_key': 'endpoint-protection:srv1'})
        self.generate()
        f = Finding.objects.get(organization=self.a, dedup_key='endpoint-protection:srv1')
        self.assertEqual((f.origin, f.category, f.severity), ('candidate', 'endpoint', 'high'))
        self.assertFalse(f.is_mirror)  # an engine input

    def test_switch_off_generates_nothing(self):
        set_switch(automated_findings_enabled=False)
        answer(self.a, PLAIN_CONTROL, 'missing')
        recalc.recalculate(self.a, force=True)
        self.assertIsNone(findings_generate.sync(self.a))
        out = StringIO()
        call_command('threat_exposure_findings', stdout=out)
        self.assertIn('nothing to do', out.getvalue())
        self.assertFalse(Finding.objects.exists())

    def test_module_off_generates_nothing(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        recalc.recalculate(self.a, force=True)
        set_system(threat_exposure_enabled=False)
        self.assertIsNone(findings_generate.sync(self.a))
        self.assertFalse(Finding.objects.exists())

    def test_command_generates_for_assessed_customers(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        recalc.recalculate(self.a, force=True)
        call_command('threat_exposure_findings', stdout=StringIO())
        self.assertTrue(Finding.objects.filter(organization=self.a).exists())
        self.assertFalse(Finding.objects.filter(organization=self.b).exists())

    def test_mirror_findings_are_not_engine_inputs(self):
        from threat_exposure.inputs import build_inputs
        answer(self.a, PLAIN_CONTROL, 'missing')
        self.generate()
        self.manual()
        keys = {f.dedup_key for f in build_inputs(self.a).findings}
        self.assertEqual(len(keys), 1)
        self.assertTrue(next(iter(keys)).startswith('manual:'))


class TicketTests(FindingsBase):
    def setUp(self):
        super().setUp()
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)

    def test_ticket_is_created_once(self):
        from psa.models import Ticket
        f = self.manual()
        t1, created1 = remediation.create_ticket(f, self.su)
        t2, created2 = remediation.create_ticket(f, self.su)
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(t1.pk, t2.pk)
        self.assertEqual(Ticket.objects.filter(organization=self.a).count(), 1)
        f.refresh_from_db()
        self.assertEqual(f.ticket_id, t1.pk)

    def test_automated_tickets_need_their_switch_and_never_duplicate(self):
        from psa.models import Ticket
        answer(self.a, OVERRIDE_CONTROL, 'failed')
        self.generate()
        self.assertEqual(Ticket.objects.count(), 0)  # switch off by default
        Finding.objects.all().delete()
        set_switch(automated_tickets_enabled=True)
        self.generate()
        self.generate()
        self.assertEqual(Ticket.objects.filter(organization=self.a).count(), 1)
        f = Finding.objects.get(organization=self.a)
        self.assertIsNotNone(f.ticket_id)

    def test_no_ticket_without_psa_for_the_customer(self):
        from psa.models import ClientPSASettings
        ClientPSASettings.objects.update_or_create(organization=self.b, defaults={'enabled': False})
        f = self.manual(org=self.b)
        with self.assertRaises(remediation.ActionUnavailable):
            remediation.create_ticket(f, self.su)

    def test_scenario_7_closing_the_ticket_is_not_remediation(self):
        from psa.models import TicketStatus
        f = self.manual()
        before = score(self.a)
        ticket, _ = remediation.create_ticket(f, self.su)
        type(ticket).objects.filter(pk=ticket.pk).update(
            status=TicketStatus.objects.filter(is_terminal=True).first(), closed_at=timezone.now())
        findings_generate.sync(self.a)
        f.refresh_from_db()
        self.assertEqual(f.status, 'pending_verification')
        self.assertIsNone(f.verified_at)
        self.assertEqual(score(self.a), before)  # still counts
        remediation.verify(f, self.su, 'Patch level checked on the server')
        f.refresh_from_db()
        self.assertEqual(f.status, 'remediated')
        self.assertLess(score(self.a)[2], before[2])  # only verification lowers it

    def test_project_and_quote_are_linked_once(self):
        set_system(projects_enabled=True, crm_enabled=True)
        f = self.manual(estimated_one_time_cost=1200)
        p1, c1 = remediation.create_project(f, self.su)
        p2, c2 = remediation.create_project(f, self.su)
        self.assertEqual((p1.pk, c1, c2), (p2.pk, True, False))
        q1, c1 = remediation.create_quote(f, self.su)
        q2, c2 = remediation.create_quote(f, self.su)
        self.assertEqual((q1.pk, c1, c2), (q2.pk, True, False))
        self.assertEqual(q1.client_org_id, self.a.pk)


class ActionTests(FindingsBase):
    def test_scenario_3_accepting_a_risk_keeps_its_score(self):
        from threat_exposure import acceptance
        f = self.manual()
        before = score(self.a)
        exc = remediation.accept_risk(f, self.su, {'note': 'Server retires next quarter',
                                                    'expires_on': timezone.localdate() + timedelta(days=90)})
        self.assertEqual(exc.decision, 'pending_approval')  # 118.22: another approver decides
        acceptance.approve(make_tech('fnd-mgr', 'service_manager'), exc)
        f.refresh_from_db()
        self.assertEqual(f.status, 'accepted_risk')
        self.assertEqual(score(self.a), before)
        exc = RiskException.objects.get(finding=f)
        self.assertEqual(exc.decision, 'accepted_risk')

    def test_scenario_3_accepted_control_gap_keeps_its_score(self):
        from threat_exposure import acceptance
        answer(self.a, PLAIN_CONTROL, 'missing')
        self.generate()
        f = Finding.objects.get(organization=self.a)
        before = score(self.a)
        exc = remediation.accept_risk(f, self.su, {'note': 'Customer decision',
                                                    'expires_on': timezone.localdate() + timedelta(days=30)})
        acceptance.approve(make_tech('fnd-mgr', 'service_manager'), exc)
        row = ControlAssessment.objects.get(organization=self.a, control__key=PLAIN_CONTROL)
        self.assertTrue(row.accepted_risk)
        self.assertEqual(row.state, 'missing')  # technical state kept
        self.assertEqual(score(self.a), before)

    def test_accept_needs_expiry_and_permission(self):
        f = self.manual()
        with self.assertRaises(ValidationError):
            remediation.accept_risk(f, self.su, {'note': 'x'})
        auditor = make_tech('fnd-aud', 'auditor')
        with self.assertRaises(PermissionDenied):
            remediation.accept_risk(f, auditor, {'note': 'x', 'expires_on': timezone.localdate() + timedelta(days=5)})

    def test_verify_needs_resolve_permission(self):
        f = self.manual()
        l1 = make_tech('fnd-l1', 'tech_l1')
        self.login(l1)
        url = reverse('threat_exposure:finding_action', args=[self.a.pk, f.pk, 'verify'])
        resp = self.client.post(url, {'evidence': 'checked'})
        self.assertEqual(resp.status_code, 403)
        f.refresh_from_db()
        self.assertNotEqual(f.status, 'remediated')
        l2 = make_tech('fnd-l2', 'tech_l2')
        self.login(l2)
        resp = self.client.post(url, {'evidence': 'Checked the patch level'})
        self.assertEqual(resp.status_code, 302)
        f.refresh_from_db()
        self.assertEqual(f.status, 'remediated')
        self.assertEqual(f.verified_by, l2)

    def test_verify_needs_evidence_and_a_cleared_source(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        self.generate()
        f = Finding.objects.get(organization=self.a)
        with self.assertRaises(ValidationError):
            remediation.verify(f, self.su, '')
        with self.assertRaises(ValidationError):
            remediation.verify(f, self.su, 'I think it is fixed')  # the control still fails

    def test_status_cannot_jump_to_remediated(self):
        f = self.manual()
        with self.assertRaises(ValidationError):
            remediation.set_status(f, self.su, 'remediated')
        with self.assertRaises(ValidationError):
            remediation.set_status(f, self.su, 'false_positive')  # needs a reason

    def test_assign_review_approval_exception_and_evidence(self):
        f = self.manual()
        tech = make_tech('fnd-tech', 'tech_l2')
        remediation.assign(f, self.su, tech)
        f.refresh_from_db()
        self.assertEqual((f.responsible_technician, f.status), (tech, 'assigned'))
        remediation.schedule_review(f, self.su, timezone.localdate() + timedelta(days=7))
        remediation.request_customer_approval(f, self.su, 'Approve the firewall replacement')
        f.refresh_from_db()
        self.assertEqual(f.status, 'awaiting_customer')
        self.assertIsNotNone(f.review_on)
        exc = remediation.document_exception(f, self.su, {'note': 'Vendor patch pending',
                                                           'expires_on': timezone.localdate() + timedelta(days=30)})
        self.assertEqual(exc.decision, 'pending_approval')
        obs = remediation.attach_evidence(f, self.su, note='Screenshot of the patch report')
        self.assertIn(obs, f.observations.all())

    def test_cannot_assign_a_technician_of_another_customer(self):
        f = self.manual()
        stranger = make_tech('fnd-b-only', 'tech_l2', orgs=[self.b])
        with self.assertRaises(ValidationError):
            remediation.assign(f, self.su, stranger)


class PageTests(FindingsBase):
    def test_pages_render(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        self.generate()
        f = Finding.objects.get(organization=self.a)
        for url in (reverse('threat_exposure:findings_home', args=[self.a.pk]),
                    reverse('threat_exposure:findings_home', args=[self.a.pk]) + '?status=all&sort=risk&severity=low',
                    reverse('threat_exposure:finding_list_all'),
                    reverse('threat_exposure:finding_detail', args=[self.a.pk, f.pk]),
                    reverse('threat_exposure:finding_edit', args=[self.a.pk, f.pk]),
                    reverse('threat_exposure:finding_new', args=[self.a.pk])):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_record_a_finding_by_hand(self):
        resp = self.client.post(reverse('threat_exposure:finding_new', args=[self.a.pk]), {
            'title': 'Shared admin account', 'category': 'identity', 'severity': 'high',
            'responsible_party': 'msp'})
        self.assertEqual(resp.status_code, 302)
        f = Finding.objects.get(organization=self.a)
        self.assertEqual((f.origin, f.status), ('manual', 'new'))

    def test_generate_button(self):
        answer(self.a, PLAIN_CONTROL, 'missing')
        recalc.recalculate(self.a, force=True)
        resp = self.client.post(reverse('threat_exposure:findings_generate', args=[self.a.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Finding.objects.filter(organization=self.a).exists())

    def test_scenario_12_isolation(self):
        fa = self.manual(org=self.a, title='A finding')
        fb = self.manual(org=self.b, title='B finding')
        tech = make_tech('fnd-scoped', 'tech_l2', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:findings_home', args=[self.a.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('threat_exposure:findings_home', args=[self.b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:finding_detail',
                                                 args=[self.b.pk, fb.pk])).status_code, 404)
        # A finding of B under A's URL is a 404 too.
        self.assertEqual(self.client.get(reverse('threat_exposure:finding_detail',
                                                 args=[self.a.pk, fb.pk])).status_code, 404)
        resp = self.client.post(reverse('threat_exposure:finding_action', args=[self.b.pk, fb.pk, 'verify']),
                                {'evidence': 'x'})
        self.assertEqual(resp.status_code, 404)
        html = self.client.get(reverse('threat_exposure:finding_list_all')).content.decode()
        self.assertIn(fa.title, html)
        self.assertNotIn(fb.title, html)

    def test_module_off_is_404(self):
        f = self.manual()
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.client.get(reverse('threat_exposure:finding_detail',
                                                 args=[self.a.pk, f.pk])).status_code, 404)

    def test_evidence_file_is_served_only_with_finding_access(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from core.media_views import _files_attachment
        f = self.manual()
        obs = remediation.attach_evidence(f, self.su, note='report',
                                          upload=SimpleUploadedFile('report.txt', b'patch report', 'text/plain'))
        att = obs.attachment
        self.assertIsNotNone(att)
        self.assertTrue(_files_attachment(self.su, att))
        other = make_tech('fnd-other', 'tech_l2', orgs=[self.b])
        self.assertFalse(_files_attachment(other, att))
