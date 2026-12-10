"""Phase 110.4 / 110.5: every dashboard figure is traceable.

For every KPI tile (customer dashboard and Global View) registered in
core/kpi_registry.py, on seeded data and with each viewer's scope applied:

    the tile's number == the records page's rows == the CSV export's rows

and the tile carries its definition (what is counted, which times, which
scope). Tiles whose work list is not proven exact open the records page.
"""
import csv
import io
import re
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core import dashboard_widgets as dw
from core import kpi_registry
from core.tests.test_dashboard_attention import _Base
from psa.tests._base import TEST_MIDDLEWARE

KPI_KEYS = [w.key for w in dw.WIDGETS if w.zone == 'kpi']


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class KpiTraceabilityTests(_Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from accounts.models import RoleTemplate
        from assets.models import Asset
        # The roles whose figures are compared with their CSV may export
        # (reports_export); tech_l2 is the one without it.
        RoleTemplate.objects.filter(seed_key__in=['service_manager', 'tech_l1'],
                                    organization__isnull=True).update(reports_export=True)
        RoleTemplate.objects.filter(seed_key='tech_l2', organization__isnull=True).update(reports_export=False)
        from docs.models import Document
        from psa.models import Contract, Quote
        from vault.models import Password
        a, b = cls.org_a, cls.org_b
        Asset.objects.create(organization=a, name='kpi-fw-a')
        Asset.objects.create(organization=a, name='kpi-sw-a')
        Asset.objects.create(organization=b, name='kpi-fw-b-secret')
        Document.objects.create(organization=a, title='KPI shared guide', is_published=True,
                                is_client_visible=True, body='x')
        Document.objects.create(organization=a, title='KPI internal runbook', is_published=True,
                                is_client_visible=False, body='x')
        Document.objects.create(organization=a, title='KPI template', is_published=True, is_template=True, body='x')
        Document.objects.create(organization=a, title='KPI kb', is_published=True, is_global=True, body='x')
        Document.objects.create(organization=b, title='KPI bravo doc', is_published=True, body='x')
        pw = Password(organization=a, title='KPI router', username='admin')
        pw.set_password('Not-Shown-1!')
        pw.save()
        today = timezone.localdate()
        for i, status in enumerate(('draft', 'sent', 'sent', 'accepted')):
            Quote.objects.create(organization=a, client_org=a, title=f'KPI quote {i}', status=status,
                                 sent_at=timezone.now() if status != 'draft' else None)
        Contract.objects.create(organization=a, client_org=a, name='KPI ending', contract_type='managed_services',
                                status='active', start_date=today - timedelta(days=300),
                                end_date=today + timedelta(days=10))
        Contract.objects.create(organization=a, client_org=a, name='KPI far', contract_type='managed_services',
                                status='active', start_date=today - timedelta(days=300),
                                end_date=today + timedelta(days=900))

    # -- helpers -------------------------------------------------------------
    def figure(self, key):
        r = self.client.get(reverse('core:dashboard_widget', args=[key]))
        if r.status_code == 404:
            return None
        self.assertEqual(r.status_code, 200, key)
        return r.context['w']

    def records_page(self, key):
        r = self.client.get(reverse('core:kpi_records', args=[key]))
        self.assertEqual(r.status_code, 200, key)
        return r

    def csv_rows(self, key):
        r = self.client.get(reverse('core:kpi_records', args=[key]), {'format': 'csv'})
        self.assertEqual(r.status_code, 200, key)
        self.assertEqual(r['Content-Type'].split(';')[0], 'text/csv')
        rows = list(csv.reader(io.StringIO(r.content.decode())))
        return rows[0], rows[1:]

    def check_all(self, expect_some):
        checked = []
        for key in KPI_KEYS:
            w = self.figure(key)
            if w is None:
                continue
            with self.subTest(kpi=key):
                defn = kpi_registry.get(key)
                self.assertIsNotNone(defn)
                page = self.records_page(key)
                total = page.context['total']
                html_rows = len(re.findall(r'data-kpi-row', page.content.decode()))
                header, rows = self.csv_rows(key)
                self.assertEqual(header, [c.label for c in defn.columns])
                self.assertEqual(w['value'], total)
                self.assertEqual(html_rows, total)
                self.assertEqual(len(rows), total)
                # The definition travels with the tile.
                self.assertEqual(w['definition'], defn.definition())
                self.assertTrue(all(w['definition'].values()))
                if not defn.exact_list:
                    self.assertEqual(w['href'], reverse('core:kpi_records', args=[key]))
                checked.append(key)
        for key in expect_some:
            self.assertIn(key, checked)
        return checked

    # -- tests ---------------------------------------------------------------
    def test_every_kpi_widget_has_one_definition(self):
        self.assertEqual(sorted(KPI_KEYS), sorted(kpi_registry.BY_KEY))
        for d in kpi_registry.DEFINITIONS:
            with self.subTest(kpi=d.key):
                self.assertTrue(d.counts and d.timestamps and d.scope and d.columns)

    def test_administrator_customer_dashboard(self):
        self.login(self.root, self.org_a)
        self.check_all(['kpi_tickets', 'kpi_assets', 'kpi_documents', 'kpi_passwords', 'kpi_quotes_open',
                        'kpi_quotes_waiting', 'kpi_contracts_expiring', 'kpi_sla_risk', 'kpi_overdue'])

    def test_dispatcher_customer_dashboard(self):
        self.login(self.dispatcher, self.org_a)
        self.check_all(['kpi_my_open', 'kpi_unassigned', 'kpi_escalated', 'kpi_due_today', 'kpi_approvals'])

    def test_global_view_dispatcher(self):
        self.login(self.dispatcher)
        self.check_all(['g_kpi_open', 'g_kpi_unassigned', 'g_kpi_sla_risk', 'g_kpi_breached'])

    def test_restricted_technician_never_lists_another_customer(self):
        # This technician's client scope is Alpha only (they are kept on it).
        self.login(self.tech)
        checked = self.check_all(['kpi_my_open', 'kpi_tickets'])
        for key in checked:
            _h, rows = self.csv_rows(key)
            self.assertNotIn('Bravo', ' '.join(' '.join(r) for r in rows))

    def test_global_view_administrator(self):
        self.login(self.root)
        self.check_all(['g_kpi_open', 'g_kpi_clients'])

    def test_customer_user_sees_no_internal_documents(self):
        self.login(self.customer, self.org_a)
        self.check_all(['kpi_tickets', 'kpi_documents'])
        _h, rows = self.csv_rows('kpi_documents')
        titles = [r[0] for r in rows]
        self.assertIn('KPI shared guide', titles)
        self.assertNotIn('KPI internal runbook', titles)
        self.assertNotIn('KPI template', titles)
        self.assertNotIn('KPI kb', titles)

    def test_records_page_refuses_a_figure_the_user_may_not_see(self):
        self.login(self.customer, self.org_a)
        r = self.client.get(reverse('core:kpi_records', args=['kpi_my_open']))
        self.assertEqual(r.status_code, 404)
        r = self.client.get(reverse('core:kpi_records', args=['g_kpi_open']))
        self.assertEqual(r.status_code, 404)
        r = self.client.get(reverse('core:kpi_records', args=['no_such_kpi']))
        self.assertEqual(r.status_code, 404)

    def test_tile_shows_definition_popover(self):
        self.login(self.root, self.org_a)
        r = self.client.get(reverse('core:dashboard_widget', args=['kpi_assets']))
        html = r.content.decode()
        self.assertIn('popovertarget="kpi-def-kpi_assets"', html)
        self.assertIn('Download CSV', html)
        self.assertIn(reverse('core:kpi_records', args=['kpi_assets']), html)

    def test_csv_needs_reports_export_for_staff(self):
        self.login(self.tech2, self.org_a)
        w = self.figure('kpi_tickets')
        self.assertEqual(w['csv_url'], '')
        self.assertNotIn('format=csv', self.records_page('kpi_tickets').content.decode())
        r = self.client.get(reverse('core:kpi_records', args=['kpi_tickets']), {'format': 'csv'})
        self.assertEqual(r.status_code, 403)

    def test_csv_neutralises_formulas(self):
        from assets.models import Asset
        Asset.objects.create(organization=self.org_a, name='=HYPERLINK("x")')
        self.login(self.root, self.org_a)
        _h, rows = self.csv_rows('kpi_assets')
        self.assertIn("'=HYPERLINK(\"x\")", [r[0] for r in rows])
