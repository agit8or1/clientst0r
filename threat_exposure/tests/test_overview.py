"""118.16 Customer 360 risk section and overview summary: summary fields,
empty / insufficient / provisional states (scenario 1), direction display
(scenarios 9 and 10), band boundaries in the UI, isolation (scenario 12),
portal visibility, the AI adjustment override form, the Customer 360 section
and the scheduler registration."""
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import overview
from threat_exposure.models import (
    CustomerThreatSettings, Finding, RecalculationRequest, RiskException, ScoreResult, ThreatExposureSettings,
)
from threat_exposure.tests.test_foundation import make_tech, set_system


def breakdown(residual=60):
    return {
        'model_version': 'tea-2026.1',
        'categories': [
            {'category': 'identity', 'label': 'Identity and authentication', 'applicable': True, 'weight': 15,
             'normalized_weight': 0.15, 'inherent': 80.0, 'residual': float(residual), 'band': 'elevated',
             'completeness': 75.0, 'confidence': 60.0,
             'controls': [
                 {'control_id': 'identity-mfa-admins', 'name': 'MFA for administrators', 'scope_id': None,
                  'state': 'missing', 'state_label': 'Missing', 'status': 'missing', 'provenance': 'manual',
                  'unconfirmed': False, 'credit': 0.0, 'gap': 1.0, 'importance': 9, 'coverage': None,
                  'confidence': 0.8, 'accepted_risk': False, 'compensating': False, 'notes': [],
                  'overall_reduction': 6.5, 'category_reduction': 30.0},
                 {'control_id': 'identity-sso', 'name': 'Single sign-on', 'scope_id': None, 'state': 'unknown',
                  'state_label': 'Unknown', 'status': 'unknown', 'provenance': 'unknown', 'unconfirmed': False,
                  'credit': 0.0, 'gap': 1.0, 'importance': 3, 'coverage': None, 'confidence': 0.0,
                  'accepted_risk': False, 'compensating': False, 'notes': [], 'overall_reduction': 1.0,
                  'category_reduction': 4.0},
                 {'control_id': 'identity-ca', 'name': 'Conditional access', 'scope_id': None,
                  'state': 'enabled_unverified', 'state_label': 'Enabled, not verified', 'status': 'partial',
                  'provenance': 'ai_suggested', 'unconfirmed': True, 'credit': 0.5, 'gap': 0.5, 'importance': 5,
                  'coverage': None, 'confidence': 0.4, 'accepted_risk': False, 'compensating': False,
                  'notes': [], 'overall_reduction': 2.0, 'category_reduction': 8.0},
             ],
             'findings': [], 'effective_safeguards': [], 'missing_safeguards': ['MFA for administrators'],
             'unknown_controls': ['Single sign-on'], 'affected_scopes': []},
            {'category': 'physical', 'label': 'Physical security', 'applicable': False, 'weight': 1,
             'normalized_weight': 0.0, 'not_applicable_justification': 'Fully remote company',
             'inherent': None, 'residual': None, 'band': 'not_applicable', 'completeness': 0.0,
             'confidence': 0.0, 'controls': [], 'findings': [], 'effective_safeguards': [],
             'missing_safeguards': [], 'unknown_controls': [], 'affected_scopes': []},
        ],
        'recommendations': [
            {'kind': 'control', 'ref': 'identity-mfa-admins', 'title': 'Enforce MFA for administrators',
             'category': 'identity', 'scope_id': None, 'overall_reduction': 6.5, 'category_reduction': 30.0,
             'resolves_override': False},
            {'kind': 'control', 'ref': 'identity-ca', 'title': 'Verify conditional access', 'category': 'identity',
             'scope_id': None, 'overall_reduction': 2.0, 'category_reduction': 8.0, 'resolves_override': False},
            {'kind': 'control', 'ref': 'backup-restore-tested-recently', 'title': 'Test restores',
             'category': 'backup', 'scope_id': None, 'overall_reduction': 4.0, 'category_reduction': 20.0,
             'resolves_override': False},
            {'kind': 'control', 'ref': 'identity-sso', 'title': 'Adopt single sign-on', 'category': 'identity',
             'scope_id': None, 'overall_reduction': 1.0, 'category_reduction': 4.0, 'resolves_override': False},
        ],
        'overrides': [], 'adjustment': {'status': 'none'},
    }


