"""Needs attention acceptance pass (Batch 2, roadmap 113.14).

Drives the dashboard's Needs attention panel in headless Chromium against an
isolated demo instance (never a deployment), with the checks of
scripts/ux/acceptance_lib.py (HTTP 200 while signed in, no page or console
errors, no sideways scroll, no control off screen, WCAG 2.2 AA text contrast)
in Default Blue (light) and Professional Dark, and these flows:

- first screen at 1366x768, 100% zoom: the customer / client scope, the action
  counts and at least five ticket rows (or every row when fewer) are inside
  the window without scrolling the page — for an administrator (Global View,
  All), a dispatcher (Team), a technician whose client scope is one customer
  (Mine) and the selected-customer dashboard;
- phone (390 px): rows stacked, each with its reason and owner visible;
- keyboard: Tab reaches the list, Down / Up / End / Home move the selection,
  P opens the preview, Esc closes it and the focus is back on the same row,
  Enter opens the ticket;
- preview round trip: with Team chosen, a row selected and the page and panel
  scrolled, opening and closing the preview — and opening the ticket and
  coming back — keeps the scope (URL), the selected row and the scroll
  positions;
- "View all" lists exactly the panel's total;
- a customer (portal) user gets no panel and no preview.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8131 --insecure &   # the same DEMO_DIR
    ATTN_BASE=http://127.0.0.1:8131 python scripts/ux/attention_acceptance.py <output dir>

Creates two users on the demo copy if missing (attn.dispatcher with the
Service Manager role, attn.tech with the L1 role scoped to one customer) and
nothing else. Writes <output dir>/report.json and the screenshots, prints a
summary and exits 1 on any failure.
"""
import os
import sys

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only; Playwright sync API runs a loop

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import LIGHT_DARK, Run, make_session, set_theme  # noqa: E402

from accounts.models import Membership, Role, RoleTemplate  # noqa: E402
from core.models import Organization  # noqa: E402
from psa.my_work import open_q  # noqa: E402
from psa.models import Ticket  # noqa: E402

BASE = os.environ.get('ATTN_BASE', 'http://127.0.0.1:8131')
OUT = sys.argv[1]
User = get_user_model()
NORTHWIND = Organization.objects.get(name='Northwind Logistics')


def role(seed):
    return RoleTemplate.objects.get(seed_key=seed, organization__isnull=True)


def staff_user(name, seed, scope_orgs=None):
    from accounts.models import UserProfile, UserType
    u, _ = User.objects.get_or_create(username=name, defaults={'email': f'{name}@example.test',
                                                               'first_name': name.split('.')[-1].title()})
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.user_type = UserType.STAFF
    p.global_role_template = role(seed)
    if scope_orgs:
        p.client_scope = 'selected'
    p.save()
    if scope_orgs:
        p.scope_organizations.set(scope_orgs)
    for org in Organization.objects.filter(is_active=True):
        Membership.objects.get_or_create(user=u, organization=org,
                                         defaults={'role': Role.EDITOR, 'role_template': role(seed)})
    return User.objects.get(pk=u.pk)


admin = User.objects.get(username='demo.tech')
dispatcher = staff_user('attn.dispatcher', 'service_manager')
tech = staff_user('attn.tech', 'tech_l1', [NORTHWIND])
# The restricted technician needs work of their own: the Northwind tickets
# nobody owns are given to them on this demo copy (first run only).
if not Ticket.objects.filter(open_q(), assigned_to=tech).exists():
    for t in Ticket.objects.filter(open_q(), organization=NORTHWIND, assigned_to__isnull=True)[:3]:
        Ticket.objects.filter(pk=t.pk).update(assigned_to=tech)
portal = (User.objects.filter(memberships__organization=NORTHWIND, profile__user_type='org_user',
                              is_superuser=False).exclude(username__startswith='demo.tech').first())

run = Run(OUT)

