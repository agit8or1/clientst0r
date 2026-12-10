"""SLA calendars browser check (roadmap 93.1, 93.2, 93.5, 93.6, 93.9).

Runs against an isolated demo instance (never a deployment) in headless
Chromium: the SLA calendar list and form, a customer's SLA page with the
calendar choice, the contract form's per-priority coverage, the recompute
preview and a ticket page showing the calendar its SLA clock runs on and
where it came from — at 1280 px and 390 px, Default Blue (light) and
Professional Dark, with the checks of scripts/ux/acceptance_lib.py (HTTP 200,
no page or console errors, no sideways scroll, no control off screen, text
contrast).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8133 --insecure &
    SLA_BASE=http://127.0.0.1:8133 python scripts/ux/sla_calendar_acceptance.py <output dir>

Creates two calendars, a coverage row and one ticket on the demo copy if
missing. Writes <output dir>/report.json and screenshots; exits 1 on failure.
"""
import json
import os
import sys
from datetime import date

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import CONTRAST_JS, LAYOUT_JS, LIGHT_DARK, make_session, new_page, set_theme  # noqa: E402

from core.models import Organization  # noqa: E402
from psa import sla, sla_calendar  # noqa: E402
from psa.models import (  # noqa: E402
    Contract, ContractSLACoverage, CustomerSLACalendar, Queue, SLACalendar, Ticket, TicketPriority, TicketStatus,
    TicketType,
)
from resourcing.models import Holiday  # noqa: E402

BASE = os.environ.get('SLA_BASE', 'http://127.0.0.1:8133')
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
User = get_user_model()

admin = User.objects.filter(is_superuser=True, username='demo.tech').first() or \
    User.objects.filter(is_superuser=True).first()
EIGHT_FIVE = {str(d): [['08:00', '17:00']] for d in range(5)}
office, _ = SLACalendar.objects.get_or_create(
    name='Office hours (New York)',
    defaults={'time_zone': 'America/New_York', 'weekly_hours': EIGHT_FIVE, 'is_default': True,
              'description': 'Standard support: weekdays 8 to 5 Eastern'})
always, _ = SLACalendar.objects.get_or_create(
    name='Around the clock', defaults={'time_zone': 'America/New_York', 'always_open': True,
                                       'description': 'Priority 1 coverage'})
Holiday.objects.get_or_create(calendar=office, name='Company founding day',
                              defaults={'date': date(2026, 12, 18)})
customer = Organization.objects.filter(is_active=True, name='Northwind Logistics').first() or \
    Organization.objects.filter(is_active=True).order_by('name').first()
CustomerSLACalendar.objects.update_or_create(organization=customer, defaults={'calendar': office})
contract = Contract.objects.filter(client_org=customer).order_by('-status').first()
top = TicketPriority.objects.order_by('sort_order').first()
if contract is not None and top is not None:
    ContractSLACoverage.objects.update_or_create(contract=contract, priority=top, defaults={'calendar': always})
sla_calendar.clear_cache()
open_status = TicketStatus.objects.filter(is_terminal=False, pauses_sla=False).order_by('sort_order').first()
normal = TicketPriority.objects.order_by('-sort_order').first()
ticket = Ticket.objects.filter(subject='Shared drive slow after hours (SLA calendar check)').first()
if ticket is None:
    ticket = Ticket.objects.create(organization=customer, subject='Shared drive slow after hours (SLA calendar check)',
                                   description='Opened outside working hours.', status=open_status,
                                   priority=normal, created_by=admin, queue=Queue.objects.first(),
                                   ticket_type=TicketType.objects.first())
else:
    sla.apply_due_dates(ticket)
ticket.refresh_from_db()

PAGES = [
    ('calendars', '/psa/settings/sla-calendars/', '[data-sla-calendars]'),
    ('calendar-edit', f'/psa/settings/sla-calendars/{office.pk}/', '[data-sla-calendar-form]'),
    ('customer-sla', f'/accounts/organizations/{customer.pk}/sla/', '[data-sla-calendar-choice]'),
    ('recompute', '/psa/settings/sla-calendars/recompute/', '[data-sla-recompute]'),
    ('ticket', f'/psa/tickets/{ticket.ticket_number}/', '[data-sla-calendar]'),
]
if contract is not None:
    PAGES.append(('contract-form', f'/psa/contracts/{contract.pk}/edit/', '[data-contract-sla-calendar]'))

report = {'ticket': ticket.ticket_number, 'calendar': str(ticket.sla_calendar), 'source': ticket.sla_calendar_source,
          'checks': []}
failures = []
with sync_playwright() as p:
    browser = p.chromium.launch()
    for theme in LIGHT_DARK:
        set_theme(admin, theme)
        key = make_session(admin, global_view=True)
        for width in (1280, 390):
            for name, path, marker in PAGES:
                if path.startswith('/accounts/'):
                    from django.urls import reverse
                    path = reverse('accounts:organization_sla_overrides', args=[customer.pk])
                if name == 'ticket':
                    from django.urls import reverse
                    path = reverse('psa:ticket_detail', args=[ticket.ticket_number])
                if name == 'contract-form':
                    from django.urls import reverse
                    path = reverse('psa:contract_edit', args=[contract.pk])
                ctx, pg, errors = new_page(browser, BASE, key, width)
                resp = pg.goto(BASE + path, wait_until='networkidle')
                status = resp.status if resp else 0
                found = pg.locator(marker).count() > 0
                layout = pg.evaluate(LAYOUT_JS, None)
                contrast = pg.evaluate(CONTRAST_JS, marker)
                shot = os.path.join(OUT, f'{name}-{theme}-{width}.png')
                if name == 'ticket' and found:
                    pg.locator(marker).first.scroll_into_view_if_needed()
                    pg.locator(marker).first.screenshot(path=shot)
                else:
                    pg.screenshot(path=shot, full_page=(width == 1280))
                row = {'page': name, 'theme': theme, 'width': width, 'status': status, 'marker': found,
                       'overflow': layout['overflow'], 'off': layout['off_count'],
                       'contrast_bad': contrast['bad_count'], 'contrast_detail': contrast['bad'][:5],
                       'errors': errors, 'shot': shot}
                ok = (status == 200 and found and layout['overflow'] <= 1 and layout['off_count'] == 0
                      and contrast['bad_count'] == 0 and not errors)
                row['ok'] = ok
                report['checks'].append(row)
                if not ok:
                    failures.append(row)
                ctx.close()
    browser.close()

with open(os.path.join(OUT, 'report.json'), 'w') as fh:
    json.dump(report, fh, indent=1, default=str)
print(f"{len(report['checks']) - len(failures)}/{len(report['checks'])} checks passed; "
      f"ticket {ticket.ticket_number} on {ticket.sla_calendar} ({ticket.sla_calendar_source})")
for f in failures:
    print('FAIL', json.dumps(f, default=str)[:600])
sys.exit(1 if failures else 0)
