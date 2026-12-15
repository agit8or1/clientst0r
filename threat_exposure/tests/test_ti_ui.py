"""Threat Intelligence user interface (119.13 overview, newsfeed and CVE
explorer; 119.14 advisory detail and triage; 119.15 Customer 360 and record
panels; 119.19 watchlists, suggestions and briefings)."""
from datetime import timedelta

from django.core import mail
from django.template import Context, Template
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from assets.models import Asset
from audit.models import AuditLog
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import access, triage, watchlists
from threat_exposure import ti_views_data as data
from threat_exposure.models import (Advisory, AdvisoryMatch, BriefingSubscription, ExternalService, Manufacturer,
                                    NewsItem, Product, Threat, ThreatBriefing, ThreatTriage, Watchlist,
                                    WatchlistEntry)
from threat_exposure.tests.test_foundation import _Base, make_tech
from threat_exposure.tests.test_ti_foundation import settings_on, source


def make_threat(key, *, severity='critical', kev=False, title=None, product='Exchange Server', vendor='Microsoft'):
    t = Threat.objects.create(canonical_key=key, title=title or f'{product} flaw', severity=severity,
                              kev_listed=kev, cvss_score=9.8 if severity == 'critical' else 7.5,
                              last_material_change_at=timezone.now())
    adv = Advisory.objects.create(key=key, title=t.title, product=product, vendor=vendor, threat=t,
                                  severity=severity or 'high', remediation='Install the update.')
    return t, adv


def make_match(adv, org, key='service:1:app', status='confirmed_affected', **kw):
    kw.setdefault('inventory_label', f'{adv.product} at {org.name}')
    kw.setdefault('product_seen', adv.product)
    return AdvisoryMatch.objects.create(organization=org, advisory=adv, threat=adv.threat, match_key=key,
                                        inventory_kind=kw.pop('inventory_kind', 'service'),
                                        computed_status=status, status=status, **kw)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _TIBase(_Base):
    def setUp(self):
        super().setUp()
        settings_on(threat_intel_enabled=True, intel_watchlists_enabled=True, intel_impact_enabled=True)
        self.tech = make_tech('ti-ui-tech', role_key='tech_l2', orgs=[self.a])
        self.t1, self.adv1 = make_threat('CVE-2026-1001', kev=True)
        self.t2, self.adv2 = make_threat('CVE-2026-1002', severity='high', product='FortiOS', vendor='Fortinet')
        self.m_a = make_match(self.adv1, self.a, exposure='internet_facing')
        self.m_b = make_match(self.adv1, self.b, key='service:2:app', inventory_label='SECRET-B-HOST')
        self.m_b2 = make_match(self.adv2, self.b, key='service:3:app', status='potentially_affected',
                               inventory_label='SECRET-B-FW')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()


class GateTests(_TIBase):
    def test_off_is_404_and_no_permission_is_403(self):
        self.login(self.su)
        settings_on(threat_intel_enabled=False)
        for name in ('ti_overview', 'ti_news', 'ti_explorer', 'ti_dismissals', 'ti_watchlists', 'ti_briefings'):
            self.assertEqual(self.client.get(reverse(f'threat_exposure:{name}')).status_code, 404, name)
        settings_on(threat_intel_enabled=True)
        nobody = make_tech('ti-ui-cust', role_key='customer_admin', orgs=[self.a])
        self.login(nobody)
        self.assertEqual(self.client.get(reverse('threat_exposure:ti_overview')).status_code, 403)

    def test_watchlists_need_their_switch(self):
        settings_on(intel_watchlists_enabled=False)
        self.login(self.su)
        self.assertEqual(self.client.get(reverse('threat_exposure:ti_watchlists')).status_code, 404)
        self.assertEqual(self.client.get(reverse('threat_exposure:ti_overview')).status_code, 200)


class OverviewTests(_TIBase):
    def test_superuser_sees_all_customers(self):
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:ti_overview'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['k']['confirmed_customers'], 2)
        self.assertEqual(r.context['k']['exploited'], 1)
        self.assertContains(r, 'data-kpi="internet"')

    def test_technician_counts_are_limited_to_their_customers(self):
        self.login(self.tech)
        r = self.client.get(reverse('threat_exposure:ti_overview'))
        self.assertEqual(r.status_code, 200)
        k = r.context['k']
        self.assertEqual(k['confirmed_customers'], 1)
        self.assertEqual(k['potential_customers'], 0)
        self.assertEqual(k['internet'], 1)
        # The FortiOS threat only affects customer B: not relevant to this technician...
        self.assertNotIn(self.t2, r.context['latest'])
        # ...but visible as public intelligence in the all view, without B's counts.
        r = self.client.get(reverse('threat_exposure:ti_overview') + '?scope=all')
        t2 = next(t for t in r.context['latest'] if t.pk == self.t2.pk)
        self.assertEqual(t2.impact['potential'], 0)
        self.assertNotContains(r, 'SECRET-B')
        self.assertNotContains(r, self.b.name)