FIRST_SCREEN_JS = r"""
() => {
  const a = document.querySelector('.dash-w[data-key$="attention"]');
  if (!a) return {panel: false};
  const inView = el => { if (!el) return false; const b = el.getBoundingClientRect();
    return b.width > 0 && b.height > 0 && b.top >= 0 && b.bottom <= innerHeight && b.left >= 0 && b.right <= innerWidth; };
  const rows = [...a.querySelectorAll('[data-att-row]')];
  return {panel: true, scrollY: scrollY, scope: inView(a.querySelector('.att-scope')),
          counts: inView(a.querySelector('.att-counts')) || !a.querySelector('[data-att-row]'),
          rows: rows.length, rowsVisible: rows.filter(inView).length,
          total: parseInt((a.querySelector('.att-all-n') || {}).textContent || '0', 10),
          empty: !!a.querySelector('.att-empty')};
}
"""

STACK_JS = r"""
() => {
  const rows = [...document.querySelectorAll('[data-att-row]')].slice(0, 5);
  return rows.map(r => { const reason = r.querySelector('.att-c-action'), owner = r.querySelector('.att-c-owner'),
      tk = r.querySelector('.att-c-ticket');
    const rb = reason.getBoundingClientRect(), ob = owner.getBoundingClientRect(), tb = tk.getBoundingClientRect();
    return {reason: rb.width > 20 && rb.height > 0 && rb.right <= innerWidth, owner: ob.width > 10 && ob.height > 0 && ob.right <= innerWidth,
            stacked: tb.top >= rb.bottom - 1 && ob.top >= tb.bottom - 1, ownerText: owner.innerText.trim()}; });
}
"""


def page_for(browser, user, org=None, width=1366, height=768):
    key = make_session(user, org, global_view=org is None)
    ctx = browser.new_context(viewport={'width': width, 'height': height})
    ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
    pg = ctx.new_page()
    errors = []
    pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
    pg.on('console', lambda m: errors.append(f'console {m.type}: {m.text}') if m.type == 'error' else None)
    return ctx, pg, errors


def wait_panel(pg):
    pg.wait_for_selector('.dash-w[data-key$="attention"] [data-att]', timeout=20000)
    pg.wait_for_timeout(300)


def first_screen(browser, tag, user, org=None, query=''):
    for theme in LIGHT_DARK:
        set_theme(user, theme)
        ctx, pg, errors = page_for(browser, user, org)
        run.visit(pg, errors, BASE, f'dashboard-{tag}', '/core/dashboard/' + query, theme, 1366)
        wait_panel(pg)
        fs = pg.evaluate(FIRST_SCREEN_JS)
        need = min(5, fs.get('rows', 0))
        ok = (fs.get('panel') and fs['scrollY'] == 0 and fs['scope'] and fs['counts']
              and fs['rowsVisible'] >= need and (fs['rows'] > 0 or fs['empty']))
        run.check_state(pg, errors, f'dashboard-{tag}-loaded/{theme}@1366',
                        root='.dash-w[data-key$="attention"]', shot=f'first-screen-{tag}-{theme}-1366x768.png')
        run.flow(f'first-screen-{tag}-{theme}', dict(fs, ok=bool(ok), need=need))
        ctx.close()


def phone(browser, tag, user, org=None):
    for theme in LIGHT_DARK:
        set_theme(user, theme)
        ctx, pg, errors = page_for(browser, user, org, 390, 844)
        run.visit(pg, errors, BASE, f'phone-{tag}', '/core/dashboard/', theme, 390, shot=False)
        wait_panel(pg)
        pg.locator('.dash-w[data-key$="attention"]').scroll_into_view_if_needed()
        rows = pg.evaluate(STACK_JS)
        ok = bool(rows) and all(r['reason'] and r['owner'] and r['stacked'] for r in rows)
        run.check_state(pg, errors, f'phone-{tag}-panel/{theme}@390', root='.dash-w[data-key$="attention"]',
                        shot=(pg.locator('.dash-w[data-key$="attention"]'), f'phone-{tag}-{theme}-390.png'))
        run.flow(f'phone-stacked-{tag}-{theme}', {'ok': ok, 'rows': rows})
        ctx.close()


