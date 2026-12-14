"""118.23 customer-facing and technical reports: every report type from
synthetic stored rows (including empty and insufficient data), the customer
report hiding the engine score, the AI adjustment and sensitive detail,
switches and permissions, review before release, audited exports, the PDF,
portal visibility, isolation (scenario 12), the optional section hooks, the
OPTIONAL AI narrative and scheduled delivery through the reports app."""
import json

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import report_builder as rb
from threat_exposure.models import (
    AIDraft, ExternalService, Finding, RiskException, ScoreAdjustment, ScoreResult, ThreatExposureSettings,
    ThreatReport,
)
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import make_tech, set_system
from threat_exposure.tests.test_overview import make_result


def switches(**values):
    st = ThreatExposureSettings.get()
    for k, v in values.items():
        setattr(st, k, v)
    st.save()


def dumps(content):
    return json.dumps(content)


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True, psa_enabled=True)
        self.a = Organization.objects.create(name='Report A', slug='rep-a')
        self.b = Organization.objects.create(name='Report B', slug='rep-b')
        self.su = User.objects.create_user('rep-su', password='pw', is_superuser=True, is_staff=True)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def scored(self, org=None, score=64, engine=60):
        org = org or self.a
        make_result(org, 75, days_ago=120)
        res = make_result(org, score)
        adj = ScoreAdjustment.objects.create(organization=org, result=res, points=score - engine,
                                             reason='AI-REASON-TEXT rubric missed a factor', source='ai',
                                             status='auto_applied', engine_score=engine, max_points=10,
                                             final_score=score)
        ScoreResult.objects.filter(pk=res.pk).update(engine_score=engine, adjustment=adj,
                                                     adjustment_status=C.ADJ_STATUS_APPLIED,
                                                     applied_adjustment=score - engine)
        Finding.objects.create(organization=org, dedup_key='f1', title='Admin accounts without MFA',
                               category='identity', severity='critical', status='confirmed',
                               business_impact='An attacker could take over email.',
                               evidence='EVIDENCE-SECRET from 10.0.0.5', recommended_remediation='Enforce MFA',
                               risk_contribution=6.5, estimated_one_time_cost=500)
        done = Finding.objects.create(organization=org, dedup_key='f2', title='Old backups fixed', category='backup',
                                      severity='high', status='remediated', verified_at=timezone.now(),
                                      resolution_evidence='checked')
        RiskException.objects.create(organization=org, identified_risk='Legacy app without MFA',
                                     decision='accepted_risk', expires_on=timezone.localdate(),
                                     correspondence='CORRESPONDENCE-SECRET', customer_representative_name='Pat')
        ExternalService.objects.create(organization=org, name='Staff portal', public_access_purpose='employee_only',
                                       public_ips=['203.0.113.77'], ports=[{'protocol': 'tcp', 'port': 8443}],
                                       firewall_rules='RULE-SECRET', risk_score=55)
        return res, done


