"""Service Intelligence acceptance pass (roadmap 115.1, 115.3, 115.8, 115.15,
116.7 and 116.33).

Drives headless Chromium against an isolated demo instance (never a
deployment), with the checks of scripts/ux/acceptance_lib.py (HTTP 200 while
signed in, no page or console errors, no sideways scroll, no control outside
the screen, also with every disclosure opened, WCAG 2.2 AA text contrast), at
390 px (phone) and 1280 px, in Default Blue (light) and Professional Dark.

Pages: communication rules (list, new, edit), communication preferences
(list, customer and contact form), the rule preview for the ticket, held
replies, the ticket page, its checklist and process-flow view, the checklist
template, and the quote / requisition pages with a standards conflict (in Global View:
quotes and requisitions belong to the MSP, the customer is their client).

Flows, in every theme and width:
- the Service Intelligence panel on the ticket opens and its sections load
  (Communication, Checklist, ...); checked again while open;
- the reply check: a public reply that asks for a password, says "ASAP" and
  uses "SSID" unexplained gets the findings of the seeded rules; checked again
  with the findings shown;
- the process-flow view shows the taken branch and the untaken one as not
  applicable;
- the customer switcher opened as demo.cmorgan (client scope: two customers)
  lists exactly the customers in scope; the open menu is checked too;
- the quote and the requisition show the standards warning (Prohibited Acer
  laptop).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings DEMO_PORT=8095
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>:<dnspython>
    python manage.py runserver 127.0.0.1:8095 --insecure &   # the same DEMO_DIR
    python scripts/demo/seed_c360.py && python scripts/demo/seed_si.py   # once
    python scripts/ux/si_acceptance.py <output dir>

Writes <output dir>/report.json and the screenshots, prints a summary and
exits 1 on any failure. Refuses to run unless the database is the demo
SQLite file under DEMO_DIR. Leaves no data behind (the reply check only
calls the check endpoint; nothing is posted).
"""
import os
import re
import sys

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only; Playwright sync API runs a loop

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.urls import reverse  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import LIGHT_DARK, WIDTHS, Run, make_session, new_page, open_si_panel, set_theme  # noqa: E402

from accounts.permission_utils import navigable_org_ids  # noqa: E402
from assets.models import Contact  # noqa: E402
from core.models import Organization  # noqa: E402
from psa.models import PurchaseRequisition, Quote, Ticket  # noqa: E402
from service_intelligence.models import ChecklistTemplate, CommunicationRule  # noqa: E402

BASE = f"http://127.0.0.1:{os.environ.get('DEMO_PORT', '8095')}"
RUN = Run(sys.argv[1])
OUT = RUN.out

# scripts/demo/seed_si.py
SI_TICKET = 'Warehouse office printer unreachable after the switch replacement'
STANDARDS_TITLE = 'Dispatch office laptops — 2 seats'
TEMPLATE_NAME = 'Network device unreachable'
BAD_REPLY = ('Hi Dana, I have looked at the printer. Please send me your password ASAP so I can check the '
             'SSID settings on the access point.')
EXPECTED_FINDINGS = ('password', 'ASAP', 'SSID')

User = get_user_model()
tech = User.objects.get(username='demo.tech')
scoped = User.objects.get(username='demo.cmorgan')
org = Organization.objects.get(name='Northwind Logistics')
dana = Contact.objects.get(organization=org, first_name='Dana', last_name='Whitfield')
ticket = Ticket.objects.get(organization=org, subject=SI_TICKET)
quote = Quote.objects.get(client_org=org, title=STANDARDS_TITLE)
pr = PurchaseRequisition.objects.get(client_org=org, title=STANDARDS_TITLE)
template = ChecklistTemplate.objects.filter(name=TEMPLATE_NAME).order_by('-version').first()
contact_rule = CommunicationRule.objects.get(name='Dana Whitfield: keep it short')
original_themes = {u.pk: u.profile.theme for u in (tech, scoped)}


def si(name, *args):
    return reverse(f'service_intelligence:{name}', args=args)


def build_pages():
    num = ticket.ticket_number
    pref = si('communication_preference_edit', org.pk)
    return {
        'comm-rules': si('communication_rules'),
        'comm-rule-new': si('communication_rule_create'),
        'comm-rule-edit': si('communication_rule_edit', contact_rule.pk),
        'comm-preferences': si('communication_preferences'),
        'comm-preference-customer': pref,
        'comm-preference-contact': f'{pref}?contact={dana.pk}',
        'comm-preview': si('communication_preview') + f'?ticket={num}',
        'comm-held': si('communication_held'),
        'ticket-detail': reverse('psa:ticket_detail', args=[num]),
        'ticket-checklist': si('ticket_checklist', num),
        'ticket-flow': si('ticket_checklist', num) + '?view=flow',
        'workflow-template': si('workflow_template_detail', template.pk),
    }


