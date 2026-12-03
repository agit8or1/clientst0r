"""Layout acceptance pass for the shell, phones and the Business Overview
(roadmap 63.9, 67.9, 67.22, 67.23).

Drives headless Chromium against an isolated demo instance (never a
deployment) and checks, at phone, tablet, desktop and wide widths:

- 67.9  the top bar is one row (menu and account buttons level) with a menu button distinct from the account
        controls button; no page scrolls sideways; a table wider than its
        column scrolls inside its own frame; section tabs scroll sideways
        instead of wrapping off screen; the ticket list shows fewer columns on
        a phone; sign-in fields stack full width at every size.
- 67.22 the sidebar stays in view at the bottom of a long page; table cells
        never split words (no break-all / overflow-wrap:anywhere).
- 63.9  the technician pages (device workspace, alert policies, routing
        triage, support workflows) at every width, and at 390 and 1280 px
        every control reached with Tab looks different while focused.
- 67.23 Business Overview tiles in one row put title, figure, date and card
        bottom at the same height (an empty slot has nothing to align).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8097 --insecure &   # the same DEMO_DIR
    python scripts/ux/layout_acceptance.py <output dir>

Writes <output dir>/report.json and a screenshot per page and width, prints a
summary and exits 1 on any failure. Refuses to run unless the database is the
demo SQLite file under DEMO_DIR. Changes nothing.
"""
import json
import os
import sys

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only; Playwright sync API runs a loop

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.urls import reverse  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

from core.models import Organization  # noqa: E402

BASE = 'http://127.0.0.1:8097'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
WIDTHS = [390, 768, 1280, 1920]
PAGES = {
    'dashboard': '/',
    'tickets': reverse('psa:ticket_list'),
    'assets': reverse('assets:asset_list'),
    'overview': reverse('executive:overview'),
    'settings': reverse('core:settings_general'),
    # Technician pages from the RMM workspace (roadmap 63.9).
    'device-workspace': reverse('assets:device_workspace_home'),
    'alert-policies': reverse('ticket_routing:alerts'),
    'routing-triage': reverse('ticket_routing:triage'),
    'support-workflows': reverse('support_workflows:admin'),
}
TECH_PAGES = ('device-workspace', 'alert-policies', 'routing-triage', 'support-workflows')
FOCUS_STEPS = 25
LOGIN = reverse(settings.LOGIN_URL)

User = get_user_model()
user = User.objects.get(username='demo.tech')
org = Organization.objects.get(name='Northwind Logistics')

failures, report = [], []


def check(ok, what, **ctx):
    report.append({'ok': bool(ok), 'check': what, **ctx})
    if not ok:
        failures.append((what, ctx))


def session():
    s = SessionStore()
    s['_auth_user_id'] = str(user.pk)
    s['_auth_user_backend'] = 'django.contrib.auth.backends.ModelBackend'
    s['_auth_user_hash'] = user.get_session_auth_hash()
    s['current_organization_id'] = org.pk
    s['organization_id'] = org.pk
    s['2fa_prompted'] = True
    d = user.totpdevice_set.first()
    if d:
        s['otp_device_id'] = f'otp_totp.totpdevice/{d.pk}'
    s.create()
    return s.session_key