class BuilderTests(_Base):
    def test_every_type_renders_from_synthetic_data(self):
        self.scored()
        for key, (_label, audiences, *_rest) in rb.REPORT_TYPES.items():
            for audience in audiences:
                with self.subTest(report=key, audience=audience):
                    content = rb.build(self.a, report_type=key, audience=audience, user=self.su,
                                       category='identity' if key == 'category' else '')
                    dumps(content)  # JSON-serialisable (frozen in a JSONField)
                    self.assertEqual(content['meta']['score'], 64)
                    self.assertEqual(content['sections'][0]['key'], 'cover')
                    keys = {s['key'] for s in content['sections']}
                    if audience == rb.CUSTOMER:
                        self.assertFalse(keys & rb.INTERNAL_ONLY_SECTIONS)

    def test_executive_has_every_spec_section(self):
        self.scored()
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, user=self.su)
        titles = [s['title'] for s in content['sections']]
        for t in ('Business and technology exposure summary', 'External application exposure',
                  'Internal protection coverage', 'Identity and MFA coverage', 'Endpoint and server protection',
                  'Email and cloud protection', 'Data protection and backup readiness',
                  'Threat likelihood and impact matrix', 'Improvements completed during the reporting period',
                  'Outstanding recommendations', 'Proposed remediation roadmap', 'Estimated implementation costs',
                  'Projected risk reduction', 'Customer decisions and accepted risks',
                  'Next assessment and review date'):
            self.assertIn(t, titles)
        cover = dumps(content['sections'][0])
        for t in ('Overall risk score', 'Risk classification', 'Previous risk score', 'Assessment completeness',
                  'Evidence confidence', 'Last verification', 'Critical findings', 'Top five business risks',
                  'Top five recommended improvements', 'Historical risk trend'):
            self.assertIn(t, cover)
        # 75 -> 64 over the period is shown as an improvement.
        self.assertIn('Improved 11 points', cover)
        self.assertIn('"dir": "improved"', cover)

    def test_empty_and_insufficient_never_zero(self):
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER)
        self.assertIsNone(content['meta']['score'])
        self.assertIn('Not assessed yet', dumps(content))
        self.assertNotIn('"0/100"', dumps(content))
        make_result(self.a, 40, insufficient=True)
        content = rb.build(self.a, report_type='qbr', audience=rb.CUSTOMER)
        self.assertIsNone(content['meta']['score'])
        self.assertIn('Insufficient data', dumps(content))

    def test_customer_report_hides_engine_score_adjustment_and_sensitive_detail(self):
        self.scored()
        all_sections = list(rb.SECTIONS)
        customer = dumps(rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, user=self.su,
                                  sections=all_sections))
        for secret in ('Engine score', 'AI score adjustment', 'AI-REASON-TEXT', '203.0.113.77', '8443',
                       'RULE-SECRET', 'EVIDENCE-SECRET', 'CORRESPONDENCE-SECRET', '10.0.0.5', 'identity-mfa-admins'):
            self.assertNotIn(secret, customer)
        self.assertIn('Admin accounts without MFA', customer)
        self.assertIn('An attacker could take over email.', customer)
        internal = dumps(rb.build(self.a, report_type='technical', audience=rb.INTERNAL, user=self.su))
        for shown in ('Engine score', 'AI-REASON-TEXT', '203.0.113.77', 'EVIDENCE-SECRET'):
            self.assertIn(shown, internal)
        self.assertNotIn('CORRESPONDENCE-SECRET', internal)

    def test_sensitive_detail_needs_the_permission(self):
        self.scored()
        tech = make_tech('rep-l1', role_key='tech_l1', orgs=[self.a])
        content = rb.build(self.a, report_type='technical', audience=rb.INTERNAL, user=tech)
        self.assertNotIn('203.0.113.77', dumps(content))
        self.assertFalse(content['meta']['includes_sensitive'])
        full = rb.build(self.a, report_type='technical', audience=rb.INTERNAL, user=self.su)
        self.assertTrue(full['meta']['includes_sensitive'])
        stripped = rb.strip_for_viewer(full, can_sensitive=False, ai_on=False)
        self.assertNotIn('203.0.113.77', dumps(stripped))

    def test_costs_only_with_switch_and_permission(self):
        self.scored()
        content = dumps(rb.build(self.a, report_type='findings', audience=rb.CUSTOMER, user=self.su))
        self.assertNotIn('500.00', content)
        switches(cost_recommendations_enabled=True)
        content = dumps(rb.build(self.a, report_type='findings', audience=rb.CUSTOMER, user=self.su))
        self.assertIn('500.00 one-time', content)

    def test_optional_sections_not_available_until_a_provider_registers(self):
        self.scored()
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER)
        by_key = {s['key']: s for s in content['sections']}
        for key in ('scenarios', 'roadmap', 'projected'):
            self.assertTrue(by_key[key]['not_available'])
            self.assertIn('Not available', by_key[key]['empty'])
        previous = rb.PROVIDERS.get('scenarios')
        rb.register_provider('scenarios', lambda org, audience: {'intro': 'Ransomware likely',
                                                                 'header': ['Scenario', 'Risk'],
                                                                 'rows': [['Ransomware', 'High']]})
        try:
            content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER)
            s = next(x for x in content['sections'] if x['key'] == 'scenarios')
            self.assertFalse(s['not_available'])
            self.assertEqual(s['tables'][0]['rows'], [['Ransomware', 'High']])
        finally:
            if previous is None:
                rb.PROVIDERS.pop('scenarios', None)
            else:
                rb.PROVIDERS['scenarios'] = previous

    def test_scenario_roadmap_and_projected_sections_read_stored_data(self):
        """118.20 / 118.21 register their providers: the sections fill from the
        scenarios stored with the latest result and the latest active plan."""
        from threat_exposure.models import RemediationPlan
        self.scored()
        res = ScoreResult.objects.filter(organization=self.a).order_by('-computed_at', '-pk').first()
        ScoreResult.objects.filter(pk=res.pk).update(breakdown={'scenarios': {'items': [
            {'key': 'ransomware', 'title': 'Ransomware', 'applicable': True, 'insufficient': False,
             'likelihood_level': 4, 'impact_level': 5, 'residual': 71.4, 'scopes': {'s1': 'HOST-SECRET'}},
            {'key': 'bec', 'title': 'Business email compromise', 'applicable': True, 'insufficient': True},
            {'key': 'ot', 'title': 'OT attack', 'applicable': False}]}})
        switches(remediation_planning_enabled=True)
        RemediationPlan.objects.create(organization=self.a, name='Q1 plan', items=[{'label': 'Enforce MFA'}],
                                       current_score=64, projected_score=41, current_band='elevated',
                                       projected_band='moderate', reduction=23.0)
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER)
        by_key = {s['key']: s for s in content['sections']}
        for key in ('scenarios', 'roadmap', 'projected'):
            self.assertFalse(by_key[key]['not_available'], key)
        self.assertEqual(by_key['scenarios']['tables'][0]['rows'], [['Ransomware', 'High', 'Very high', '71']])
        text = dumps(content)
        self.assertIn('Business email compromise', text)  # listed as not yet rated
        self.assertNotIn('OT attack', text)
        self.assertNotIn('HOST-SECRET', text)
        self.assertIn('Enforce MFA', text)
        self.assertIn('41', dumps(by_key['projected']))
        switches(remediation_planning_enabled=False)
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER)
        by_key = {s['key']: s for s in content['sections']}
        self.assertTrue(by_key['roadmap']['not_available'])
        self.assertTrue(by_key['projected']['not_available'])

    def test_ai_narrative_is_a_chosen_draft_labelled_and_dropped_while_ai_is_off(self):
        self.scored()
        draft = AIDraft.objects.create(organization=self.a, kind='executive_summary', status='ok',
                                       text='Posture improved.', model_label='m')
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, ai_draft=draft)
        self.assertEqual(content['ai']['label'], 'AI-drafted')
        self.assertIsNone(rb.strip_for_viewer(content, can_sensitive=False, ai_on=False)['ai'])
        other = AIDraft.objects.create(organization=self.b, kind='executive_summary', status='ok', text='x')
        with self.assertRaises(ValueError):
            rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, ai_draft=other)
        wrong_kind = AIDraft.objects.create(organization=self.a, kind='qbr_narrative', status='ok', text='x')
        with self.assertRaises(ValueError):
            rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, ai_draft=wrong_kind)

    def test_technical_type_is_internal_only(self):
        with self.assertRaises(ValueError):
            rb.build(self.a, report_type='technical', audience=rb.CUSTOMER)

    def test_print_colours_match_the_design_tokens(self):
        from pathlib import Path

        from django.conf import settings
        tokens = json.loads((Path(settings.BASE_DIR) / 'docs/ux/design-tokens.json').read_text())
        risk = tokens['theme']['light']['color']['risk']
        for band, (fill, on) in rb.BAND_PRINT_COLORS.items():
            self.assertEqual(risk[band]['fill']['$value'].upper(), fill.upper())
            self.assertEqual(risk[band]['on-fill']['$value'].upper(), on.upper())

    def test_pdf_renders(self):
        from threat_exposure import report_pdf
        self.scored()
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, sections=list(rb.SECTIONS))
        pdf = report_pdf.render(content, msp_name='Example MSP & Co')
        self.assertTrue(pdf.startswith(b'%PDF'))
        empty = report_pdf.render(rb.build(self.b, report_type='technical', audience=rb.INTERNAL))
        self.assertTrue(empty.startswith(b'%PDF'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StaffViewTests(_Base):
    def generate(self, user=None, **data):
        self.login(user or self.su)
        payload = {'report_type': 'executive', 'audience': 'customer', 'period_start': '', 'period_end': ''}
        payload.update(data)
        return self.client.post(reverse('threat_exposure:report_generate', args=[self.a.pk]), payload)

    def test_customer_reports_off_by_default(self):
        self.scored()
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:reports', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '<option value="internal">Internal technical</option>')
        self.assertNotContains(r, '<option value="customer">Customer-facing</option>')
        self.assertEqual(self.generate().status_code, 403)
        self.assertFalse(ThreatReport.objects.exists())

    def test_generate_review_release_and_withdraw(self):
        self.scored()
        switches(customer_reports_enabled=True)
        r = self.generate(internal_note='NOTE-STAFF-ONLY')
        report = ThreatReport.objects.get()
        self.assertRedirects(r, reverse('threat_exposure:report_detail', args=[self.a.pk, report.pk]))
        self.assertEqual(report.status, 'draft')
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_report_generated').exists())
        page = self.client.get(reverse('threat_exposure:report_detail', args=[self.a.pk, report.pk]))
        self.assertContains(page, 'Overall risk score')
        self.assertContains(page, 'te-badge te-b--')
        self.assertNotContains(page, 'Engine score')
        release = reverse('threat_exposure:report_release', args=[self.a.pk, report.pk])
        self.client.post(release, {})
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')  # the reviewer must confirm the review
        self.client.post(release, {'reviewed': '1'})
        report.refresh_from_db()
        self.assertEqual(report.status, 'released')
        self.assertEqual(report.released_by, self.su)
        self.client.post(reverse('threat_exposure:report_withdraw', args=[self.a.pk, report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.status, 'withdrawn')
        events = set(AuditLog.objects.values_list('extra_data__event', flat=True))
        self.assertTrue({'threat_report_released', 'threat_report_withdrawn'} <= events)

    def test_permissions(self):
        self.scored()
        switches(customer_reports_enabled=True)
        l1 = make_tech('rep-l1v', role_key='tech_l1', orgs=[self.a])
        self.assertEqual(self.generate(l1).status_code, 404)  # no threat_generate_reports
        l2 = make_tech('rep-l2', role_key='tech_l2', orgs=[self.a])
        self.generate(l2)
        report = ThreatReport.objects.get()
        # tech_l2 cannot release or export
        self.assertEqual(self.client.post(reverse('threat_exposure:report_release', args=[self.a.pk, report.pk]),
                                          {'reviewed': '1'}).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:report_pdf', args=[self.a.pk, report.pk]))
                         .status_code, 404)
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')

    def test_technical_reports_switch_and_details_permission(self):
        self.scored()
        self.generate(audience='internal', report_type='technical')
        report = ThreatReport.objects.get()
        self.assertEqual(report.audience, 'internal')
        url = reverse('threat_exposure:report_detail', args=[self.a.pk, report.pk])
        self.assertContains(self.client.get(url), 'Engine score')
        switches(technical_reports_enabled=False)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.generate(audience='internal', report_type='technical').status_code, 403)

    def test_customer_user_never_reaches_staff_pages(self):
        switches(customer_reports_enabled=True, customer_visibility_enabled=True)
        cust = User.objects.create_user('rep-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.a, role=Role.READONLY, is_active=True)
        self.login(cust)
        # Refused by the MSP-staff section middleware (403) or the view (404).
        self.assertIn(self.client.get(reverse('threat_exposure:reports', args=[self.a.pk])).status_code, (403, 404))

    def test_pdf_export_needs_threat_export_and_is_audited(self):
        self.scored()
        switches(customer_reports_enabled=True)
        self.generate()
        report = ThreatReport.objects.get()
        r = self.client.get(reverse('threat_exposure:report_pdf', args=[self.a.pk, report.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_report_exported').exists())
        self.assertTrue(AuditLog.objects.filter(action='export', extra_data__event='export').exists())

    def test_scenario_12_isolation(self):
        self.scored(self.b)
        switches(customer_reports_enabled=True)
        self.generate()
        self.login(self.su)
        self.client.post(reverse('threat_exposure:report_generate', args=[self.b.pk]),
                         {'report_type': 'executive', 'audience': 'customer'})
        rep_b = ThreatReport.objects.get(organization=self.b)
        tech = make_tech('rep-iso', role_key='service_manager', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:reports', args=[self.b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:report_detail', args=[self.b.pk, rep_b.pk]))
                         .status_code, 404)
        # Another customer's report through this customer's URL is a 404 too.
        self.assertEqual(self.client.get(reverse('threat_exposure:report_detail', args=[self.a.pk, rep_b.pk]))
                         .status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:report_pdf', args=[self.a.pk, rep_b.pk]))
                         .status_code, 404)

    def test_module_off_hides_everything_and_keeps_data(self):
        switches(customer_reports_enabled=True)
        self.generate()
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.client.get(reverse('threat_exposure:reports', args=[self.a.pk])).status_code, 404)
        self.assertTrue(ThreatReport.objects.exists())

    def test_customer360_nav_links_the_reports_page(self):
        from threat_exposure import overview
        nav = overview.section_nav(self.a)
        item = next(i for g in nav for i in g['items'] if i['key'] == 'reports')
        self.assertEqual(item['kind'], 'page')
        self.assertEqual(item['url'], reverse('threat_exposure:reports', args=[self.a.pk]))
        self.assertIsNone(overview.later_section('reports'))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalTests(_Base):
    def setUp(self):
        super().setUp()
        from psa.models import ClientPSASettings
        ClientPSASettings.objects.create(organization=self.a, portal_enabled=True)
        self.cust = User.objects.create_user('rep-portal', password='pw')
        Membership.objects.create(user=self.cust, organization=self.a, role=Role.READONLY, is_active=True)
        self.scored()
        switches(customer_reports_enabled=True)
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER, user=self.su)
        self.released = ThreatReport.objects.create(organization=self.a, report_type='executive', audience='customer',
                                                    title='Released one', period_start=timezone.localdate(),
                                                    period_end=timezone.localdate(), content=content,
                                                    status='released', internal_note='NOTE-STAFF-ONLY',
                                                    released_at=timezone.now())
        self.draft = ThreatReport.objects.create(organization=self.a, report_type='executive', audience='customer',
                                                 title='Draft one', period_start=timezone.localdate(),
                                                 period_end=timezone.localdate(), content=content)
        internal = rb.build(self.a, report_type='technical', audience=rb.INTERNAL, user=self.su)
        self.internal = ThreatReport.objects.create(organization=self.a, report_type='technical', audience='internal',
                                                    title='Internal one', period_start=timezone.localdate(),
                                                    period_end=timezone.localdate(), content=internal,
                                                    status='released')

    def test_off_until_customer_visibility_is_on(self):
        self.login(self.cust)
        self.assertEqual(self.client.get(reverse('portal:te_reports')).status_code, 404)
        self.assertEqual(self.client.get(reverse('portal:te_report', args=[self.released.pk])).status_code, 404)

    def test_released_customer_reports_only(self):
        switches(customer_visibility_enabled=True)
        self.login(self.cust)
        r = self.client.get(reverse('portal:te_reports'))
        self.assertContains(r, 'Released one')
        self.assertNotContains(r, 'Draft one')
        self.assertNotContains(r, 'Internal one')
        page = self.client.get(reverse('portal:te_report', args=[self.released.pk]))
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        for secret in ('NOTE-STAFF-ONLY', 'Engine score', 'AI-REASON-TEXT', '203.0.113.77', '/threat-exposure/'):
            self.assertNotIn(secret, html)
        for pk in (self.draft.pk, self.internal.pk):
            self.assertEqual(self.client.get(reverse('portal:te_report', args=[pk])).status_code, 404)
            self.assertEqual(self.client.get(reverse('portal:te_report_pdf', args=[pk])).status_code, 404)

    def test_portal_pdf_is_audited(self):
        switches(customer_visibility_enabled=True)
        self.login(self.cust)
        r = self.client.get(reverse('portal:te_report_pdf', args=[self.released.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_report_exported',
                                                extra_data__portal=True).exists())

    def test_customer_reports_switch_off_hides_released_reports(self):
        switches(customer_visibility_enabled=True, customer_reports_enabled=False)
        self.login(self.cust)
        self.assertEqual(self.client.get(reverse('portal:te_reports')).status_code, 404)

    def test_needs_threat_view_scores(self):
        switches(customer_visibility_enabled=True)
        from unittest import mock
        self.login(self.cust)
        with mock.patch('threat_exposure.access.has_perm', return_value=False):
            self.assertEqual(self.client.get(reverse('portal:te_reports')).status_code, 404)

    def test_other_customer_report_is_404(self):
        switches(customer_visibility_enabled=True)
        other = ThreatReport.objects.create(organization=self.b, report_type='executive', audience='customer',
                                            title='B report', period_start=timezone.localdate(),
                                            period_end=timezone.localdate(), content={}, status='released')
        self.login(self.cust)
        self.assertEqual(self.client.get(reverse('portal:te_report', args=[other.pk])).status_code, 404)


class ScheduledDeliveryTests(_Base):
    def test_types_registered_with_the_reports_scheduler(self):
        from reports.access import REPORT_TYPE_PERMS
        from reports.generators import EXTRA_REPORT_TYPES, REPORT_GENERATORS
        from threat_exposure import report_schedule as rs
        for key in (rs.TECHNICAL, rs.CUSTOMER):
            self.assertIn(key, REPORT_GENERATORS)
            self.assertIn(key, EXTRA_REPORT_TYPES)
        self.assertEqual(REPORT_TYPE_PERMS[rs.TECHNICAL], 'threat_view_details')
        self.assertEqual(REPORT_TYPE_PERMS[rs.CUSTOMER], 'threat_publish_reports')

    def test_customer_schedule_sends_only_released_reports(self):
        from threat_exposure.report_schedule import CustomerReport, TechnicalReport
        self.scored()
        self.assertFalse(CustomerReport(self.a).generate()['available'])  # switch off
        switches(customer_reports_enabled=True)
        out = CustomerReport(self.a).generate()
        self.assertFalse(out['available'])  # nothing released yet
        content = rb.build(self.a, report_type='executive', audience=rb.CUSTOMER)
        ThreatReport.objects.create(organization=self.a, report_type='executive', audience='customer', title='Draft',
                                    period_start=timezone.localdate(), period_end=timezone.localdate(),
                                    content=content)
        self.assertFalse(CustomerReport(self.a).generate()['available'])
        ThreatReport.objects.create(organization=self.a, report_type='executive', audience='customer', title='Rel',
                                    period_start=timezone.localdate(), period_end=timezone.localdate(),
                                    content=content, status='released', released_at=timezone.now())
        out = CustomerReport(self.a).generate()
        self.assertTrue(out['available'])
        tech = TechnicalReport(self.a).generate()
        self.assertTrue(tech['available'])
        self.assertNotIn('203.0.113.77', dumps(tech))  # a schedule never e-mails sensitive detail
        set_system(threat_exposure_enabled=False)
        self.assertFalse(TechnicalReport(self.a).generate()['available'])

    def test_scheduled_pdf_uses_the_report_layout(self):
        """A scheduled PDF is the rendered report, never the reports app's
        plain-text dump of the data; an unavailable report keeps that plain
        PDF (it carries the reason)."""
        from types import SimpleNamespace

        from reports.generators import generate_report
        from threat_exposure import report_schedule as rs
        self.scored()
        switches(customer_reports_enabled=True)
        template = SimpleNamespace(report_type=rs.TECHNICAL, name='TE tech', organization=self.a)
        name, pdf = generate_report(template, 'pdf', organization=self.a)
        self.assertTrue(name.endswith('.pdf'))
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertNotIn(b'"available": true', pdf)
        self.assertNotIn(b'203.0.113.77', pdf)
        template = SimpleNamespace(report_type=rs.CUSTOMER, name='TE cust', organization=self.a)
        _name, plain = generate_report(template, 'pdf', organization=self.a)  # nothing released
        self.assertIn(b'released', plain)