def make_result(org, score, *, days_ago=0, insufficient=False, provisional=False, inherent=88, band=None,
                **kw):
    row = ScoreResult.objects.create(
        organization=org, model_version='tea-2026.1', config_revision=kw.pop('config_revision', 1),
        inputs_hash='h', engine_score=None if insufficient else score, inherent_score=inherent,
        residual_estimate=kw.pop('estimate', score), band=band or overview.vocab.band_for(score),
        completeness=kw.pop('completeness', 80), confidence=kw.pop('confidence', 70),
        insufficient_data=insufficient, provisional=provisional,
        provisional_reasons=['Some answers are unconfirmed'] if provisional else [],
        breakdown=kw.pop('breakdown', breakdown(score or 50)), **kw)
    if days_ago:
        ScoreResult.objects.filter(pk=row.pk).update(computed_at=timezone.now() - timedelta(days=days_ago))
        row.refresh_from_db()
    return row


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True, psa_enabled=True)
        self.a = Organization.objects.create(name='Overview A', slug='ov-a')
        self.b = Organization.objects.create(name='Overview B', slug='ov-b')
        self.su = User.objects.create_user('ov-su', password='pw', is_superuser=True, is_staff=True)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()


class SummaryStateTests(_Base):
    def test_no_result_is_not_assessed_never_zero(self):
        s = overview.risk_summary(self.a, staff=True)
        self.assertEqual(s['state'], 'none')
        self.assertIsNone(s['score'])
        self.assertEqual(s['band']['label'], 'Insufficient data')
        self.assertEqual([c['delta'] for c in s['changes']], [])

    def test_empty_customer_recalculates_to_insufficient_data(self):
        from threat_exposure import recalc
        row = recalc.recalculate(self.a, force=True)
        self.assertTrue(row.insufficient_data)
        s = overview.risk_summary(self.a, staff=True)
        self.assertEqual(s['state'], 'insufficient')
        self.assertIsNone(s['score'])
        self.assertEqual(s['band']['css'], 'unknown')
        g = overview.gauge(s['score'])
        self.assertIsNone(g['marker'])

    def test_provisional_state_and_fields(self):
        make_result(self.a, 70, days_ago=40)
        make_result(self.a, 78, provisional=True, uncertainty_low=70, uncertainty_high=86)
        Finding.objects.create(organization=self.a, dedup_key='f1', title='F1', category='identity',
                               severity='critical', target_date=timezone.localdate() - timedelta(days=3))
        Finding.objects.create(organization=self.a, dedup_key='f2', title='F2', category='identity', severity='high')
        Finding.objects.create(organization=self.a, dedup_key='f3', title='F3', category='identity',
                               severity='critical', status='remediated')
        RiskException.objects.create(organization=self.a, identified_risk='Legacy server', decision='accepted_risk')
        RiskException.objects.create(organization=self.a, identified_risk='Old', decision='revoked',
                                     revoked_at=timezone.now())
        s = overview.risk_summary(self.a, staff=True)
        self.assertEqual(s['state'], 'provisional')
        self.assertEqual(s['score'], 78)
        self.assertEqual(s['band']['key'], 'high')
        self.assertEqual(s['inherent'], 88)
        self.assertEqual(s['inherent_band']['key'], 'critical')
        self.assertEqual(s['previous']['score'], 70)
        self.assertEqual(s['completeness'], 80.0)
        self.assertEqual(s['confidence'], 70.0)
        self.assertEqual(s['findings'], {'critical': 1, 'high': 1, 'open': 2})
        self.assertEqual(s['overdue'], 1)
        self.assertEqual(s['accepted'], 1)
        self.assertEqual(s['controls']['unknown'], 1)
        self.assertEqual(s['controls']['unverified'], 1)
        self.assertEqual(s['uncertainty'], (70, 86))
        titles = [c['title'] for c in s['contributors']]
        self.assertEqual(titles, ['Enforce MFA for administrators', 'Test restores', 'Verify conditional access'])
        self.assertTrue(s['contributors'][0]['url'].endswith('/identity/control/identity-mfa-admins/'))
        self.assertIn('/backup/control/backup-restore-tested-recently/', s['contributors'][1]['url'])
        d30 = s['changes'][0]
        self.assertEqual((d30['key'], d30['delta'], d30['direction']), ('d30', 8, 'deteriorated'))
        self.assertIsNone(s['changes'][1]['delta'])  # nothing 90 days old: "—"
        self.assertEqual(s['changes'][1]['text'], '—')

    def test_customer_summary_hides_engine_and_estimate(self):
        make_result(self.a, 40, insufficient=True, estimate=55)
        s = overview.risk_summary(self.a, staff=False)
        self.assertIsNone(s['estimate'])
        self.assertIsNone(s['engine_score'])