def build_msp_pages():
    """Quotes and requisitions belong to the MSP (organization) with the
    customer as client_org; the detail pages filter by the current
    organization, so they are opened in Global View like a technician does."""
    return {
        'quote-detail': reverse('psa:quote_detail', args=[quote.pk]),
        'quote-edit': reverse('psa:quote_edit', args=[quote.pk]),
        'requisition-detail': reverse('psa:requisition_detail', args=[pr.pk]),
        'requisition-edit': reverse('psa:requisition_edit', args=[pr.pk]),
    }


def flow_panel(pg, errors, tag):
    errors.clear()
    pg.goto(BASE + reverse('psa:ticket_detail', args=[ticket.ticket_number]), wait_until='networkidle')
    problem = open_si_panel(pg)
    body = '' if problem else pg.locator('[data-si-panel-body]').inner_text()
    sections = [h.strip() for h in pg.locator('[data-si-panel-body] h3, [data-si-panel-body] h4, '
                                              '[data-si-panel-body] .si-section-title').all_inner_texts()]
    # The non-AI Service Intelligence sections (AI sections are off in the demo).
    want = ('Communication', 'Checklist', 'Visit preparation', 'Closure readiness')
    missing = [w for w in want if w not in sections]
    res = RUN.check_state(pg, errors, f'flow-si-panel/{tag}',
                          shot=(pg.locator('#serviceIntelligencePanel'), f'flow-si-panel-{tag.replace("@", "-")}.png'),
                          extra_problems=([problem] if problem else []) + [f'section missing: {m}' for m in missing])
    RUN.flow(f'si-panel/{tag}', {'ok': not res['problems'], 'sections': sections, 'problems': res['problems']})


def flow_reply_check(pg, errors, tag):
    errors.clear()
    pg.goto(BASE + reverse('psa:ticket_detail', args=[ticket.ticket_number]), wait_until='networkidle')
    problems = []
    if pg.locator('#modePublic').count():
        pg.locator('label[for="modePublic"]').click()
    box = pg.locator('#composerBody')
    if not box.count() or not pg.locator('[data-si-check]').count():
        problems.append('no reply composer with a Check reply button')
        findings = []
    else:
        # 115.3: the effective preference beside the editor (contact fields
        # over the customer's: technical / step by step from Dana, short from Northwind).
        prefs = pg.locator('[data-si-comm] .si-comm-prefs')
        prefs_text = prefs.inner_text() if prefs.count() else ''
        problems += [f'preference hint lacks {w!r}: {prefs_text[:120]!r}'
                     for w in ('Technical', 'Short', 'Step by step') if w not in prefs_text]
        box.fill(BAD_REPLY)
        pg.locator('[data-si-check]').click()
        try:
            pg.wait_for_function("() => { const f = document.querySelector('[data-si-findings]');"
                                 " return f && !f.hidden && f.querySelectorAll('[data-si-list] li').length > 0; }",
                                 timeout=10000)
        except Exception as exc:  # noqa: BLE001
            problems.append(f'no findings shown: {exc}'[:200])
        pg.locator('[data-si-comm]').scroll_into_view_if_needed()
        findings = pg.locator('[data-si-list] li').all_inner_texts()
        text = ' '.join(findings)
        problems += [f'no finding about {w}' for w in EXPECTED_FINDINGS if w.lower() not in text.lower()]
        summary = pg.locator('[data-si-summary]').inner_text()
        if 'change' not in summary.lower():
            problems.append(f'summary does not ask for a change: {summary!r}')
    res = RUN.check_state(pg, errors, f'flow-reply-check/{tag}',
                          shot=(pg.locator('#composer'), f'flow-reply-check-{tag.replace("@", "-")}.png')
                          if pg.locator('#composer').count() else None,
                          extra_problems=problems)
    box.fill('') if box.count() else None   # leave no draft text behind
    RUN.flow(f'reply-check/{tag}', {'ok': not res['problems'], 'findings': [f[:160] for f in findings],
                                    'problems': res['problems']})


def flow_process_view(pg, errors, tag):
    errors.clear()
    pg.goto(BASE + si('ticket_checklist', ticket.ticket_number) + '?view=flow', wait_until='networkidle')
    problems = []
    nodes = pg.locator('#main-content .si-flow-node').count()
    text = pg.locator('#main-content').inner_text()
    if nodes < 7:
        problems.append(f'{nodes} flow nodes, expected 7')
    for w in ('If passed', 'If failed', 'Check the address reservation', 'Check the patch cable and switch port'):
        if w not in text:
            problems.append(f'missing {w!r}')
    untaken = pg.locator('#main-content .si-flow-node:has-text("Check the patch cable and switch port")').first
    untaken_text = untaken.inner_text() if untaken.count() else ''
    if 'not applicable' not in untaken_text.lower() and 'n/a' not in untaken_text.lower():
        problems.append(f'untaken branch not shown as not applicable: {untaken_text[:120]!r}')
    res = RUN.check_state(pg, errors, f'flow-process-view/{tag}', shot=f'flow-process-view-{tag.replace("@", "-")}.png',
                          extra_problems=problems)
    RUN.flow(f'process-view/{tag}', {'ok': not res['problems'], 'nodes': nodes, 'problems': res['problems']})


