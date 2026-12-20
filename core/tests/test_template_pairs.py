"""Characterization of the near-duplicate page templates (Phase 153.61).

Each page of a consolidated pair is rendered with representative context
before and after the shared parts moved to includes or a base template, and
the normalised HTML must match the snapshot recorded before the change.

The pages render through a test engine: base.html is a stub that prints every
block it defines (so only the page template is compared, not the layout), and
{% url %} prints its name and arguments (core/tests/_template_stub_tags.py),
so the context can use plain objects. Everything else, includes, filters,
custom tags, forms and autoescaping, runs as in production.

Regenerate only for a deliberate change:
    TEMPLATE_PAIRS_SNAPSHOT_WRITE=1 manage.py test core.tests.test_template_pairs
"""
import datetime
import hashlib
import json
import os
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

from django.conf import settings
from django.contrib.auth.models import User
from django.template import Context, engines
from django.template.engine import Engine
from django.test import RequestFactory, TestCase

from core.tests.test_help_characterization import _Tokens

SNAPSHOT = Path(__file__).with_name('template_pairs_snapshot.json')

BLOCKS = ('title', 'extra_css', 'page_header', 'header_actions', 'breadcrumb_tail', 'content', 'extra_js')
BASE_STUB = '\n'.join('<!--block %s-->{%% block %s %%}{%% endblock %%}' % (b, b) for b in BLOCKS)


class Counted(list):
    """A list that also answers .count() like a queryset."""

    def count(self):  # noqa: D401 — mirrors QuerySet.count
        return len(self)


def _engine():
    django_engine = engines['django'].engine
    return Engine(
        dirs=[str(d) for d in settings.TEMPLATES[0]['DIRS']],
        loaders=[
            ('django.template.loaders.locmem.Loader', {'base.html': BASE_STUB}),
            'django.template.loaders.filesystem.Loader',
            'django.template.loaders.app_directories.Loader',
        ],
        libraries=django_engine.libraries,
        builtins=['core.tests._template_stub_tags'],
        autoescape=True,
    )


def describe(html):
    html = re.sub(r'value="[A-Za-z0-9]{32,}"', 'value="TOKEN"', html)
    # ContentType ids depend on how many models the test database has; they
    # change whenever a model is added anywhere, not when the page changes.
    html = re.sub(r'data-content-type="\d+"', 'data-content-type="CT"', html)
    p = _Tokens()
    p.feed(html)
    p.close()
    return {
        'sha256': hashlib.sha256(json.dumps(p.tokens, ensure_ascii=False).encode()).hexdigest(),
        'tokens': len(p.tokens),
        'headings': p.headings,
        'ids': p.ids,
        'links': p.links,
    }


class TemplatePairsCharacterizationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        # Fixed keys: the pages render them (option values, links), and MariaDB does not
        # restart auto-increment between tests as SQLite does.
        cls.org = Organization.objects.create(pk=1, name='Pairs Org', slug='pairs-org')
        cls.user = User.objects.create_superuser('pairs', 'p@x.com', 'pw', pk=1)

    def setUp(self):
        self.engine = _engine()
        self.request = RequestFactory().get('/x/')
        self.request.user = self.user
        self.request.session = {}

    def _render(self, name, ctx):
        base = {'request': self.request, 'user': self.user, 'csp_nonce': 'NONCE',
                'csrf_token': 'CSRFTOKEN', 'current_organization': self.org,
                'system_settings': NS(custom_company_name='', site_name='Clientst0r')}
        base.update(ctx)
        return self.engine.get_template(name).render(Context(base))

    # ── contexts ──────────────────────────────────────────────────────────
    def _profitability(self, rows):
        return {
            'rows': rows, 'start_date': datetime.date(2026, 1, 1), 'end_date': datetime.date(2026, 3, 31),
            'total_revenue': Decimal('1200.50'), 'total_cost': Decimal('700'), 'total_margin': None,
            'blended_margin_pct': None, 'can_export_reports': True,
            'summary': {'partial': True, 'partial_reasons': ['items without cost'], 'is_complete': False,
                        'unknown_cost_hours': Decimal('2.5'), 'unknown_cost_entries': 3},
        }

    def _profit_rows(self):
        return [
            {'contract_name': 'Managed <Gold>', 'project_name': 'Migration & Move', 'client_name': 'Acme "Co"',
             'hours': Decimal('12.25'), 'revenue': Decimal('1000'), 'cost': Decimal('400'), 'partial': False,
             'margin': Decimal('600'), 'margin_pct': 60},
            {'contract_name': 'Break/fix', 'project_name': 'Rollout', 'client_name': 'Beta',
             'hours': Decimal('3'), 'revenue': Decimal('200.5'), 'cost': Decimal('300'), 'partial': True,
             'partial_reasons': ['no cost rate'], 'margin': None, 'margin_pct': None,
             'unknown_cost_hours': Decimal('1.5')},
        ]

    def _purchase(self, item, lines):
        # A fixed customer, not the database row: its primary key is rendered, and MariaDB assigns a different one
        # than SQLite (the snapshot failed there).
        org = NS(pk=1, id=1, name=self.org.name)
        return {'item': item, 'client_orgs': [org], 'status_choices': [('draft', 'Draft'), ('sent', 'Sent')],
                'line_items': lines, 'selected_org_id': org.pk,
                'vendor_choices': [NS(pk=1, name='Vend <A>', contact_email='v@x', contact_phone='1',
                                      billing_address='Street', default_lead_time_days=5)]}

    def _purchase_item(self):
        return NS(pk=9, po_number='PO-1', pr_number='PR-1', subtotal='10.00', tax_amount='1.00',
                  shipping_cost='2.00', total='13.00', status='draft', vendor_id=1, notes='n <b>',
                  description='d', ship_to_address='addr', client_org_id=1)  # the fixed customer of _purchase

    def _purchase_lines(self):
        return [NS(description='Cable <cat6>', sku='C6', distributor_provider='pax8', quantity=2,
                   unit_price='3.00', line_total='6.00'),
                NS(description='Switch', sku='', distributor_provider='', quantity=1,
                   unit_price='4.00', line_total='4.00')]

    def _images(self):
        return Counted([NS(id=4, original_filename='front "panel".png', file_size=2048),
                        NS(id=5, original_filename='back.jpg', file_size=10)])

    def _wans(self):
        return [NS(id=3, name='Fibre <1>', is_primary=True, get_wan_type_display='Fibre', isp_name='ISP',
                   bandwidth_download_mbps=500, bandwidth_upload_mbps=100, status='active',
                   get_status_display='Active', monitoring_enabled=True),
                NS(id=4, name='LTE', is_primary=False, get_wan_type_display='Cellular', isp_name='Mob',
                   bandwidth_download_mbps=None, bandwidth_upload_mbps=None, status='planned',
                   get_status_display='Planned', monitoring_enabled=False)]

    def _cases(self):
        from assets.forms import QuickPCForm, QuickServerForm
        from assets.models import Asset
        from locations.forms import LocationForm
        from monitoring.models import Rack
        from processes.forms import ProcessForm, ProcessStageFormSet
        asset = Asset.objects.create(pk=1, organization=self.org, name='Srv <1>', asset_type='server')
        rack = Rack.objects.create(pk=1, organization=self.org, name='Rack A')
        location = NS(id=7, pk=7, name='HQ', wan_connections=NS(all=self._wans()))
        loc_form = LocationForm(organization=self.org, user=self.user)
        cases = {}
        for page in ('contract', 'project'):
            tpl = 'reports/psa_profitability_by_%s.html' % page
            cases[page + ':rows'] = (tpl, self._profitability(self._profit_rows()))
            cases[page + ':empty'] = (tpl, self._profitability([]))
        for page, form in (('quick_pc', QuickPCForm), ('quick_server', QuickServerForm)):
            tpl = 'assets/%s_form.html' % page
            cases[page + ':new'] = (tpl, {'form': form(organization=self.org)})
            cases[page + ':errors'] = (tpl, {'form': form({'name': ''}, organization=self.org)})
        for page in ('po', 'requisition'):
            tpl = 'psa/%s_form.html' % page
            cases[page + ':new'] = (tpl, self._purchase(None, []))
            cases[page + ':edit'] = (tpl, self._purchase(self._purchase_item(), self._purchase_lines()))
        cases['process:new'] = ('processes/process_form.html', {
            'form': ProcessForm(), 'action': 'Create',
            'formset': ProcessStageFormSet(form_kwargs={'user': self.user})})
        cases['global_process:new'] = ('processes/global_process_form.html', {
            'form': ProcessForm(), 'action': 'Create',
            'formset': ProcessStageFormSet(form_kwargs={'user': self.user})})
        cases['asset_detail:images'] = ('assets/asset_detail.html', {
            'asset': asset, 'asset_images': self._images(), 'can_upload_files': True, 'can_delete_files': True})
        cases['asset_detail:none'] = ('assets/asset_detail.html', {
            'asset': asset, 'asset_images': Counted(), 'can_upload_files': False, 'can_delete_files': False})
        cases['rack_detail:images'] = ('monitoring/rack_detail.html', {
            'rack': rack, 'rack_images': self._images(), 'can_upload_files': True, 'can_delete_files': True})
        cases['rack_detail:none'] = ('monitoring/rack_detail.html', {
            'rack': rack, 'rack_images': Counted(), 'can_upload_files': True, 'can_delete_files': False})
        cases['location_detail:wan'] = ('locations/location_detail.html', {
            'location': location, 'wan_connections': self._wans()})
        cases['location_detail:nowan'] = ('locations/location_detail.html', {
            'location': location, 'wan_connections': []})
        cases['location_form:edit'] = ('locations/location_form.html', {
            'location': location, 'form': loc_form, 'is_create': False})
        cases['location_form:edit_nowan'] = ('locations/location_form.html', {
            'location': NS(id=7, pk=7, name='HQ', wan_connections=NS(all=[])), 'form': loc_form,
            'is_create': False})
        cases['location_form:create'] = ('locations/location_form.html', {'form': loc_form, 'is_create': True})
        return cases

    def test_pages_match_the_recorded_snapshot(self):
        current = {name: describe(self._render(tpl, ctx)) for name, (tpl, ctx) in self._cases().items()}
        if os.environ.get('TEMPLATE_PAIRS_SNAPSHOT_WRITE'):
            SNAPSHOT.write_text(json.dumps(current, indent=1, ensure_ascii=False) + '\n')
        expected = json.loads(SNAPSHOT.read_text())
        self.assertEqual(sorted(current), sorted(expected))
        for name, want in expected.items():
            got = current[name]
            for key in ('headings', 'ids', 'links', 'tokens'):
                self.assertEqual(got[key], want[key], (name, key))
            self.assertEqual(got['sha256'], want['sha256'], name)

    def test_rendering_is_deterministic(self):
        tpl, ctx = 'assets/asset_detail.html', {'asset_images': self._images(), 'can_upload_files': True}
        from assets.models import Asset
        ctx['asset'] = Asset.objects.create(organization=self.org, name='Det', asset_type='server')
        self.assertEqual(describe(self._render(tpl, ctx)), describe(self._render(tpl, ctx)))
