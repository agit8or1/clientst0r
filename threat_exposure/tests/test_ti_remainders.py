"""Phase 119 remainders: contextual risk scoring (119.11), business application
panels and the drill-down by location (119.15), suppression rules and further
alert channel kinds (119.17), PSA projects for remediation campaigns (119.18),
chart images in PDF reports (119.28), cached dashboard results and job
concurrency (119.29). Fixture data only, no outbound call."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset, Service
from audit.models import AuditLog
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _setup_seed
from threat_exposure import jobs, report_builder as rb, report_pdf, snapshot_codec, ti_cache, ti_concurrency
from threat_exposure import ti_scoring
from threat_exposure import ti_views_data as data
from threat_exposure.models import (ExternalService, IntelAlertEvent, IntelAlertRule,
                                    IntelAlertSuppression, IntelJobLease, InventoryObservation)
from threat_exposure.scoring import (DEFAULT_MODEL, AssessmentInputs, ControlResult, CustomerProfile, Incident,
                                     Scope, ThreatIntelMatch, compute, explain)
from threat_exposure.scoring import constants as C
from threat_exposure.tests.test_foundation import _Base, make_tech, set_system
from threat_exposure.tests.test_ti_foundation import settings_on
from threat_exposure.tests.test_ti_workflows import WfBase, advisory, match
from threat_exposure.workflows import alerting, campaigns as camp, channels, reports


# --- 119.11 contextual scoring ---------------------------------------------------------------------------------

class ContextScoringTests(_Base):
    def inputs(self, *intel, incidents=(), sensitivity=None, profile_sensitivity=3):
        scope = Scope('db', 'DB', kind='asset', exposure=C.EXPOSURE_INTERNAL, data_sensitivity=sensitivity)
        ctl = ControlResult('c1', C.PHYSICAL, C.ENABLED_UNVERIFIED, scope_id='db')
        return AssessmentInputs(profile=CustomerProfile(data_sensitivity=profile_sensitivity), scopes=(scope,),
                                controls=(ctl,), intel=tuple(intel), incidents=tuple(incidents))

    def m(self, **kw):
        kw.setdefault('category', C.PHYSICAL)   # low base likelihood, so a bump is visible
        return ThreatIntelMatch('m1', 'CVE-1', 'db', C.INTEL_CONFIRMED_AFFECTED, dedup_key='intel:CVE-1:db', **kw)

    def contribution(self, r):
        self.assertEqual(len(r.intel_contributions), 1)
        return r.intel_contributions[0]

    def test_new_model_version_and_context_only_when_weighting_is_on(self):
        self.assertEqual((DEFAULT_MODEL.version, DEFAULT_MODEL.intel_method), ('tea-2026.3', 'contextual'))
        inc = Incident('security-incident:1', None, 'high')
        off = compute(self.inputs(self.m(affected_items=4), incidents=(inc,), sensitivity=5))
        self.assertEqual(self.contribution(off).weight, 1.0)                   # switch off: neutral weight
        on = compute(self.inputs(self.m(affected_items=4, context_weighting=True), incidents=(inc,), sensitivity=5))
        c = self.contribution(on)
        self.assertAlmostEqual(c.weight, round(1.25 * 1.2 * 1.15, 3))
        self.assertTrue(any('security incident' in r for r in c.reasons))
        self.assertTrue(any('data sensitivity 5' in r for r in c.reasons))
        self.assertTrue(any('4 affected items' in r for r in c.reasons))
        self.assertGreater(on.inherent_exact, off.inherent_exact)
        tree = explain(on)
        self.assertEqual(tree['model_version'], 'tea-2026.3')
        self.assertTrue(tree['threat_intelligence']['contributions'][0]['reasons'])

    def test_each_factor(self):
        base = compute(self.inputs(self.m(context_weighting=True)))
        self.assertEqual(self.contribution(base).weight, 1.0)                  # sensitivity 3, one item, no incident
        minor = compute(self.inputs(self.m(context_weighting=True),
                                    incidents=(Incident('i', 'db', 'low'),)))
        self.assertAlmostEqual(self.contribution(minor).weight, 1.1)
        resolved = compute(self.inputs(self.m(context_weighting=True),
                                       incidents=(Incident('i', 'db', 'critical', status=C.INCIDENT_RESOLVED),)))
        self.assertEqual(self.contribution(resolved).weight, 1.0)              # resolved incidents do not count
        other_scope = compute(self.inputs(self.m(context_weighting=True), incidents=(Incident('i', 'web', 'high'),)))
        self.assertEqual(self.contribution(other_scope).weight, 1.0)
        low = compute(self.inputs(self.m(context_weighting=True), profile_sensitivity=1))
        self.assertAlmostEqual(self.contribution(low).weight, 0.9)              # profile when the scope has none
        many = compute(self.inputs(self.m(context_weighting=True, affected_items=50)))
        self.assertAlmostEqual(self.contribution(many).weight, 1.3)             # capped at six steps
        capped = compute(self.inputs(self.m(context_weighting=True, weight=2.0, affected_items=50),
                                     incidents=(Incident('i', None, 'critical'),), sensitivity=5))
        self.assertEqual(self.contribution(capped).weight, DEFAULT_MODEL.max_intel_context_weight)

    def test_earlier_models_keep_their_method(self):
        weighted = DEFAULT_MODEL.with_changes(version='tea-2026.2', intel_method='weighted')
        payload = snapshot_codec.encode(weighted)
        payload.pop('intel_method')                     # as tea-2026.2 stored it (then the default)
        model = snapshot_codec.decode(payload)
        self.assertEqual((model.version, model.intel_method), ('tea-2026.2', 'weighted'))
        inputs = self.inputs(self.m(context_weighting=True, affected_items=5), sensitivity=5)
        self.assertEqual(self.contribution(compute(inputs, model)).weight, 1.0)
        with self.assertRaises(ValueError):
            DEFAULT_MODEL.with_changes(intel_incident_factor=0.5).validate()

    def test_engine_matches_carry_the_switch(self):
        from threat_exposure.tests.test_ti_ui import make_match, make_threat
        settings_on(threat_intel_enabled=True, intel_impact_enabled=True)
        _t, adv = make_threat('CVE-2026-7001')
        make_match(adv, self.a)
        rows = ti_scoring.engine_matches(self.a)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0].context_weighting)
        settings_on(intel_score_contribution_enabled=True)
        self.assertTrue(ti_scoring.engine_matches(self.a)[0].context_weighting)


# --- 119.15 application panels and locations ---------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ApplicationAndLocationTests(_Base):
    def setUp(self):
        super().setUp()
        from customer360.models import BusinessApplication
        from locations.models import Location
        from threat_exposure.tests.test_ti_ui import make_match, make_threat
        settings_on(threat_intel_enabled=True, intel_impact_enabled=True)
        self.tech = make_tech('rem-tech', role_key='tech_l2', orgs=[self.a])
        _t, self.adv = make_threat('CVE-2026-8001', kev=True)
        self.loc = Location.objects.create(organization=self.a, name='Main office')
        self.loc_b = Location.objects.create(organization=self.b, name='B office')
        self.server = Asset.objects.create(organization=self.a, name='ERP-SRV', asset_type='server')
        self.app = BusinessApplication.objects.create(service=Service.objects.create(organization=self.a,
                                                                                     name='ERP'), version='9')
        self.app.server_assets.add(self.server)
        self.app.locations.add(self.loc)
        obs = InventoryObservation.objects.create(
            organization=self.a, kind='software', product_reported='ERP', version_reported='9',
            subject_label='ERP', adapter_key='business_apps', source='clientst0r_record',
            source_record_id=f'business-app:{self.app.pk}', fingerprint='app',
            fresh_until=timezone.now() + timedelta(days=30))
        self.m_app = make_match(self.adv, self.a, key='inventory:app', inventory_kind='inventory',
                                inventory_label='ERP 9')
        self.m_app.inventory_observations.add(obs)
        self.m_srv = make_match(self.adv, self.a, key='asset:srv', inventory_kind='asset', asset=self.server,
                                inventory_label='ERP-SRV')
        svc = ExternalService.objects.create(organization=self.a, name='VPN', location=self.loc)
        self.m_svc = make_match(self.adv, self.a, key='service:vpn', external_service=svc, inventory_label='VPN')
        self.other = make_match(self.adv, self.a, key='asset:elsewhere', inventory_label='ELSEWHERE')
        self.m_b = make_match(self.adv, self.b, key='service:b', inventory_label='SECRET-B')

    def render(self, src, user, **ctx):
        req = RequestFactory().get('/')
        req.user = user
        return Template('{% load threat_exposure_tags %}' + src).render(Context({'request': req, **ctx}))

    def test_application_panel_shows_its_own_and_server_matches(self):
        rows = data.record_matches(application=self.app)
        self.assertEqual({m.pk for m in rows}, {self.m_app.pk, self.m_srv.pk})
        html = self.render("{% threat_intel_record_panel rec 'application' %}", self.tech, rec=self.app)
        self.assertIn('CVE-2026-8001', html)
        outsider = make_tech('rem-b', role_key='tech_l2', orgs=[self.b])
        self.assertEqual(self.render("{% threat_intel_record_panel rec 'application' %}", outsider,
                                     rec=self.app).strip(), '')

    def test_application_page_has_the_panel(self):
        self.client.force_login(self.su)
        r = self.client.get(reverse('customer360:app_detail', args=[self.a.pk, self.app.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'CVE-2026-8001')

    def test_location_summary_and_explorer_drill_down(self):
        rows = {r['location'].pk: r for r in data.location_summary(self.a)}
        self.assertEqual((rows[self.loc.pk]['threats'], rows[self.loc.pk]['items']), (1, 3))
        self.assertNotIn(self.loc_b.pk, rows)
        ids = set(data.scoped_matches({self.a.pk}).filter(data.location_match_q(self.loc)).values_list('pk',
                                                                                                    flat=True))
        self.assertEqual(ids, {self.m_app.pk, self.m_srv.pk, self.m_svc.pk})
        self.client.force_login(self.tech)
        url = reverse('threat_exposure:ti_explorer')
        r = self.client.get(url, {'customer': self.a.pk, 'location': self.loc.pk})
        self.assertContains(r, 'CVE-2026-8001')
        r = self.client.get(url, {'location': self.loc_b.pk})            # another customer's location
        self.assertNotContains(r, 'CVE-2026-8001')
        r = self.client.get(reverse('threat_exposure:intel_customer', args=[self.a.pk]))
        self.assertContains(r, 'Threats by location')
        self.assertContains(r, 'Main office')


# --- 119.17 suppressions and channels ------------------------------------------------------------------------------

class SuppressionTests(WfBase):
    def rule(self, **kw):
        kw.setdefault('name', 'KEV')
        kw.setdefault('condition_key', 'kev_internet_facing')
        kw.setdefault('channels', ['bell'])
        kw.setdefault('recipients', [self.su.pk])
        kw.setdefault('enabled', True)
        kw.setdefault('min_severity', 'medium')
        return IntelAlertRule.objects.create(**kw)

    def kev(self, org):
        adv = advisory(key=f'CVE-2026-55{org.pk:02d}', exploited=True)
        svc = ExternalService.objects.create(organization=org, name='VPN', exposure='internet_facing')
        return match(org, adv, service=svc)

    def test_matching_alerts_are_suppressed_until_the_end(self):
        self.kev(self.a)
        self.kev(self.b)
        rule = self.rule()
        now = timezone.now()
        s = alerting.create_suppression(self.su, name='Change window A', reason='Planned upgrade',
                                        expires_at=now + timedelta(days=1), organization=self.a)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_alert_suppression').exists())
        alerting.run(now=now)
        states = dict(IntelAlertEvent.objects.values_list('organization_id', 'state'))
        self.assertEqual(states, {self.a.pk: 'suppressed', self.b.pk: 'sent'})
        s.refresh_from_db()
        self.assertEqual(s.suppressed_count, 1)
        # Expired: alerts flow again (after the cooldown of the suppressed one).
        later = now + timedelta(days=2)
        alerting.run(now=later)
        self.assertTrue(IntelAlertEvent.objects.filter(organization=self.a, state='sent').exists())
        self.assertEqual(rule.events.filter(organization=self.a).count(), 2)

    def test_validation_and_end(self):
        now = timezone.now()
        with self.assertRaises(ValidationError):
            alerting.create_suppression(self.su, name='x', reason='', expires_at=now + timedelta(hours=1))
        with self.assertRaises(ValidationError):
            alerting.create_suppression(self.su, name='x', reason='r', expires_at=now - timedelta(hours=1))
        with self.assertRaises(ValidationError):
            alerting.create_suppression(self.su, name='x', reason='r', expires_at=now + timedelta(days=365))
        s = alerting.create_suppression(self.su, name='x', reason='r', expires_at=now + timedelta(hours=1),
                                        condition_key='sync_failed')
        alerting.end_suppression(s, self.su)
        self.assertFalse(alerting.active_suppressions(timezone.now()))

    def test_push_and_sms_channels(self):
        self.kev(self.a)
        self.rule(channels=['push', 'sms'])
        with mock.patch('psa.webpush.notify_user', return_value=2) as push, \
                mock.patch('api_mobile.push.send_push_to_user', return_value=1), \
                mock.patch.object(channels, 'sms_enabled', return_value=False):
            alerting.run(now=timezone.now())
        ev = IntelAlertEvent.objects.get()
        push.assert_called()
        log = {e['channel']: e for e in ev.delivery_log}
        self.assertTrue(log['push']['ok'])
        self.assertFalse(log['sms']['ok'])
        self.assertIn('SMS is off', log['sms']['detail'])
        keys = [k for k, _l in channels.channel_choices()]
        self.assertIn('push', keys)
        self.assertIn('sms', keys)

    def test_sms_text_is_short_and_sent_to_profile_phones(self):
        m = self.kev(self.a)
        ev = IntelAlertEvent.objects.create(organization=self.a, threat=m.threat, dedup_key='x', title='T' * 500,
                                            detail='SECRET DETAIL')
        profile = self.su.profile
        profile.phone = '+15550001111'
        profile.save()
        with mock.patch.object(channels, 'sms_enabled', return_value=True), \
                mock.patch('core.sms.send_sms', return_value={'success': True}) as send:
            self.assertEqual(channels.send_sms(ev, [self.su]), (1, 0, 0))
        text = send.call_args[0][1]
        self.assertLessEqual(len(text), channels.SMS_MAX)
        self.assertNotIn('SECRET DETAIL', text)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_pages_need_the_manage_permission(self):
        c = Client()
        c.force_login(self.su)
        self.assertEqual(c.get(reverse('threat_exposure:ti_alert_suppressions')).status_code, 200)
        self.assertEqual(c.get(reverse('threat_exposure:ti_alert_suppression_new')).status_code, 200)
        r = c.post(reverse('threat_exposure:ti_alert_suppression_new'), {
            'name': 'Quiet', 'reason': 'Known issue', 'organization': self.a.pk,
            'expires_at': (timezone.localtime() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M')})
        self.assertEqual(r.status_code, 302)
        s = IntelAlertSuppression.objects.get()
        self.assertEqual(c.post(reverse('threat_exposure:ti_alert_suppression_end', args=[s.pk])).status_code, 302)
        s.refresh_from_db()
        self.assertIsNotNone(s.ended_at)
        tech = make_tech('rem-l1', role_key='tech_l1', orgs=[self.a])
        c2 = Client()
        c2.force_login(tech)
        self.assertIn(c2.get(reverse('threat_exposure:ti_alert_suppressions')).status_code, (403, 404))
        self.assertIn(c2.post(reverse('threat_exposure:ti_alert_suppression_end', args=[s.pk])).status_code,
                      (403, 404))


# --- 119.18 PSA projects -----------------------------------------------------------------------------------------

class CampaignProjectTests(WfBase):
    def setUp(self):
        super().setUp()
        _setup_seed()
        _enable_psa_global()
        _enable_psa_for(self.a)
        _enable_psa_for(self.b)
        set_system(projects_enabled=True)
        self.adv = advisory()
        self.asset_a = Asset.objects.create(organization=self.a, name='A-SERVER', asset_type='server')
        self.asset_b = Asset.objects.create(organization=self.b, name='B-SECRET-HOST', asset_type='server')
        match(self.a, self.adv, label='A-SERVER', asset=self.asset_a)
        match(self.b, self.adv, label='B-SECRET-HOST', asset=self.asset_b)

    def campaign(self):
        c = camp.create(self.su, self.adv.threat, priority='high', deadline=timezone.localdate() + timedelta(days=7),
                        instructions='Patch to 2.0', checklist=['Version checked', 'Service restarted'])
        camp.set_status(c, self.su, 'active')
        return c

    def test_one_project_per_customer_without_cross_customer_content(self):
        from psa.models import Project
        c = self.campaign()
        t = c.targets.get(organization=self.a)
        ticket, _ = camp.create_ticket(t, self.su)
        r = camp.create_projects(c, self.su)
        self.assertEqual(r['created'], 2)
        pa = Project.objects.get(client_org=self.a)
        self.assertEqual((pa.organization_id, pa.is_billable, pa.status), (self.a.pk, False, 'active'))
        self.assertIn('A-SERVER', pa.description)
        self.assertNotIn('B-SECRET-HOST', pa.description)
        self.assertNotIn('TE-B', pa.description)
        self.assertEqual(list(pa.tasks.order_by('sort_order').values_list('title', flat=True)),
                         ['Version checked', 'Service restarted'])
        ticket.refresh_from_db()
        self.assertEqual(ticket.project_id, pa.pk)
        # Idempotent, and a second campaign for the same threat reuses the customer's open project.
        self.assertEqual(camp.create_projects(c, self.su)['created'], 0)
        c2 = self.campaign()
        self.assertEqual(camp.create_projects(c2, self.su), {'created': 0, 'linked': 2, 'skipped': 0})
        self.assertEqual(Project.objects.count(), 2)
        # Completing the project never verifies the target.
        Project.objects.filter(pk=pa.pk).update(status='completed')
        t.refresh_from_db()
        self.assertNotEqual(t.status, 'verified')

    def test_projects_off_or_no_permission_skip(self):
        c = self.campaign()
        set_system(projects_enabled=False)
        self.assertEqual(camp.create_projects(c, self.su)['skipped'], 2)
        set_system(projects_enabled=True)
        from psa.models import Project
        tech = make_tech('rem-camp', role_key='tech_l3', orgs=[self.a])
        camp.create_projects(c, tech)
        self.assertFalse(Project.objects.filter(client_org=self.b).exists())   # never another customer's target

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_campaign_page_actions(self):
        from psa.models import Project
        c = self.campaign()
        client = Client()
        client.force_login(self.su)
        r = client.get(reverse('threat_exposure:ti_campaign', args=[c.pk]))
        self.assertContains(r, 'Create customer PSA projects')
        t = c.targets.get(organization=self.a)
        client.post(reverse('threat_exposure:ti_campaign_target_action', args=[c.pk, t.pk, 'project']))
        self.assertEqual(Project.objects.filter(client_org=self.a).count(), 1)
        client.post(reverse('threat_exposure:ti_campaign_action', args=[c.pk, 'projects']))
        self.assertEqual(Project.objects.count(), 2)
        self.assertContains(client.get(reverse('threat_exposure:ti_campaign', args=[c.pk])), 'psa/projects/')


# --- 119.28 chart images ------------------------------------------------------------------------------------------

class ReportChartTests(WfBase):
    def test_providers_add_charts_and_the_pdf_draws_them(self):
        match(self.a, advisory())
        d = reports.p_summary(self.a, audience=rb.INTERNAL)
        self.assertTrue(d['charts'])
        self.assertTrue(reports.p_aging(self.a, audience=rb.INTERNAL)['charts'])
        self.assertTrue(reports.p_history(self.a, audience=rb.INTERNAL)['charts'])
        chart = rb.clean_chart(d['charts'][0])
        self.assertEqual(len(chart['labels']), len(chart['values']))
        self.assertIsNone(rb.clean_chart({'labels': ['a'], 'values': ['x']}))
        content = {'meta': {'title': 'T', 'customer': 'TE-A'}, 'sections': [
            {'key': 'intel_summary', 'title': 'Summary', 'kv': [], 'tables': [], 'charts': [chart]}]}
        tables = report_pdf._tables(content)
        self.assertTrue(any(t.get('chart') for t in tables))
        import reports.pdf_export as pe
        with mock.patch.object(pe, 'bar_chart', wraps=pe.bar_chart) as drawn:
            pdf = report_pdf.render(content)
        self.assertTrue(pdf.startswith(b'%PDF'))
        drawn.assert_called_once()

    def test_bar_chart_handles_empty_and_bad_values(self):
        from reports.pdf_export import bar_chart, build_pdf
        self.assertIsNone(bar_chart({'labels': [], 'values': []}))
        self.assertIsNotNone(bar_chart({'labels': ['a', 'b'], 'values': [0, 'x']}))
        pdf = build_pdf(title='t', tables=[{'heading': 'c', 'chart': {'labels': ['a'], 'values': [3]},
                                            'header_row': [], 'body_rows': []}])
        self.assertTrue(pdf.startswith(b'%PDF'))


# --- 119.29 cache and concurrency ---------------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DashboardCacheTests(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        settings_on(threat_intel_enabled=True, intel_impact_enabled=True)

    def test_cached_per_scope_and_dropped_on_ingest(self):
        calls = []

        def compute():
            calls.append(1)
            return {'n': len(calls)}
        self.assertEqual(ti_cache.cached('k', None, compute), {'n': 1})
        self.assertEqual(ti_cache.cached('k', None, compute), {'n': 1})        # cached
        self.assertEqual(ti_cache.cached('k', {self.a.pk}, compute), {'n': 2})  # another viewer scope
        ti_cache.bump('test')
        self.assertEqual(ti_cache.cached('k', None, compute), {'n': 3})        # dropped on ingest
        settings_on(intel_dashboard_cache_seconds=0)
        ti_cache.cached('k', None, compute)
        ti_cache.cached('k', None, compute)
        self.assertEqual(len(calls), 5)                                         # 0 = no cache

    def test_ti_task_bumps_the_generation(self):
        settings_on(notifications_enabled=True)
        before = ti_cache.generation()
        self.assertEqual(ti_cache.generation(), before)
        jobs.run_ti_task('ti_alerts', lambda m: None)
        self.assertNotEqual(ti_cache.generation(), before)

    def test_overview_uses_the_cache(self):
        self.client.force_login(self.su)
        url = reverse('threat_exposure:ti_overview')
        self.assertEqual(self.client.get(url).status_code, 200)
        with mock.patch.object(data, 'overview_kpis', side_effect=AssertionError('not cached')):
            self.assertEqual(self.client.get(url).status_code, 200)
        ti_cache.bump('test')
        with mock.patch.object(data, 'overview_kpis', side_effect=RuntimeError('recomputed')):
            with self.assertRaises(RuntimeError):
                self.client.get(url)


class JobConcurrencyTests(_Base):
    def test_slots_and_one_job_of_a_kind(self):
        settings_on(intel_job_concurrency=1)
        lease, _ = ti_concurrency.acquire('ti_feeds_vuln')
        self.assertIsNotNone(lease)
        other, reason = ti_concurrency.acquire('ti_correlate')
        self.assertIsNone(other)
        self.assertIn('deferred', reason)
        settings_on(intel_job_concurrency=2)
        same, reason = ti_concurrency.acquire('ti_feeds_vuln')
        self.assertIsNone(same)
        self.assertIn('already running', reason)
        second, _ = ti_concurrency.acquire('ti_correlate')
        self.assertIsNotNone(second)
        ti_concurrency.release(lease)
        ti_concurrency.release(second)
        self.assertFalse(IntelJobLease.objects.exists())

    def test_stale_leases_expire_and_run_leased_releases(self):
        now = timezone.now()
        IntelJobLease.objects.create(slot=0, task='ti_news', started_at=now - timedelta(days=1),
                                     expires_at=now - timedelta(hours=1))
        settings_on(intel_job_concurrency=1)
        self.assertEqual(ti_concurrency.run_leased('ti_correlate', lambda: 'done'), 'done')
        self.assertFalse(IntelJobLease.objects.exists())
        with self.assertRaises(RuntimeError):
            ti_concurrency.run_leased('ti_correlate', lambda: (_ for _ in ()).throw(RuntimeError()))
        self.assertFalse(IntelJobLease.objects.exists())

    def test_run_ti_task_respects_the_limit(self):
        settings_on(threat_intel_enabled=True, notifications_enabled=True, intel_job_concurrency=1)
        now = timezone.now()
        IntelJobLease.objects.create(slot=0, task='ti_feeds_vuln', started_at=now, expires_at=now + timedelta(hours=1))
        out = jobs.run_ti_task('ti_alerts', lambda m: None)
        self.assertIn('deferred', out)