class DirectionTests(_Base):
    def test_scenario_9_decrease_is_improvement(self):
        make_result(self.a, 85, days_ago=100)
        make_result(self.a, 45)
        s = overview.risk_summary(self.a, staff=True)
        d90 = s['changes'][1]
        self.assertEqual(d90['delta'], -40)
        self.assertEqual(d90['direction'], 'improved')
        self.assertEqual(d90['text'], 'Improved 40 points')
        self.assertEqual(s['previous']['direction'], 'improved')

    def test_scenario_10_increase_is_deterioration(self):
        make_result(self.a, 20, days_ago=400)
        make_result(self.a, 65)
        s = overview.risk_summary(self.a, staff=True)
        m12 = s['changes'][2]
        self.assertEqual((m12['delta'], m12['direction']), (45, 'deteriorated'))
        self.assertEqual(m12['text'], 'Deteriorated 45 points')

    def test_methodology_change_is_flagged(self):
        make_result(self.a, 50, days_ago=35, config_revision=1)
        make_result(self.a, 50, config_revision=2)
        ch = overview.risk_summary(self.a, staff=True)['changes'][0]
        self.assertEqual(ch['direction'], 'unchanged')
        self.assertTrue(ch['methodology_changed'])

    def test_direction_helper(self):
        self.assertEqual(overview.direction(-1), 'improved')
        self.assertEqual(overview.direction(1), 'deteriorated')
        self.assertEqual(overview.direction(0), 'unchanged')
        self.assertIsNone(overview.direction(None))

    def test_trend_and_dashboard_from_stored_rows(self):
        make_result(self.a, 85, days_ago=100)
        make_result(self.a, 60, days_ago=10, insufficient=True)
        make_result(self.a, 45)
        d = overview.dashboard(self.a, staff=True)
        self.assertEqual([p['score'] for p in d['trend']['scored']], [85, 45])
        self.assertEqual(len(d['trend']['lines']), 2)  # the insufficient day is a gap, not 0
        self.assertEqual(d['categories'][1]['band']['css'], 'na')
        kinds = [c['kind'] for c in d['changes_since']]
        self.assertIn('overall', kinds)