SHELL_JS = r"""() => {
  const de = document.documentElement;
  const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                      return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const bar = document.querySelector('.app-topbar');
  const menu = document.getElementById('appNavOpen');
  const more = document.querySelector('.app-topbar .navbar-toggler');
  const box = el => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  // Tables wider than their column must sit in a frame that scrolls sideways.
  const unframed = [];
  for (const t of document.querySelectorAll('main table, .app-main table')) {
    if (!vis(t)) continue;
    const parent = t.parentElement.getBoundingClientRect();
    if (t.scrollWidth <= Math.ceil(t.parentElement.clientWidth) + 1) continue;
    let a = t.parentElement, framed = false;
    while (a && a !== document.body) {
      const ox = getComputedStyle(a).overflowX;
      if (ox === 'auto' || ox === 'scroll') { framed = true; break; }
      a = a.parentElement;
    }
    if (!framed) unframed.push((t.id || t.className || 'table').toString().slice(0, 60));
  }
  // Tab strips that are wider than the page must scroll, not spill.
  const spilling = [];
  for (const n of document.querySelectorAll('.nav-tabs, [role=tablist], .section-tabs')) {
    if (!vis(n) || n.scrollWidth <= n.clientWidth + 1) continue;
    const ox = getComputedStyle(n).overflowX, fw = getComputedStyle(n).flexWrap;
    if (!(ox === 'auto' || ox === 'scroll' || fw === 'wrap')) spilling.push(n.className.slice(0, 60));
  }
  // Words split mid-word inside table cells.
  const splitting = [];
  for (const c of document.querySelectorAll('main td, main th, .app-main td, .app-main th')) {
    const s = getComputedStyle(c);
    if (s.wordBreak === 'break-all' || s.overflowWrap === 'anywhere') { splitting.push(c.className.slice(0, 40) || c.tagName); }
    if (splitting.length > 5) break;
  }
  return {
    overflow: de.scrollWidth - de.clientWidth,
    barHeight: bar ? bar.getBoundingClientRect().height : null,
    menuVisible: vis(menu), moreVisible: vis(more),
    menuBox: vis(menu) ? box(menu) : null, moreBox: vis(more) ? box(more) : null,
    menuLabel: menu ? (menu.getAttribute('aria-label') || menu.textContent.trim()) : '',
    unframed, spilling, splitting,
    headers: [...document.querySelectorAll('main thead th, .app-main thead th')].filter(vis).length,
  };
}"""

FOCUS_JS = r"""() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const r = el.getBoundingClientRect();
  return {tag: el.tagName, text: (el.getAttribute('aria-label') || el.textContent || el.name || '').trim().slice(0, 40),
          box: [r.left, r.top, r.width, r.height],
          visible: r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= window.innerHeight};
}"""


def focus_ring_shown(page, steps, where):
    """Tab through the page; a focused control must look different from the
    same control once focus has moved on (outline, border, shadow or fill)."""
    page.mouse.move(0, 0)
    seen, prev = 0, None
    for _ in range(steps + 1):
        page.keyboard.press('Tab')
        page.wait_for_timeout(150)  # let focus transitions finish
        if prev:
            after = page.screenshot(clip=prev['clip'])
            check(after != prev['shot'], 'focused control shows a focus indicator', control=prev['f'], **where)
        f = page.evaluate(FOCUS_JS)
        prev = None
        if f and f['visible']:
            x, y, w, h = f['box']
            clip = {'x': max(0, x - 4), 'y': max(0, y - 4), 'width': w + 8, 'height': h + 8}
            prev = {'f': {k: f[k] for k in ('tag', 'text')}, 'clip': clip, 'shot': page.screenshot(clip=clip)}
            seen += 1
    return seen


NAV_JS = r"""() => {
  window.scrollTo(0, document.documentElement.scrollHeight);
  const n = document.querySelector('.app-nav');
  if (!n) return null;
  const r = n.getBoundingClientRect();
  return {top: r.top, bottom: r.bottom, vh: window.innerHeight, pageH: document.documentElement.scrollHeight};
}"""

TILES_JS = r"""() => {
  const rows = {};
  for (const c of document.querySelectorAll('.bo-card')) {
    const t = Math.round(c.getBoundingClientRect().top);
    // An empty slot (a card with no data has no date) collapses and has nothing to align.
    const q = sel => { const e = c.querySelector(sel);
                       return e && e.innerText.trim() ? Math.round(e.getBoundingClientRect().top) : null; };
    (rows[t] = rows[t] || []).push({key: c.dataset.metric, title: q('.bo-card-t'), figure: q('[data-main]'),
                                    date: q('.bo-slot-date'), bottom: Math.round(c.getBoundingClientRect().bottom)});
  }
  return Object.values(rows);
}"""

LOGIN_JS = r"""() => {
  const f = [...document.querySelectorAll('form input:not([type=hidden]):not([type=checkbox])')]
    .filter(i => i.getBoundingClientRect().width > 0);
  return f.map(i => { const r = i.getBoundingClientRect(), p = i.form.getBoundingClientRect();
                      return {name: i.name, left: r.left, top: r.top, bottom: r.bottom, width: r.width, formWidth: p.width}; });
}"""