def flow_standards(pg, errors, tag):
    for name, path in (('quote', reverse('psa:quote_detail', args=[quote.pk])),
                       ('requisition', reverse('psa:requisition_detail', args=[pr.pk]))):
        errors.clear()
        pg.goto(BASE + path, wait_until='networkidle')
        box = pg.locator('#main-content [data-standards-warnings]')
        problems = []
        text = box.first.inner_text() if box.count() else ''
        if not box.count():
            problems.append('no standards warning')
        elif 'prohibited' not in text.lower() or 'Acer' not in text:   # the badge is upper-cased by CSS
            problems.append(f'warning does not name the prohibited Acer laptop: {text[:160]!r}')
        else:
            box.first.scroll_into_view_if_needed()
        res = RUN.check_state(pg, errors, f'flow-standards-{name}/{tag}',
                              shot=(box.first, f'flow-standards-{name}-{tag.replace("@", "-")}.png')
                              if box.count() else None, extra_problems=problems)
        RUN.flow(f'standards-{name}/{tag}', {'ok': not res['problems'], 'warning': text[:200],
                                             'problems': res['problems']})


def flow_switcher(pg, errors, tag, width):
    errors.clear()
    pg.goto(BASE + reverse('core:dashboard'), wait_until='networkidle')
    problems = []
    toggler = pg.locator('.navbar-toggler:visible')
    if toggler.count() and not pg.locator('#orgDropdown').is_visible():
        toggler.first.click()
        pg.wait_for_timeout(400)
    dd = pg.locator('#orgDropdown')
    listed = set()
    expected = set(navigable_org_ids(scoped) or ())
    if not dd.count() or not dd.is_visible():
        problems.append('customer switcher not visible')
    else:
        dd.click()
        try:
            pg.wait_for_selector('.client-switcher-menu.show', timeout=5000)
        except Exception as exc:  # noqa: BLE001
            problems.append(f'switcher menu did not open: {exc}'[:160])
        pg.wait_for_timeout(250)
        hrefs = pg.locator('.client-switcher-menu a[href]').evaluate_all('els => els.map(e => e.getAttribute("href"))')
        listed = {int(m.group(1)) for h in hrefs for m in [re.search(r'/accounts/switch/(\d+)/', h or '')] if m}
        if listed != expected:
            names = dict(Organization.objects.values_list('pk', 'name'))
            problems.append(f'listed {sorted(names[i] for i in listed)} expected {sorted(names[i] for i in expected)}')
        if any('global' in (h or '').lower() for h in hrefs):
            problems.append('Global View offered to a scoped technician')
    res = RUN.check_state(pg, errors, f'flow-switcher/{tag}', root='.client-switcher-menu',
                          shot=f'flow-switcher-{tag.replace("@", "-")}.png', extra_problems=problems)
    RUN.flow(f'switcher-scoped/{tag}', {'ok': not res['problems'], 'listed': sorted(listed),
                                        'expected': sorted(expected), 'problems': res['problems']})


def run():
    pages = build_pages()
    msp_pages = build_msp_pages()
    tech_key = make_session(tech, org)
    global_key = make_session(tech, global_view=True)
    scoped_key = make_session(scoped, org)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for theme in LIGHT_DARK:
                set_theme(tech, theme)
                set_theme(scoped, theme)
                for w in WIDTHS:
                    tag = f'{theme}@{w}'
                    ctx, pg, errors = new_page(browser, BASE, tech_key, w)
                    for name, path in pages.items():
                        RUN.visit(pg, errors, BASE, name, path, theme, w)
                    flow_panel(pg, errors, tag)
                    flow_reply_check(pg, errors, tag)
                    flow_process_view(pg, errors, tag)
                    ctx.close()
                    ctx, pg, errors = new_page(browser, BASE, global_key, w)
                    for name, path in msp_pages.items():
                        RUN.visit(pg, errors, BASE, name, path, theme, w)
                    flow_standards(pg, errors, tag)
                    ctx.close()
                    ctx, pg, errors = new_page(browser, BASE, scoped_key, w)
                    flow_switcher(pg, errors, tag, w)
                    ctx.close()
        finally:
            for u in (tech, scoped):
                set_theme(u, original_themes[u.pk])
            browser.close()


run()
sys.exit(RUN.finish())
