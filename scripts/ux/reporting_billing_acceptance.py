"""Reporting and billing acceptance pass (Batch 3, roadmap 110.4-110.6, 102.10-102.16).

Drives headless Chromium against an isolated demo instance (never a
deployment), with the checks of scripts/ux/acceptance_lib.py (HTTP 200,
no page or console errors, no sideways scroll, WCAG 2.2 AA text contrast),
at 1366 px and 390 px:

- dashboard: a KPI tile's definition popover opens from its (i) button;
- a figure's records page: definition, rows, CSV link; the number of rows
  equals the tile's number;
- Billing → Before posting: review list, stale counts, sync failures,
  reconciliation;
- a draft invoice: review flags, line provenance, changes, approval history;
- Scheduled Reports: failing schedule banner and last results.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8193 --insecure &
    RB_BASE=http://127.0.0.1:8193 python scripts/ux/reporting_billing_acceptance.py docs/images/reporting-billing
"""
import os
import sys

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import make_session, new_page  # noqa: E402

from core.models import Organization  # noqa: E402
from psa.models import Invoice  # noqa: E402

BASE = os.environ.get('RB_BASE', 'http://127.0.0.1:8193')
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
User = get_user_model()
admin = User.objects.get(username='demo.tech')
nw = Organization.objects.get(name='Northwind Logistics')
draft = Invoice.objects.filter(client_org=nw, status='draft', source_contract__name='Northwind managed endpoints').first()

failures = []

NO_SIDEWAYS = '() => document.documentElement.scrollWidth <= window.innerWidth + 1'


def check(page, errors, name):
    if not page.evaluate(NO_SIDEWAYS):
        failures.append(f'{name}: sideways scroll')
    real = [e for e in errors if 'favicon' not in e]
    if real:
        failures.append(f'{name}: {real[:3]}')
    errors.clear()


def shot(page, name, full=True):
    page.screenshot(path=os.path.join(OUT, f'{name}.png'), full_page=full)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for width in (1366, 390):
        tag = 'desktop' if width > 400 else 'phone'
        key = make_session(admin, org=nw)
        ctx, page, errors = new_page(browser, BASE, key, width)

        page.goto(f'{BASE}/core/dashboard/', wait_until='networkidle')
        tile = page.locator('.dash-kpi.has-def').first
        tile.wait_for()
        kpi = tile.get_attribute('data-kpi')
        value = int(tile.locator('.dash-kpi-value').inner_text().strip())
        tile.locator('.dash-kpi-def').click()
        pop = page.locator(f'#kpi-def-{kpi}')
        pop.wait_for(state='visible')
        if 'Counts' not in pop.inner_text():
            failures.append(f'{tag}: popover without definition')
        shot(page, f'kpi-definition-{tag}', full=False)
        check(page, errors, f'dashboard {tag}')

        page.goto(f'{BASE}/core/dashboard/kpi/{kpi}/', wait_until='networkidle')
        rows = page.locator('[data-kpi-row]').count()
        if rows != value:
            failures.append(f'{tag}: tile {value} != records {rows}')
        shot(page, f'kpi-records-{tag}')
        check(page, errors, f'records {tag}')

        ctx.close()
        # Billing pages in the Global View (the invoices belong to the MSP).
        ctx, page, errors = new_page(browser, BASE, make_session(admin, global_view=True), width)
        page.goto(f'{BASE}/psa/billing/integrity/?month=2026-11', wait_until='networkidle')
        for sel in ('#needs-review', '#stale-counts', '#sync-failures', '#reconciliation'):
            if not page.locator(sel).count():
                failures.append(f'{tag}: missing {sel}')
        shot(page, f'before-posting-{tag}')
        check(page, errors, f'before posting {tag}')

        if draft is not None:
            page.goto(f'{BASE}/psa/invoices/{draft.pk}/', wait_until='networkidle')
            for sel in ('#before-posting', '#line-provenance', '#changes-since-last', '#approval-history'):
                if not page.locator(sel).count():
                    failures.append(f'{tag}: invoice missing {sel}')
            page.locator('#before-posting').scroll_into_view_if_needed()
            shot(page, f'invoice-integrity-{tag}')
            check(page, errors, f'invoice {tag}')
        else:
            failures.append('no seeded draft invoice')

        page.goto(f'{BASE}/reports/scheduled/', wait_until='networkidle')
        if not page.locator('[data-failing-count]').count():
            failures.append(f'{tag}: no failing banner')
        shot(page, f'scheduled-reports-{tag}')
        check(page, errors, f'scheduled {tag}')
        ctx.close()
    browser.close()

print('FAILURES:' if failures else 'OK', *failures, sep='\n  ')
sys.exit(1 if failures else 0)