class BandBoundaryTests(_Base):
    def test_boundaries(self):
        expected = {0: 'minimal', 19: 'minimal', 20: 'low', 34: 'low', 35: 'moderate', 49: 'moderate',
                    50: 'elevated', 69: 'elevated', 70: 'high', 84: 'high', 85: 'critical', 100: 'critical'}
        for score, band in expected.items():
            with self.subTest(score=score):
                self.assertEqual(overview.band_info(overview.vocab.band_for(score))['css'], band)
        self.assertEqual(overview.band_info('insufficient_data')['css'], 'unknown')
        self.assertEqual(overview.band_info('not_applicable')['css'], 'na')
        segs = overview.gauge(70)['segments']
        self.assertEqual([(s['lo'], s['hi']) for s in segs],
                         [(0, 19), (20, 34), (35, 49), (50, 69), (70, 84), (85, 100)])
        self.assertEqual([s['key'] for s in segs if s['active']], ['high'])

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_rendered_badge_carries_band_class_and_label(self):
        for score, css, label in ((84, 'high', 'High'), (85, 'critical', 'Critical'), (19, 'minimal', 'Minimal')):
            ScoreResult.objects.filter(organization=self.a).delete()
            make_result(self.a, score)
            self.login(self.su)
            html = self.client.get(reverse('threat_exposure:overview', args=[self.a.pk])).content.decode()
            with self.subTest(score=score):
                self.assertIn(f'<span class="te-badge te-b--{css}">{label}</span>', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PagesAndIsolationTests(_Base):
    def test_overview_page_states(self):
        self.login(self.su)
        url = reverse('threat_exposure:overview', args=[self.a.pk])
        html = self.client.get(url).content.decode()
        self.assertIn('Not assessed yet', html)
        self.assertNotIn('0/100', html)
        make_result(self.a, 40, insufficient=True)
        html = self.client.get(url).content.decode()
        self.assertIn('Insufficient data', html)
        self.assertIn('Conservative estimate (staff only)', html)
        make_result(self.a, 72, provisional=True)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('Provisional', html)
        self.assertIn('Engine score', html)
        self.assertIn('No saved remediation plan.', html)  # projected risk (118.21) without a plan
        self.assertNotIn('vailable in a later release', html)
        self.assertIn('No findings to remediate yet.', html)

    def test_remediation_progress(self):
        from threat_exposure.models import Finding
        make_result(self.a, 55)
        for i, status in enumerate(('remediated', 'remediated', 'new', 'in_progress')):
            Finding.objects.create(organization=self.a, dedup_key=f'rp-{i}', title=f'Gap {i}', category='identity',
                                   severity='high', status=status)
        self.login(self.su)
        html = self.client.get(reverse('threat_exposure:overview', args=[self.a.pk])).content.decode()
        self.assertIn('2 of 4 findings remediated', html)
        self.assertNotIn('remediation progress is measured', html)

    def test_customer360_section_and_later_sections(self):
        from customer360.sections import get_section
        self.assertIsNotNone(get_section('threat'))
        make_result(self.a, 55)
        self.login(self.su)
        base = reverse('accounts:organization_detail', args=[self.a.pk])
        r = self.client.get(base + '?tab=threat')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for label in ('Executive overview', 'Business risk profile', 'External exposure', 'Internal network security',
                      'Identity and authentication', 'Endpoint and server security', 'Remote access',
                      'Email security', 'Cloud and SaaS security', 'Data protection',
                      'Backup and disaster recovery', 'Monitoring and incident response', 'Physical security',
                      'Third-party and vendor risk', 'Human risk and security awareness',
                      'Governance and compliance', 'Threat scenarios', 'Findings and recommendations',
                      'Remediation roadmap', 'Risk acceptance and exceptions', 'Assessment history', 'Reports'):
            self.assertIn(label, html)
        self.assertIn(reverse('threat_exposure:area', args=[self.a.pk, 'identity']), html)
        self.assertIn(reverse('threat_exposure:backup_home', args=[self.a.pk]), html)
        # Findings and history (118.17 / 118.18) link to their own pages; scenarios (118.20) draw in place.
        self.assertIn(reverse('threat_exposure:findings_home', args=[self.a.pk]), html)
        self.assertIn(reverse('threat_exposure:history_home', args=[self.a.pk]), html)
        r = self.client.get(base + '?tab=threat&te=scenarios')
        self.assertNotContains(r, 'available in a later release')
        self.assertContains(r, 'The stored score predates threat scenarios.')  # make_result stores none

    def test_overview_tab_shows_summary(self):
        make_result(self.a, 55)
        self.login(self.su)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.a.pk]))
        self.assertContains(r, 'id="te-summary"')
        set_system(threat_exposure_enabled=False)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.a.pk]))
        self.assertNotContains(r, 'id="te-summary"')
        self.assertTrue(ScoreResult.objects.filter(organization=self.a).exists())  # data kept

    def test_scenario_12_technician_scoped_to_a_never_sees_b(self):
        make_result(self.a, 55)
        make_result(self.b, 66)
        tech = make_tech('ov-tech', orgs=[self.a])
        self.login(tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:overview', args=[self.a.pk])).status_code, 200)
        for name in ('threat_exposure:overview', 'threat_exposure:overview_why'):
            self.assertEqual(self.client.get(reverse(name, args=[self.b.pk])).status_code, 404, name)
        from django.test import RequestFactory
        from threat_exposure.views_overview import section_visible
        req = RequestFactory().get('/')
        req.user = tech
        self.assertTrue(section_visible(req, self.a))
        self.assertFalse(section_visible(req, self.b))

    def test_customer_user_cannot_open_staff_pages(self):
        make_result(self.a, 55)
        st = ThreatExposureSettings.get()
        st.customer_visibility_enabled = True
        st.save()
        cust = User.objects.create_user('ov-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.a, role=Role.OWNER, is_active=True)
        self.login(cust)
        # Refused before the view (customer users never reach staff pages) or 404 by the view.
        self.assertIn(self.client.get(reverse('threat_exposure:overview', args=[self.a.pk])).status_code, (403, 404))

    def test_why_page_shows_engine_adjustment_and_final(self):
        make_result(self.a, 62)
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:overview_why', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)
        for text in ('Engine score', 'AI score adjustment (OPTIONAL AI)', 'Final score', 'MFA for administrators',
                     'Enforce MFA for administrators', 'Fully remote company', 'tea-2026.1'):
            self.assertContains(r, text)

    def test_recalculate_button_needs_edit(self):
        tech = make_tech('ov-l1-ro', role_key='auditor', orgs=[self.a])
        self.login(tech)
        r = self.client.post(reverse('threat_exposure:overview_recalculate', args=[self.a.pk]))
        self.assertEqual(r.status_code, 404)
        self.login(self.su)
        r = self.client.post(reverse('threat_exposure:overview_recalculate', args=[self.a.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(ScoreResult.objects.filter(organization=self.a).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PortalVisibilityTests(_Base):
    def setUp(self):
        super().setUp()
        from psa.models import ClientPSASettings
        ClientPSASettings.objects.create(organization=self.a, portal_enabled=True)
        self.cust = User.objects.create_user('ov-portal', password='pw')
        Membership.objects.create(user=self.cust, organization=self.a, role=Role.READONLY, is_active=True)
        res = make_result(self.a, 64, estimate=64)
        ScoreResult.objects.filter(pk=res.pk).update(engine_score=60)

    def test_off_by_default(self):
        self.login(self.cust)
        self.assertEqual(self.client.get(reverse('portal:te_risk')).status_code, 404)
        r = self.client.get(reverse('portal:kb_list'))
        self.assertNotContains(r, reverse('portal:te_risk'))

    def test_on_shows_final_score_only(self):
        st = ThreatExposureSettings.get()
        st.customer_visibility_enabled = True
        st.save()
        self.login(self.cust)
        r = self.client.get(reverse('portal:te_risk'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('>64<', html)
        self.assertNotIn('Engine score', html)
        self.assertNotIn('Conservative estimate', html)
        self.assertNotIn('/threat-exposure/', html)  # no links to staff pages
        self.assertNotIn('identity-mfa-admins', html)
        r = self.client.get(reverse('portal:kb_list'))
        self.assertContains(r, reverse('portal:te_risk'))

    def test_needs_the_permission(self):
        st = ThreatExposureSettings.get()
        st.customer_visibility_enabled = True
        st.save()
        other = User.objects.create_user('ov-portal-b', password='pw')
        Membership.objects.create(user=other, organization=self.a, role=Role.READONLY, is_active=True)
        from unittest import mock
        with mock.patch('threat_exposure.access.has_perm', return_value=False):
            self.login(other)
            self.assertEqual(self.client.get(reverse('portal:te_risk')).status_code, 404)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AIAdjustmentOverrideTests(_Base):
    def test_needs_manage_scoring(self):
        tech = make_tech('ov-l2', role_key='tech_l2', orgs=[self.a])
        self.login(tech)
        url = reverse('threat_exposure:overview_ai_adjustment', args=[self.a.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {'ai_adjustment_mode': 'auto'}).status_code, 404)
        self.assertFalse(CustomerThreatSettings.objects.exists())

    def test_saves_audits_and_queues_recalculation(self):
        sec = make_tech('ov-sec', role_key='security_admin', orgs=[self.a])
        self.login(sec)
        url = reverse('threat_exposure:overview_ai_adjustment', args=[self.a.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {'ai_adjustment_mode': 'suggest', 'ai_adjustment_max_points': '5'})
        self.assertEqual(r.status_code, 302)
        row = CustomerThreatSettings.objects.get(organization=self.a)
        self.assertEqual((row.ai_adjustment_mode, row.ai_adjustment_max_points), ('suggest', 5))
        log = AuditLog.objects.filter(extra_data__event='threat_ai_adjustment_override_changed').latest('pk')
        self.assertEqual(log.organization_id, self.a.pk)
        self.assertIn('ai_adjustment_mode', log.extra_data['changed_fields'])
        self.assertTrue(RecalculationRequest.objects.filter(organization=self.a).exists())
        r = self.client.post(url, {'ai_adjustment_mode': '', 'ai_adjustment_max_points': '26'})
        self.assertEqual(r.status_code, 200)  # out of bounds: form error, nothing saved
        self.assertEqual(CustomerThreatSettings.objects.get(organization=self.a).ai_adjustment_max_points, 5)


class SchedulerRegistrationTests(_Base):
    def test_tasks_registered(self):
        from core.management.commands.run_scheduler import COMMAND_TASKS
        from core.models import ScheduledTask
        from threat_exposure.jobs import SCHEDULED_TASKS
        choices = {k for k, _l in ScheduledTask.TASK_TYPES}
        ScheduledTask.get_or_create_defaults()
        self.assertEqual(set(SCHEDULED_TASKS), {
            'threat_exposure_recalc', 'threat_exposure_recalc_all', 'threat_exposure_findings',
            'threat_exposure_snapshots', 'threat_exposure_ai_adjust', 'threat_exposure_maintenance',
            'threat_exposure_adapters', 'threat_exposure_intel',
            # 119.2: Phase 119 threat intelligence tasks (threat_exposure.tests.test_ti_foundation).
            'ti_feeds_vuln', 'ti_feeds_news', 'ti_inventory', 'ti_correlate', 'ti_reconcile', 'ti_connectors',
            'ti_alerts', 'ti_briefings', 'ti_retention'})
        for task, (command, args, _switch) in SCHEDULED_TASKS.items():
            with self.subTest(task=task):
                self.assertIn(task, choices)
                self.assertEqual(COMMAND_TASKS[task], (command, args))
                self.assertTrue(ScheduledTask.objects.filter(task_type=task).exists())

    def test_command_idle_when_module_or_scoring_off(self):
        make = RecalculationRequest.objects.create
        make(organization=self.a, requested_at=timezone.now())
        st = ThreatExposureSettings.get()
        st.automated_scoring_enabled = False
        st.save()
        out = StringIO()
        call_command('threat_exposure_recalculate', stdout=out)
        self.assertIn('Automated scoring is off', out.getvalue())
        set_system(threat_exposure_enabled=False)
        out = StringIO()
        call_command('threat_exposure_recalculate', '--all', stdout=out)
        self.assertIn('off; nothing to do', out.getvalue())
        self.assertFalse(ScoreResult.objects.exists())
        self.assertTrue(RecalculationRequest.objects.filter(organization=self.a).exists())