def active_ticket(pg):
    return pg.evaluate("() => { const a = document.activeElement; return a && a.matches('[data-att-row]') ? a.dataset.ticket : null; }")


def keyboard_and_round_trip(browser):
    set_theme(admin, 'default')
    ctx, pg, errors = page_for(browser, admin, None, 1366, 768)
    pg.goto(BASE + '/core/dashboard/', wait_until='networkidle')
    wait_panel(pg)
    tickets = pg.eval_on_selector_all('[data-att-row]', 'els => els.map(e => e.dataset.ticket)')
    res = {'rows': len(tickets)}
    # Tab into the list (one tab stop for the whole list).
    reached = None
    for _ in range(80):
        pg.keyboard.press('Tab')
        reached = active_ticket(pg)
        if reached:
            break
    res['tab_reaches_first'] = reached == tickets[0]
    pg.keyboard.press('ArrowDown')
    pg.keyboard.press('ArrowDown')
    res['down_down'] = active_ticket(pg) == tickets[min(2, len(tickets) - 1)]
    pg.keyboard.press('End')
    res['end'] = active_ticket(pg) == tickets[-1]
    pg.keyboard.press('Home')
    res['home'] = active_ticket(pg) == tickets[0]
    pg.keyboard.press('ArrowDown')
    sel = active_ticket(pg)
    pg.keyboard.press('p')
    pg.wait_for_selector('#att-preview:not([hidden]) #att-pv-title', timeout=10000)
    res['preview_title'] = pg.inner_text('#att-pv-title')
    res['focus_in_preview'] = pg.evaluate("() => !!document.activeElement.closest('#att-preview')")
    run.check_state(pg, errors, 'preview/default@1366', root='#att-preview', shot='preview-default-1366x768.png')
    pg.keyboard.press('Escape')
    pg.wait_for_timeout(200)
    res['esc_returns_focus'] = active_ticket(pg) == sel
    res['panel_still_open'] = pg.is_visible('.dash-w[data-key$="attention"]')
    with pg.expect_navigation():
        pg.keyboard.press('Enter')
    res['enter_opens_ticket'] = pg.url.rstrip('/').endswith('/psa/t/' + sel)
    res['ok'] = all(res[k] for k in ('tab_reaches_first', 'down_down', 'end', 'home', 'focus_in_preview',
                                      'esc_returns_focus', 'panel_still_open', 'enter_opens_ticket'))
    run.flow('keyboard', res)
    ctx.close()

    # Scope, selection and scroll across a preview and a ticket round trip.
    ctx, pg, errors = page_for(browser, admin, None, 1366, 768)
    pg.goto(BASE + '/core/dashboard/', wait_until='networkidle')
    wait_panel(pg)
    pg.click('[data-att-scope-link="team"]')
    pg.wait_for_function("() => document.querySelector('[data-att]') && document.querySelector('[data-att]').dataset.attScope === 'team'")
    pg.wait_for_load_state('networkidle')
    pg.wait_for_timeout(500)   # every lazy panel in: the page height is final
    rt = {'url_has_scope': 'ascope=team' in pg.url}
    rows = pg.eval_on_selector_all('[data-att-row]', 'els => els.map(e => e.dataset.ticket)')
    target = rows[min(3, len(rows) - 1)]
    pg.focus(f'[data-att-row][data-ticket="{target}"]')
    pg.evaluate("() => { const b = document.querySelector('.dash-w[data-key$=\"attention\"] .dash-w-body'); b.scrollTop = 40; window.scrollTo(0, 120); }")
    pg.wait_for_timeout(400)
    before = pg.evaluate("() => ({y: scrollY, p: document.querySelector('.dash-w[data-key$=\"attention\"] .dash-w-body').scrollTop})")
    pg.keyboard.press('p')
    pg.wait_for_selector('#att-preview:not([hidden]) #att-pv-title', timeout=10000)
    pg.keyboard.press('Escape')
    pg.wait_for_timeout(200)
    after = pg.evaluate("() => ({y: scrollY, p: document.querySelector('.dash-w[data-key$=\"attention\"] .dash-w-body').scrollTop})")
    rt.update(preview_keeps_selection=active_ticket(pg) == target, preview_keeps_scroll=after == before,
              preview_keeps_scope='ascope=team' in pg.url, before=before, after=after)
    with pg.expect_navigation():
        pg.keyboard.press('Enter')
    pg.go_back(wait_until='networkidle')
    wait_panel(pg)
    pg.wait_for_timeout(400)
    back = pg.evaluate("() => ({y: scrollY, p: document.querySelector('.dash-w[data-key$=\"attention\"] .dash-w-body').scrollTop, scope: document.querySelector('[data-att]').dataset.attScope, sel: (document.querySelector('[data-att-row][aria-current=\"true\"]') || {dataset: {}}).dataset.ticket})")
    rt.update(back=back, back_keeps_scope=back['scope'] == 'team' and 'ascope=team' in pg.url,
              back_keeps_selection=back['sel'] == target,
              back_keeps_scroll=abs(back['y'] - before['y']) <= 2 and abs(back['p'] - before['p']) <= 2)
    rt['ok'] = all(rt[k] for k in ('url_has_scope', 'preview_keeps_selection', 'preview_keeps_scroll',
                                    'preview_keeps_scope', 'back_keeps_scope', 'back_keeps_selection',
                                    'back_keeps_scroll'))
    run.flow('preview-round-trip', rt)

    # View all lists exactly the panel's total.
    pg.goto(BASE + '/core/dashboard/', wait_until='networkidle')
    wait_panel(pg)
    total = int(pg.inner_text('.att-all-n'))
    pg.click('.att-all')
    pg.wait_for_load_state('networkidle')
    listed = pg.locator('table tbody tr[data-ticket]').count()
    run.flow('view-all-count', {'ok': listed == total, 'panel': total, 'list': listed, 'url': pg.url})
    ctx.close()