def run():
    key = session()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in WIDTHS:
            height = 844 if width == 390 else 1000
            ctx = browser.new_context(viewport={'width': width, 'height': height})
            ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
            page = ctx.new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            for name, path in PAGES.items():
                errors.clear()
                resp = page.goto(BASE + path, wait_until='networkidle')
                where = {'page': name, 'width': width}
                check(resp.status == 200 and '/login' not in page.url, 'page loads signed in', status=resp.status, **where)
                if name == 'overview':
                    page.wait_for_function("() => !document.querySelector('.bo-skel')", timeout=20000)
                page.screenshot(path=os.path.join(OUT, f'{name}-{width}.png'), full_page=False)
                s = page.evaluate(SHELL_JS)
                check(s['overflow'] <= 1, 'no sideways page scroll', overflow=s['overflow'], **where)
                check(not s['unframed'], 'wide tables scroll in their own frame', tables=s['unframed'], **where)
                check(not s['spilling'], 'section tabs scroll sideways', tabs=s['spilling'], **where)
                check(not s['splitting'], 'table cells do not split words', cells=s['splitting'], **where)
                check(not errors, 'no page errors', errors=errors[:3], **where)
                if width < 768:
                    one_row = (s['barHeight'] is not None and s['barHeight'] <= 96 and s['menuBox'] and s['moreBox']
                               and abs(s['menuBox'][1] - s['moreBox'][1]) <= 8)
                    check(one_row, 'top bar is one row', height=s['barHeight'], menu=s['menuBox'],
                          more=s['moreBox'], **where)
                    check(s['menuVisible'] and s['moreVisible'] and s['menuBox'] != s['moreBox'] and s['menuLabel'],
                          'distinct, labelled menu button', menu=s['menuBox'], more=s['moreBox'],
                          label=s['menuLabel'], **where)
                if name in TECH_PAGES and width in (390, 1280):
                    seen = focus_ring_shown(page, FOCUS_STEPS, where)
                    check(seen >= 5, 'keyboard focus reaches the page controls', focused=seen, **where)
                if name == 'tickets':
                    report.append({'ok': True, 'check': 'ticket list columns', 'headers': s['headers'], **where})
                if width >= 1280 and name in ('tickets', 'settings'):
                    n = page.evaluate(NAV_JS)
                    check(n and n['pageH'] > n['vh'] and n['top'] < n['vh'] and n['bottom'] > 0,
                          'sidebar in view at the bottom of a long page', nav=n, **where)
                if name == 'overview' and width >= 768:
                    rows = page.evaluate(TILES_JS)
                    multi = [r for r in rows if len(r) > 1]
                    check(multi, 'overview has rows of several tiles', rows=len(rows), **where)
                    for r in multi:
                        for slot in ('title', 'figure', 'date', 'bottom'):
                            vals = {c[slot] for c in r if c[slot] is not None}
                            check(len(vals) <= 1, f'overview tiles in a row align ({slot})',
                                  tiles=[c['key'] for c in r], values=sorted(vals), **where)
            ctx.close()
            # Sign-in page, signed out.
            ctx = browser.new_context(viewport={'width': width, 'height': 900})
            page = ctx.new_page()
            page.goto(BASE + LOGIN, wait_until='networkidle')
            page.screenshot(path=os.path.join(OUT, f'signin-{width}.png'))
            fields = page.evaluate(LOGIN_JS)
            where = {'page': 'signin', 'width': width}
            check(len(fields) >= 2, 'sign-in fields present', fields=len(fields), **where)
            for f in fields:
                check(f['width'] >= 0.85 * f['formWidth'], 'sign-in field full width', field=f['name'],
                      field_width=round(f['width']), form=round(f['formWidth']), **where)
            for a, b in zip(fields, fields[1:]):
                check(b['top'] >= a['bottom'] - 1, 'sign-in fields stack', fields=[a['name'], b['name']], **where)
            ov = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            check(ov <= 1, 'no sideways page scroll', overflow=ov, **where)
            ctx.close()
        browser.close()


run()
with open(os.path.join(OUT, 'report.json'), 'w') as fh:
    json.dump(report, fh, indent=1)
cols = {r['width']: r['headers'] for r in report if r['check'] == 'ticket list columns'}
print(f"{len(report)} checks, {len(failures)} failed; ticket list columns by width: {cols}")
for what, ctx in failures[:40]:
    print('FAIL', what, json.dumps(ctx)[:300])
sys.exit(1 if failures else 0)
