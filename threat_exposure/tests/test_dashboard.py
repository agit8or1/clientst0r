"""118.19 MSP-wide Threat & Exposure dashboard: every section 23 widget on
synthetic data, the customer table (columns, sort, filters, pagination), the
19 named queries, customer scope (scenario 12), the audited CSV export and
its permission, saved views, direction (scenarios 9 and 10), methodology
versus posture changes (scenario 14), and the module / dashboard switches."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization, SavedView
from locations.models import Location
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import dashboard as D
from threat_exposure import dashboard_queries as Q
from threat_exposure.models import (Assessment, BackupSystemRecord, ControlAssessment, ControlDefinition,
                                    EndpointProtectionState, ExternalService, Finding, Observation,
                                    RemoteAccessMethod, RemoteToolDetection, RiskException, ScoreResult,
                                    ThreatExposureSettings)
from threat_exposure.models.history import category_scores_from
from threat_exposure.tests.test_foundation import make_tech, set_system

NOW = timezone.now


def result(org, score, *, days_ago=0, insufficient=False, model_version='tea-2026.1', config_revision=1,
           categories=None, completeness=80, confidence=70, band=None):
    """A stored score (what threat_exposure.recalc writes), back-dated."""
    from threat_exposure import vocab
    cats = categories if categories is not None else [
        {'category': 'external_exposure', 'label': 'External exposure', 'applicable': True, 'residual': score,
         'band': vocab.band_for(score), 'completeness': completeness},
        {'category': 'identity', 'label': 'Identity', 'applicable': True, 'residual': 40.4, 'band': 'moderate',
         'completeness': completeness},
        {'category': 'remote_access', 'label': 'Remote access', 'applicable': False, 'residual': None,
         'band': 'not_applicable', 'completeness': 100},
    ]
    row = ScoreResult(organization=org, model_version=model_version, config_revision=config_revision,
                      inputs_hash='x', engine_score=None if insufficient else score,
                      final_score=None if insufficient else score,
                      band=band or ('insufficient_data' if insufficient else vocab.band_for(score)),
                      completeness=completeness, confidence=confidence, insufficient_data=insufficient,
                      provisional=False, breakdown={'categories': cats})
    row.save()
    if days_ago:
        ScoreResult.objects.filter(pk=row.pk).update(computed_at=NOW() - timedelta(days=days_ago))
    return row


def ctl(key):
    return ControlDefinition.objects.get(key=key)


def answer(org, key, state, **kw):
    kw.setdefault('provenance', 'technician_verified')
    row = ControlAssessment(organization=org, control=ctl(key), state=state, **kw)
    row.save()
    return row


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='DB-Alpha', slug='db-a')
        self.b = Organization.objects.create(name='DB-Bravo', slug='db-b')
        self.c = Organization.objects.create(name='DB-Charlie', slug='db-c')
        self.d = Organization.objects.create(name='DB-Delta', slug='db-d')
        self.su = User.objects.create_superuser('db-su', 'su@example.invalid', 'pw')

    def client_for(self, user):
        c = Client()
        c.force_login(user)
        return c


class CategoryScoresTests(_Base):
    def test_saved_from_breakdown_and_cells(self):
        r = result(self.a, 72)
        r.refresh_from_db()
        self.assertEqual(r.category_scores['external_exposure']['residual'], 72)
        self.assertFalse(r.category_scores['remote_access']['applicable'])
        self.assertEqual(category_scores_from({}), {})
        cells = {c[0]: c for c in D._category_cells(r, 25.0)}
        self.assertEqual(cells['external'][3], 72)
        self.assertEqual(cells['identity'][3], 40)           # half-up rounding of 40.4
        self.assertEqual(cells['remote'][5], 'Not applicable')
        self.assertEqual(cells['internal'][5], 'Insufficient data')   # not in the breakdown: never 0
        low = result(self.b, 50, completeness=10)
        self.assertIsNone({c[0]: c for c in D._category_cells(low, 25.0)}['external'][3])
        none = {c[0]: c for c in D._category_cells(None, 25.0)}
        self.assertEqual(none['external'][5], 'Not scored')

    def test_insufficient_overall_shows_no_category_number(self):
        r = result(self.a, 0, insufficient=True)
        self.assertTrue(all(c[3] is None for c in D._category_cells(r, 0.0)))


class WidgetTests(_Base):
    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        # A deteriorates 60 -> 90 (critical); B improves 85 -> 45 (scenario 9);
        # C has insufficient data; D has no score at all.
        result(self.a, 60, days_ago=40)
        result(self.a, 90)
        result(self.b, 85, days_ago=35)
        result(self.b, 45)
        result(self.c, 0, insufficient=True)
        Finding.objects.create(organization=self.a, dedup_key='f1', title='Exposed RDP', category='remote_access',
                               severity='critical', status='new')
        Finding.objects.create(organization=self.a, dedup_key='f2', title='Old', category='remote_access',
                               severity='critical', status='false_positive')
        Finding.objects.create(organization=self.b, dedup_key='f3', title='Patch', category='endpoint',
                               severity='medium', status='assigned', target_date=today - timedelta(days=2))
        RiskException.objects.create(organization=self.b, identified_risk='Legacy app', decision='accepted_risk',
                                     expires_on=today + timedelta(days=10))
        RiskException.objects.create(organization=self.b, identified_risk='Far', decision='accepted_risk',
                                     expires_on=today + timedelta(days=200))
        answer(self.a, 'endpoint-edr-coverage', 'enabled_unverified')
        answer(self.b, 'identity-mfa-enforcement', 'partially_implemented', provenance='ai_suggested',
               provenance_sources=[{'type': 'x', 'id': 1}])
        answer(self.a, 'identity-mfa-enrollment', 'unknown', provenance='ai_suggested',
               provenance_sources=[{'type': 'x', 'id': 1}])   # unknown is not a safeguard
        answer(self.c, 'endpoint-antivirus-coverage', 'verified_effective', source_connected=False,
               provenance='integration_observed')
        Observation.objects.create(organization=self.d, source='integration', fresh_until=NOW() - timedelta(days=1))
        answer(self.a, 'backup-immutable-backups', 'missing')
        answer(self.b, 'backup-immutable-backups', 'failed')
        answer(self.b, 'backup-offline-backups', 'missing')
        ExternalService.objects.create(organization=self.a, name='Portal', risk_score=88)
        ExternalService.objects.create(organization=self.b, name='Site', risk_score=30)
        ExternalService.objects.create(organization=self.b, name='Unscored')
        hq = Location.objects.create(organization=self.a, name='HQ')
        answer(self.a, 'internal-network-ip-reputation-filtering', 'missing', scope_kind='location', location=hq)
        Assessment.objects.create(organization=self.a, status='approved', approved_at=NOW() - timedelta(days=10))
        Assessment.objects.create(organization=self.b, status='approved', approved_at=NOW() - timedelta(days=500))

    def test_every_widget(self):
        d = D.dashboard_data(None)
        self.assertEqual(d['total'], 4)
        self.assertEqual(d['assessed'], 2)
        self.assertEqual(d['current'], 1)
        self.assertEqual(d['not_current'], 3)
        self.assertEqual(d['stale'], 1)
        self.assertEqual(d['average'], 68)            # (90 + 45) / 2, insufficient data left out
        self.assertEqual(d['average_n'], 2)
        self.assertEqual(d['critical_customers'], 1)
        self.assertEqual(d['high_customers'], 0)
        self.assertEqual((d['improving'], d['deteriorating']), (1, 1))
        self.assertEqual(d['findings']['critical'], 1)
        self.assertEqual(d['findings']['critical_customers'], 1)
        self.assertEqual(d['findings']['overdue'], 1)
        self.assertEqual(d['expiring']['count'], 1)
        self.assertEqual(d['unverified'], {'count': 2, 'customers': 2})
        self.assertEqual(d['integration']['count'], 2)
        self.assertEqual(d['integration']['customers'], 2)
        dist = {b['band']: b['count'] for b in d['distribution']}
        self.assertEqual((dist['critical'], dist['moderate'], dist['insufficient_data'], dist['not_scored']),
                         (1, 1, 1, 1))
        self.assertEqual(d['gaps'][0]['control__key'], 'backup-immutable-backups')
        self.assertEqual(d['gaps'][0]['customers'], 2)
        self.assertEqual([a['svc'].name for a in d['apps']], ['Portal', 'Site'])
        self.assertEqual(d['locations'][0]['location__name'], 'HQ')
        self.assertEqual({r.name for r in d['changes']}, {'DB-Alpha', 'DB-Bravo'})

    def test_direction_never_inverted(self):
        rows = {r.name: r for r in D.customer_rows(None)}
        self.assertEqual((rows['DB-Bravo'].change, rows['DB-Bravo'].direction), (-40, 'improving'))
        self.assertEqual((rows['DB-Alpha'].change, rows['DB-Alpha'].direction), (30, 'deteriorating'))
        self.assertIsNone(rows['DB-Charlie'].score)
        self.assertEqual(rows['DB-Charlie'].band_label, 'Insufficient data')
        self.assertEqual(rows['DB-Delta'].band, 'not_scored')

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_scenario_10_rise_is_deterioration(self):
        e = Organization.objects.create(name='DB-Echo', slug='db-e')
        result(e, 20, days_ago=31)
        result(e, 65)
        row = [r for r in D.customer_rows(None) if r.org_id == e.pk][0]
        self.assertEqual(row.direction, 'deteriorating')
        html = self.client_for(self.su).get(reverse('threat_exposure:dashboard_customers') + '?q=Echo').content.decode()
        self.assertIn('+45 deteriorated', html)

    def test_methodology_change_is_not_posture(self):
        e = Organization.objects.create(name='DB-Echo', slug='db-e')
        result(e, 70, days_ago=31, model_version='tea-2025.9')
        result(e, 40)
        row = [r for r in D.customer_rows(None) if r.org_id == e.pk][0]
        self.assertEqual(row.change_kind, 'methodology')
        d = D.dashboard_data(None)
        self.assertEqual(d['improving'], 1)           # only DB-Bravo
        self.assertEqual(d['methodology_changes'], 1)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_page_renders_widgets(self):
        resp = self.client_for(self.su).get(reverse('threat_exposure:dashboard'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        for text in ('Total customers', 'Customers assessed', 'Without a current assessment', 'Average residual risk',
                     'Critical-risk customers', 'High-risk customers', 'Customers improving',
                     'Customers deteriorating', 'Critical unresolved findings', 'Overdue remediation',
                     'Expiring accepted risks', 'Stale assessments', 'Unverified safeguards',
                     'Integration failures', 'Risk distribution', 'Most common security gaps',
                     'Highest-risk applications', 'Highest-risk locations', 'Recent significant changes',
                     'Portal', 'HQ'):
            self.assertIn(text, html)
        self.assertIn('data-kpi="total">4<', html)
        self.assertIn('-40 improved', html)
        for q in Q.QUERY_LIST:
            self.assertIn(f'?query={q.key}', html)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CustomerTableTests(_Base):
    def setUp(self):
        super().setUp()
        result(self.a, 90)
        result(self.b, 30)
        result(self.c, 0, insufficient=True)

    def names(self, html):
        import re
        return re.findall(r'data-org="(\d+)"', html)

    def test_columns_sort_and_filters(self):
        c = self.client_for(self.su)
        url = reverse('threat_exposure:dashboard_customers')
        html = c.get(url).content.decode()
        for col in ('Customer', 'Industry', 'Overall risk', 'External risk', 'Internal risk', 'Identity risk',
                    'Endpoint risk', 'Remote access risk', 'Critical findings', 'Assessment completeness',
                    'Confidence', '30-day change', 'Last assessment', 'Assigned technician'):
            self.assertIn(col, html)
        # Default: highest risk first, no score last (never sorted as 0).
        self.assertEqual(self.names(html), [str(self.a.pk), str(self.b.pk), str(self.c.pk), str(self.d.pk)])
        asc = self.names(c.get(url + '?sort=overall').content.decode())
        self.assertEqual(asc, [str(self.b.pk), str(self.a.pk), str(self.c.pk), str(self.d.pk)])
        self.assertEqual(self.names(c.get(url + '?band=critical').content.decode()), [str(self.a.pk)])
        self.assertEqual(self.names(c.get(url + '?assessed=no').content.decode()), [str(self.c.pk), str(self.d.pk)])
        self.assertEqual(self.names(c.get(url + '?q=bravo').content.decode()), [str(self.b.pk)])
        self.assertEqual(c.get(url + '?query=nope').status_code, 404)

    def test_pagination(self):
        for i in range(55):
            Organization.objects.create(name=f'DB-Extra {i:02d}', slug=f'db-x{i}')
        c = self.client_for(self.su)
        url = reverse('threat_exposure:dashboard_customers')
        self.assertEqual(len(self.names(c.get(url).content.decode())), 50)
        self.assertEqual(len(self.names(c.get(url + '?page=2').content.decode())), 9)

    def test_saved_view(self):
        c = self.client_for(self.su)
        resp = c.post(reverse('core:saved_view_save'), {'list_key': 'threat_dashboard', 'name': 'RDP',
                                                        'query': 'query=public_rdp&band=critical&bogus=1'})
        self.assertEqual(resp.status_code, 302)
        view = SavedView.objects.get(user=self.su, list_key='threat_dashboard')
        self.assertEqual(view.query, 'query=public_rdp&band=critical')


class NamedQueryTests(_Base):
    """Every query matches its condition and ignores unknown answers."""

    def setUp(self):
        super().setUp()
        self.now = NOW()
        self.asset = Asset.objects.create(organization=self.a, name='SRV1', asset_type='server')

    def svc(self, **kw):
        kw.setdefault('name', 'Svc')
        return ExternalService.objects.create(organization=self.a, **kw)

    def build(self, key):
        a, today = self.a, timezone.localdate()
        if key == 'public_apps':
            self.svc(exposure='internet_facing')
            ExternalService.objects.create(organization=self.b, name='Inside', exposure='internal')
        elif key == 'missing_inbound_reputation':
            s = self.svc()
            answer(a, 'external-exposure-inbound-ip-reputation-blocking', 'missing', scope_kind='service',
                   external_service=s)
        elif key == 'missing_outbound_reputation':
            answer(a, 'internal-network-ip-reputation-filtering', 'failed')
        elif key == 'missing_geo':
            RemoteAccessMethod.objects.create(organization=a, name='VPN', method_type='vpn',
                                              public_accessibility='public', geo_restrictions='no')
        elif key == 'unsupported_external':
            self.svc(end_of_life=today - timedelta(days=1))
        elif key == 'public_rdp':
            RemoteAccessMethod.objects.create(organization=a, name='RDP', method_type='public_rdp',
                                              public_accessibility='public')
            RemoteAccessMethod.objects.create(organization=self.b, name='RDP', method_type='public_rdp',
                                              public_accessibility='not_public')
        elif key == 'incomplete_mfa':
            answer(a, 'identity-mfa-enforcement', 'enabled_unverified', coverage_numerator=5,
                   coverage_denominator=10)
            answer(self.b, 'identity-mfa-enforcement', 'verified_effective', coverage_numerator=10,
                   coverage_denominator=10)
        elif key == 'missing_admin_mfa':
            answer(a, 'identity-administrative-mfa-enforcement', 'missing', scope_kind='population',
                   population='administrators')
        elif key == 'stale_av':
            EndpointProtectionState.objects.create(organization=a, asset=self.asset, product='AV',
                                                   definitions_updated_at=self.now - timedelta(days=30))
            other = Asset.objects.create(organization=self.b, name='PC', asset_type='desktop')
            EndpointProtectionState.objects.create(organization=self.b, asset=other, product='AV',
                                                   definitions_updated_at=self.now - timedelta(days=30),
                                                   source_connected=False)   # an integration failure instead
        elif key == 'failed_updates':
            EndpointProtectionState.objects.create(organization=a, asset=self.asset, product='AV', failed_updates=3)
        elif key == 'missing_edr':
            answer(a, 'endpoint-edr-coverage', 'partially_implemented')
        elif key == 'unresponsive_agents':
            EndpointProtectionState.objects.create(organization=a, asset=self.asset, product='EDR', is_server=True,
                                                   agent_last_seen=self.now - timedelta(days=5))
        elif key == 'missing_backup':
            BackupSystemRecord.objects.create(organization=a, asset=self.asset, coverage='not_covered')
        elif key == 'overdue_restore':
            BackupSystemRecord.objects.create(organization=a, asset=self.asset, manual_restore_result='never')
        elif key == 'unauthorized_remote':
            RemoteToolDetection.objects.create(organization=a, tool_key='anydesk', tool_name='AnyDesk',
                                               classification='unauthorized')
            RemoteToolDetection.objects.create(organization=self.b, tool_key='anydesk', tool_name='AnyDesk',
                                               classification='unauthorized', status='dismissed')
        elif key == 'high_risk_vendor':
            RemoteAccessMethod.objects.create(organization=a, name='Vendor', method_type='vendor', mfa='none')
        elif key == 'new_advisories':
            Finding.objects.create(organization=a, dedup_key='ti', title='CVE', category='external_exposure',
                                   detection_source='threat_intel')
        elif key == 'declined':
            RiskException.objects.create(organization=a, identified_risk='No EDR', decision='declined',
                                         decline_reason='Budget')
        elif key == 'overdue_reviews':
            Assessment.objects.create(organization=a, status='approved', next_review_on=today - timedelta(days=1))
        else:  # pragma: no cover
            self.fail(f'no fixture for {key}')

    def test_each_query_matches_only_its_condition(self):
        # Unknown answers everywhere at B: never a match (unknown is not a failure).
        for key in ('external-exposure-inbound-ip-reputation-blocking', 'identity-administrative-mfa-enforcement',
                    'endpoint-edr-coverage', 'backup-restore-tested-recently'):
            answer(self.b, key, 'unknown')
        for q in Q.QUERY_LIST:
            with self.subTest(query=q.key):
                sid = self.savepoint()
                self.build(q.key)
                self.assertEqual(Q.customer_ids(q, None), {self.a.pk})
                recs = Q.records(q, None)
                self.assertTrue(recs)
                self.assertTrue(all(r.organization_id == self.a.pk for r in recs))
                self.assertEqual(Q.customer_ids(q, {self.b.pk}), set())   # scope applies to every source
                self.rollback(sid)

    def savepoint(self):
        from django.db import transaction
        return transaction.savepoint()

    def rollback(self, sid):
        from django.db import transaction
        transaction.savepoint_rollback(sid)

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_result_page_lists_customers_and_records(self):
        self.build('unauthorized_remote')
        resp = self.client_for(self.su).get(reverse('threat_exposure:dashboard_customers') +
                                            '?query=unauthorized_remote')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn(f'data-org="{self.a.pk}"', html)
        self.assertNotIn(f'data-org="{self.b.pk}"', html)
        self.assertIn('AnyDesk', html)
        self.assertIn('Matching records', html)

    def test_nineteen_queries(self):
        self.assertEqual(len(Q.QUERY_LIST), 19)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ScopeTests(_Base):
    """Scenario 12: a technician limited to customers A and B sees A and B only."""

    def setUp(self):
        super().setUp()
        result(self.a, 90)
        result(self.b, 40)
        result(self.c, 88)
        Finding.objects.create(organization=self.c, dedup_key='c', title='Secret', category='identity',
                               severity='critical')
        RemoteToolDetection.objects.create(organization=self.c, tool_key='x', tool_name='HiddenTool',
                                           classification='unauthorized')
        self.analyst = make_tech('db-analyst', 'security_analyst', orgs=[self.a, self.b])
        self.manager = make_tech('db-manager', 'service_manager', orgs=[self.a])

    def test_counts_lists_and_queries_are_scoped(self):
        allowed = D.allowed_orgs(self.analyst)
        self.assertEqual(allowed, {self.a.pk, self.b.pk})
        d = D.dashboard_data(allowed)
        self.assertEqual(d['total'], 2)
        self.assertEqual(d['critical_customers'], 1)
        self.assertEqual(d['findings']['critical'], 0)
        c = self.client_for(self.analyst)
        html = c.get(reverse('threat_exposure:dashboard')).content.decode()
        self.assertIn('data-kpi="total">2<', html)
        table = c.get(reverse('threat_exposure:dashboard_customers')).content.decode()
        self.assertNotIn('DB-Charlie', table)
        self.assertNotIn('DB-Delta', table)
        q = c.get(reverse('threat_exposure:dashboard_customers') + '?query=unauthorized_remote').content.decode()
        self.assertNotIn('HiddenTool', q)
        search = c.get(reverse('threat_exposure:dashboard_customers') + '?q=Charlie').content.decode()
        self.assertIn('No customers match', search)

    def test_tech_without_permission_is_refused(self):
        tech = make_tech('db-l2', 'tech_l2', orgs=[self.a])
        self.assertEqual(self.client_for(tech).get(reverse('threat_exposure:dashboard')).status_code, 403)

    def test_export_needs_permission_and_is_audited(self):
        url = reverse('threat_exposure:dashboard_export')
        self.assertEqual(self.client_for(self.analyst).get(url).status_code, 403)
        before = AuditLog.objects.filter(action='export').count()
        resp = self.client_for(self.manager).get(url)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Customer,Industry,Overall risk', body)
        self.assertIn('DB-Alpha', body)
        self.assertNotIn('DB-Bravo', body)
        self.assertNotIn('DB-Charlie', body)
        self.assertEqual(AuditLog.objects.filter(action='export').count(), before + 1)

    def test_export_neutralises_spreadsheet_formulas(self):
        """Customer names are user-entered; a name starting with = must not
        reach the spreadsheet as a formula."""
        from core.models import Organization
        Organization.objects.filter(name='DB-Delta').update(name='=HYPERLINK("http://x")')
        body = self.client_for(self.su).get(reverse('threat_exposure:dashboard_export')).content.decode()
        self.assertNotIn('\n=HYPERLINK', body)
        self.assertNotIn(',=HYPERLINK', body)
        self.assertNotIn('"=HYPERLINK', body)
        self.assertIn("'=HYPERLINK", body)

    def test_superuser_export_has_every_customer(self):
        body = self.client_for(self.su).get(reverse('threat_exposure:dashboard_export')).content.decode()
        for name in ('DB-Alpha', 'DB-Bravo', 'DB-Charlie', 'DB-Delta'):
            self.assertIn(name, body)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SwitchTests(_Base):
    def test_module_off_hides_everything(self):
        set_system(threat_exposure_enabled=False)
        c = self.client_for(self.su)
        for name in ('dashboard', 'dashboard_customers', 'dashboard_export'):
            self.assertEqual(c.get(reverse(f'threat_exposure:{name}')).status_code, 404)
        html = c.get(reverse('core:dashboard')).content.decode()
        self.assertNotIn(reverse('threat_exposure:dashboard'), html)

    def test_dashboard_switch_off(self):
        st = ThreatExposureSettings.get()
        st.msp_dashboard_enabled = False
        st.save()
        self.assertEqual(self.client_for(self.su).get(reverse('threat_exposure:dashboard')).status_code, 404)

    def test_nav_entry_when_on(self):
        from core import nav_cache
        nav_cache.clear()
        html = self.client_for(self.su).get(reverse('threat_exposure:dashboard')).content.decode()
        self.assertIn(f'href="{reverse("threat_exposure:dashboard")}"', html)

    def test_no_engine_runs_on_render(self):
        from unittest import mock
        result(self.a, 50)
        with mock.patch('threat_exposure.recalc.recalculate') as rc, \
                mock.patch('threat_exposure.scoring.compute') as comp:
            self.assertEqual(self.client_for(self.su).get(reverse('threat_exposure:dashboard')).status_code, 200)
        rc.assert_not_called()
        comp.assert_not_called()