def portal_user(browser):
    if portal is None:
        run.flow('portal', {'ok': False, 'why': 'no customer user on the demo'})
        return
    ctx, pg, errors = page_for(browser, portal, NORTHWIND)
    pg.goto(BASE + '/core/dashboard/', wait_until='networkidle')
    has_panel = pg.locator('.dash-w[data-key$="attention"]').count()
    t = Ticket.objects.filter(organization=NORTHWIND).first()
    # Refused: 404, or the portal's redirect away from /psa/ — never the fragment.
    r = pg.request.get(BASE + f'/psa/t/{t.ticket_number}/preview/', max_redirects=0)
    leaked = r.status == 200 and 'data-att-preview' in r.text()
    run.flow('portal', {'ok': has_panel == 0 and r.status in (302, 403, 404) and not leaked,
                        'panel': has_panel, 'preview_status': r.status,
                        'location': r.headers.get('location', ''), 'user': portal.username})
    ctx.close()


with sync_playwright() as p:
    browser = p.chromium.launch()
    first_screen(browser, 'admin-global', admin)
    first_screen(browser, 'dispatcher-team', dispatcher)
    first_screen(browser, 'restricted-tech-mine', tech)
    first_screen(browser, 'admin-customer', admin, NORTHWIND)
    phone(browser, 'admin-global', admin)
    phone(browser, 'restricted-tech', tech)
    keyboard_and_round_trip(browser)
    portal_user(browser)
    browser.close()
set_theme(admin, 'default')
sys.exit(run.finish())