class NewsfeedTests(_TIBase):
    def test_threat_entries_with_impact_and_headlines(self):
        src = source('news', kind='news')
        NewsItem.objects.create(source=src, guid='g1', url='https://news.example.invalid/1', headline='Exchange hit',
                                threat=self.t1, cve_ids=['CVE-2026-1001'], published_at=timezone.now())
        self.login(self.tech)
        r = self.client.get(reverse('threat_exposure:ti_news'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'CVE-2026-1001')
        self.assertContains(r, 'Exchange hit')
        self.assertContains(r, 'Known exploited')
        row = r.context['rows'][0]
        self.assertEqual(row.impact['confirmed'], 1)
        r = self.client.get(reverse('threat_exposure:ti_news') + '?view=news')
        self.assertContains(r, 'Exchange hit')


class ExplorerTests(_TIBase):
    def test_filters_and_scope(self):
        self.login(self.su)
        url = reverse('threat_exposure:ti_explorer')
        r = self.client.get(url + '?exploited=yes')
        self.assertEqual([t.pk for t in r.context['rows']], [self.t1.pk])
        r = self.client.get(url + '?vendor=fortinet')
        self.assertEqual([t.pk for t in r.context['rows']], [self.t2.pk])
        r = self.client.get(url + '?cvss=9')
        self.assertEqual([t.pk for t in r.context['rows']], [self.t1.pk])
        r = self.client.get(url + f'?customer={self.b.pk}&status=potentially_affected')
        self.assertEqual([t.pk for t in r.context['rows']], [self.t2.pk])

    def test_customer_filter_outside_scope_matches_nothing(self):
        self.login(self.tech)
        r = self.client.get(reverse('threat_exposure:ti_explorer') + f'?scope=all&customer={self.b.pk}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(r.context['rows']), [])
        self.assertNotIn(self.b.pk, [pk for pk, _n in r.context['customers']])

    def test_export_is_audited_and_scoped(self):
        self.login(self.su)
        before = AuditLog.objects.filter(action='export').count()
        r = self.client.get(reverse('threat_exposure:ti_explorer_export') + '?scope=all')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('CVE-2026-1001', body)
        self.assertNotIn('SECRET-B', body)
        self.assertGreater(AuditLog.objects.filter(action='export').count(), before)

    def test_export_needs_permission(self):
        self.login(self.tech)
        expected = 200 if access.holds_anywhere(self.tech, 'threat_export') else 403
        self.assertEqual(self.client.get(reverse('threat_exposure:ti_explorer_export')).status_code, expected)

    def test_saved_views_registered(self):
        from core.workspace import SAVED_VIEW_BY_VIEW
        self.assertEqual(SAVED_VIEW_BY_VIEW['threat_exposure:ti_explorer'], 'ti_explorer')


class ThreatDetailTests(_TIBase):
    def test_every_tab_renders(self):
        from threat_exposure.views_ti import TABS
        self.login(self.su)
        for key, _label in TABS:
            r = self.client.get(reverse('threat_exposure:ti_threat', args=[self.t1.pk]) + f'?tab={key}')
            self.assertEqual(r.status_code, 200, key)
        self.assertEqual(self.client.get(reverse('threat_exposure:ti_threat', args=[self.t1.pk])
                                         + '?tab=nope').status_code, 404)

    def test_impact_tabs_limited_to_the_technicians_customers(self):
        self.login(self.tech)
        for tab in ('impact', 'assets', 'evidence', 'exposure', 'tickets', 'timeline', 'overview'):
            r = self.client.get(reverse('threat_exposure:ti_threat', args=[self.t1.pk]) + f'?tab={tab}')
            self.assertEqual(r.status_code, 200, tab)
            self.assertNotContains(r, 'SECRET-B', msg_prefix=tab)
            self.assertNotContains(r, self.b.name, msg_prefix=tab)
        r = self.client.get(reverse('threat_exposure:ti_threat', args=[self.t1.pk]) + '?tab=assets')
        self.assertContains(r, 'Why flagged')

    def test_explanation_adapter_prefers_engine_lines(self):
        self.m_a.explanation = [{'kind': 'reason', 'text': 'Exact catalog match on build 15.2'}]
        self.assertEqual(data.match_explanation(self.m_a)[0]['text'], 'Exact catalog match on build 15.2')
        self.m_a.explanation = []
        self.m_a.status = 'version_unknown'
        kinds = [w['kind'] for w in data.match_explanation(self.m_a)]
        self.assertIn('verify', kinds)


class TriageTests(_TIBase):
    def post(self, threat, **payload):
        return self.client.post(reverse('threat_exposure:ti_threat_triage', args=[threat.pk]), payload)

    def test_follow_toggles(self):
        self.login(self.tech)
        self.post(self.t1, action='follow')
        self.assertTrue(ThreatTriage.objects.filter(threat=self.t1, user=self.tech, action='follow',
                                                    is_active=True).exists())
        self.post(self.t1, action='follow')
        self.assertFalse(ThreatTriage.objects.filter(threat=self.t1, user=self.tech, action='follow',
                                                     is_active=True).exists())

    def test_dismiss_needs_reason_scope_and_is_audited(self):
        self.login(self.tech)
        self.post(self.t1, action='dismiss', org=str(self.a.pk), reason='')
        self.assertFalse(ThreatTriage.objects.filter(action='dismiss').exists())
        r = self.post(self.t1, action='dismiss', org=str(self.b.pk), reason='not ours')
        self.assertEqual(r.status_code, 403)
        r = self.post(self.t1, action='dismiss', org='all', reason='not ours')
        self.assertEqual(r.status_code, 403)       # every customer needs the permission everywhere
        self.post(self.t1, action='dismiss', org=str(self.a.pk), reason='compensating control in place')
        row = ThreatTriage.objects.get(action='dismiss')
        self.assertEqual(row.organization_id, self.a.pk)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_intel_triage_dismiss').exists())

    def test_review_by_someone_else_only(self):
        row, _ = triage.act(self.tech, self.t1, 'dismiss', org=self.a, reason='mitigated')
        with self.assertRaises(Exception):
            triage.review(self.tech, row)
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:ti_dismissals'))
        self.assertContains(r, 'Mark reviewed')
        self.client.post(reverse('threat_exposure:ti_triage_row', args=[row.pk, 'review']))
        row.refresh_from_db()
        self.assertEqual(row.reviewed_by, self.su)

    def test_material_change_reopens_review(self):
        row, _ = triage.act(self.tech, self.t1, 'dismiss', org=self.a, reason='mitigated')
        ack, _ = triage.act(self.tech, self.t1, 'acknowledge', org=self.a)
        ThreatTriage.objects.filter(pk__in=[row.pk, ack.pk]).update(created_at=timezone.now() - timedelta(hours=1))
        from threat_exposure.intel import store
        store._notify(source('nvd'), {self.t1.pk})          # the 119.9 material change hook
        row.refresh_from_db()
        ack.refresh_from_db()
        self.assertFalse(row.is_active)
        self.assertIsNotNone(row.reopened_at)
        self.assertFalse(ack.is_active)
        self.login(self.su)
        r = self.client.get(reverse('threat_exposure:ti_dismissals') + '?state=reopened')
        self.assertContains(r, 'Reopened')

    def test_assign_checks_the_assignee(self):
        outsider = make_tech('ti-ui-out', role_key='tech_l2', orgs=[self.b])
        self.login(self.tech)
        self.post(self.t1, action='assign', org=str(self.a.pk), assignee=str(outsider.pk))
        self.assertFalse(ThreatTriage.objects.filter(action='assign').exists())
        self.post(self.t1, action='assign', org=str(self.a.pk), assignee=str(self.tech.pk))
        self.assertEqual(ThreatTriage.objects.get(action='assign').assigned_to, self.tech)
        self.assertEqual(data.assignees([self.t1.pk], {self.a.pk})[self.t1.pk], self.tech.username)


class WatchlistTests(_TIBase):
    def test_create_add_entries_and_match_without_inventory(self):
        self.login(self.tech)
        r = self.client.post(reverse('threat_exposure:ti_watchlist_new'), {'name': 'Fortinet', 'visibility': 'private'})
        wl = Watchlist.objects.get(name='Fortinet')
        self.assertRedirects(r, reverse('threat_exposure:ti_watchlist', args=[wl.pk]), fetch_redirect_response=False)
        self.client.post(reverse('threat_exposure:ti_watchlist_entry', args=[wl.pk]),
                         {'kind': 'keyword', 'value': 'FortiOS'})
        self.assertEqual(wl.entries.count(), 1)
        # Matches the advisory text although no customer of this technician runs FortiOS.
        self.assertEqual(list(watchlists.matching_threats(wl, {self.a.pk})), [self.t2])
        r = self.client.get(reverse('threat_exposure:ti_watchlist', args=[wl.pk]))
        self.assertContains(r, 'CVE-2026-1002')
        self.assertNotContains(r, 'SECRET-B')

    def test_customer_entry_only_for_own_customer_and_private_lists(self):
        wl = Watchlist.objects.create(name='Mine', owner=self.tech)
        self.login(self.tech)
        self.client.post(reverse('threat_exposure:ti_watchlist_entry', args=[wl.pk]),
                         {'kind': 'customer', 'ref': str(self.b.pk)})
        self.assertFalse(wl.entries.exists())
        self.client.post(reverse('threat_exposure:ti_watchlist_entry', args=[wl.pk]),
                         {'kind': 'customer', 'ref': str(self.a.pk)})
        self.assertEqual(list(watchlists.matching_threats(wl, {self.a.pk})), [self.t1])

    def test_other_users_private_list_is_404_and_sharing_needs_install_perm(self):
        other = Watchlist.objects.create(name='Theirs', owner=self.su)
        self.login(self.tech)
        self.assertEqual(self.client.get(reverse('threat_exposure:ti_watchlist', args=[other.pk])).status_code, 404)
        r = self.client.post(reverse('threat_exposure:ti_watchlist_new'), {'name': 'All', 'visibility': 'everyone'})
        self.assertEqual(r.status_code, 403)

    def test_product_entry_and_suggestions(self):
        maker, _ = Manufacturer.objects.get_or_create(normalized_name='microsoft', defaults={'name': 'Microsoft'})
        prod = Product.objects.create(manufacturer=maker, name='Exchange Server TI-UI', normalized_name='exchange server ti-ui')
        AdvisoryMatch.objects.filter(pk=self.m_a.pk).update(product=prod)
        AdvisoryMatch.objects.filter(pk=self.m_b2.pk).update(product=prod)
        rows = watchlists.suggestions({self.a.pk})
        self.assertEqual([r['product_id'] for r in rows], [prod.pk])
        self.assertNotIn('customers', rows[0])
        self.login(self.tech)
        self.client.post(reverse('threat_exposure:ti_watchlist_adopt'), {'product': [str(prod.pk)], 'name': 'Sug'})
        wl = Watchlist.objects.get(name='Sug')
        self.assertEqual(wl.entries.get().product, prod)
        self.assertIn(self.t1, list(watchlists.matching_threats(wl, {self.a.pk})))


class BriefingTests(_TIBase):
    def test_email_and_bell_briefings_scoped(self):
        self.tech.email = 'tech@example.invalid'
        self.tech.save()
        wl = Watchlist.objects.create(name='Fortinet', owner=self.tech)
        WatchlistEntry.objects.create(watchlist=wl, kind='keyword', value='FortiOS')
        BriefingSubscription.objects.create(user=self.tech, watchlist=wl, frequency='immediate', channel='email')
        BriefingSubscription.objects.create(user=self.tech, frequency='daily', channel='bell')
        out = watchlists.run_briefings(lambda m: None)
        self.assertIn('2 sent', out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('CVE-2026-1002', mail.outbox[0].body)
        self.assertNotIn('SECRET-B', mail.outbox[0].body)
        bell = ThreatBriefing.objects.get(channel='bell')
        self.assertIsNone(bell.read_at)
        self.assertEqual([i['key'] for i in bell.items], ['CVE-2026-1001'])   # only threats at the tech's customers
        # Nothing new: nothing sent again.
        self.assertIn('0 sent', watchlists.run_briefings(lambda m: None))
        from core.notifications import _ti_briefings
        self.assertEqual(_ti_briefings(self.tech, {}), 1)
        self.login(self.tech)
        self.assertContains(self.client.get(reverse('threat_exposure:ti_briefings')), 'CVE-2026-1001')
        self.assertEqual(_ti_briefings(self.tech, {}), 0)

    def test_registered_runner_and_idle_when_off(self):
        from threat_exposure import jobs
        self.assertEqual(jobs.TI_RUNNERS['ti_briefings'], 'threat_exposure.watchlists:run_briefings')
        settings_on(intel_watchlists_enabled=False)
        msgs = []
        jobs.run_ti_task('ti_briefings', msgs.append)
        self.assertIn('skipped', msgs[0])


class RecordPanelTests(_TIBase):
    def render(self, src, user, **ctx):
        req = RequestFactory().get('/')
        req.user = user
        return Template('{% load threat_exposure_tags %}' + src).render(Context({'request': req, **ctx}))

    def test_customer_summary_card(self):
        html = self.render('{% threat_intel_summary org %}', self.tech, org=self.a)
        self.assertIn('Threat intelligence', html)
        self.assertEqual(self.render('{% threat_intel_summary org %}', self.tech, org=self.b).strip(), '')
        s = data.customer_summary(self.a)
        self.assertEqual((s['confirmed'], s['exploited'], s['services']), (1, 1, 0))

    def test_asset_and_service_panels(self):
        asset = Asset.objects.create(organization=self.a, name='EXCH01', asset_type='server')
        svc = ExternalService.objects.create(organization=self.a, name='Exchange Server')
        AdvisoryMatch.objects.filter(pk=self.m_a.pk).update(asset=asset, external_service=svc)
        html = self.render('{% threat_intel_record_panel rec %}', self.tech, rec=asset)
        self.assertIn('CVE-2026-1001', html)
        html = self.render("{% threat_intel_record_panel rec 'service' %}", self.tech, rec=svc)
        self.assertIn('CVE-2026-1001', html)
        settings_on(threat_intel_enabled=False)
        self.assertNotIn('CVE-2026-1001', self.render('{% threat_intel_record_panel rec %}', self.tech, rec=asset))

    def test_customer_intel_page_shows_summary_and_timeline(self):
        self.login(self.tech)
        r = self.client.get(reverse('threat_exposure:intel_customer', args=[self.a.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Intelligence timeline')
        self.assertContains(r, 'Why flagged')


class NavigationTests(_TIBase):
    def test_section_gate(self):
        from core import navigation
        self.assertTrue(navigation._check_threat_intel(self.tech, {}))
        settings_on(threat_intel_enabled=False)
        self.assertFalse(navigation._check_threat_intel(self.tech, {}))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TIPageBudgetTests(_TIBase):
    """The Threat Intelligence pages run a fixed number of queries whatever
    the number of threats, matches and customers (pre-aggregated reads)."""
    PAGES = ('ti_overview', 'ti_news', 'ti_explorer', 'ti_dismissals', 'ti_watchlists')
    BUDGET = 45

    def counts(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        out = {}
        paths = [reverse(f'threat_exposure:{n}') for n in self.PAGES]
        paths += [reverse('threat_exposure:ti_threat', args=[self.t1.pk]) + f'?tab={t}'
                  for t in ('overview', 'impact', 'assets', 'timeline', 'sources')]
        # Caches and stamps (navigation decisions, recent page, session
        # activity) live for a fixed time; under a loaded run one can expire
        # between the warm visit and the counted one and add a refill query.
        # A refill happens once per lifetime, a per-row query on every visit,
        # so the lower of two consecutive counts is the steady cost
        # (same method as core.tests.test_page_budgets.warm_count).
        for p in paths:
            self.client.get(p)
            seen = []
            for _ in range(2):
                with CaptureQueriesContext(connection) as ctx:
                    r = self.client.get(p)
                self.assertEqual(r.status_code, 200, p)
                seen.append(len(ctx.captured_queries))
            out[p] = min(seen)
        return out

    def test_independent_of_row_count_and_within_budget(self):
        self.login(self.tech)
        few = self.counts()
        for n, c in few.items():
            self.assertLessEqual(c, self.BUDGET, n)
        for i in range(6):
            t, adv = make_threat(f'CVE-2026-20{i:02d}', kev=bool(i % 2))
            make_match(adv, self.a, key=f'service:{100 + i}:app')
            make_match(adv, self.b, key=f'service:{200 + i}:app')
            make_match(self.adv1, self.a, key=f'asset:{300 + i}', inventory_kind='asset')
        many = self.counts()
        self.assertEqual(many, few)
