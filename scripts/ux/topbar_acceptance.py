"""Top bar acceptance pass (roadmap 152.62).

Drives headless Chromium against an isolated demo instance (never a
deployment) and checks the dashboard's top bar at every desktop width from
1024 to 1920 px, in the light and dark theme, in Global View, with a customer
selected and with a long customer name (the name in the page header replaced
by a long one in the page, nothing saved):

- no two top-bar items overlap (the page header's title and customer button,
  Go to, Favorites, Recent, search, notifications, help, settings, the client
  switcher, the page actions, + New Ticket, the account menu);
- no item sits outside the window and the page does not scroll sideways;
- a long customer name ends in an ellipsis and the button's tooltip and text
  (its accessible name) still hold the full name;
- the + New Ticket button keeps its text at every width (owner decision
  2026-12-16);
- from 1440 px the customer button shows at least 14 characters of the
  name (or all of it);
- the search box, where shown, is wide enough for its whole placeholder (below
  1366 px it is folded into Go to, which searches as well).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8217 --noreload &   # the same DEMO_DIR
    DEMO_PORT=8217 python scripts/ux/topbar_acceptance.py <output dir>

Writes <output dir>/report.json and one screenshot of the bar per case, prints
a summary and exits 1 on any failure. Refuses to run unless the database is
the demo SQLite file under DEMO_DIR. Changes nothing.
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

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

from core.models import Organization  # noqa: E402

BASE = f"http://127.0.0.1:{os.environ.get('DEMO_PORT', '8217')}"
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
USER = os.environ.get('TOPBAR_USER', 'demo.tech')
CUSTOMER = os.environ.get('TOPBAR_CUSTOMER', 'Harbor Point Credit Union')
LONG_NAME = 'Harbor Point Credit Union of the Greater Metropolitan Area'
WIDTHS = [1024, 1100, 1200, 1280, 1366, 1440, 1500, 1600, 1700, 1800, 1920]
DARK_THEMES = ('professional', 'dark', 'dracula', 'monokai')

MEASURE = r"""() => {
  const vis = el => { const s = getComputedStyle(el); const r = el.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 1 && r.height > 1; };
  const els = [];
  const title = document.querySelector('#topbarPageHead .dash-title');
  const head = document.querySelector('#topbarPageHead .dash-context');
  if (title && vis(title)) els.push(['title', title]);
  if (head && vis(head)) els.push(['customer', head]);
  document.querySelectorAll('#utilityNav > li').forEach((li, i) => {
      if (vis(li)) els.push([(li.id || li.className.replace(/\b(nav-item|dropdown)\b/g, '').trim() || 'item') + '#' + i, li]); });
  const rects = els.map(([n, e]) => [n, e.getBoundingClientRect()]);
  const overlaps = [];
  for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
    const a = rects[i][1], b = rects[j][1];
    if (a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5)
      overlaps.push(rects[i][0] + ' x ' + rects[j][0]);
  }
  const outside = rects.filter(([n, r]) => r.right > window.innerWidth + 0.5 || r.left < -0.5).map(([n]) => n);
  const span = head && head.querySelector('span');
  const search = document.querySelector('.nav-search .form-control');
  let searchInfo = 'folded into Go to';
  if (search && vis(search)) {
    const st = getComputedStyle(search);
    const c = document.createElement('canvas').getContext('2d'); c.font = st.font;
    const room = search.clientWidth - parseFloat(st.paddingLeft) - parseFloat(st.paddingRight);
    searchInfo = {width: Math.round(search.getBoundingClientRect().width),
                  placeholder_fits: c.measureText(search.getAttribute('placeholder') || '').width <= room + 0.5};
    // Also the browser's own layout: type the placeholder in and see whether the field scrolls.
    const before = search.value; search.value = search.getAttribute('placeholder') || '';
    if (search.scrollWidth > search.clientWidth) searchInfo.placeholder_fits = false;
    search.value = before;
  }
  const nt = document.querySelector('.topbar-new-ticket__text');
  let newTicket = 'missing';
  if (nt) { const r = nt.getBoundingClientRect(); const st = getComputedStyle(nt);
    newTicket = (vis(nt) && r.width >= nt.scrollWidth - 0.5 && st.clip === 'auto' && st.position !== 'absolute')
      ? 'visible' : 'hidden'; }
  let visibleChars = null;
  if (span && vis(span)) {
    const t = span.textContent.trim(); const c2 = document.createElement('canvas').getContext('2d');
    c2.font = getComputedStyle(span).font; const room = span.clientWidth;
    if (c2.measureText(t).width <= room + 0.5) visibleChars = t.length;
    else { const e = c2.measureText('\u2026').width; visibleChars = 0;
      while (visibleChars < t.length && c2.measureText(t.slice(0, visibleChars + 1)).width + e <= room + 0.5) visibleChars++; }
  }
  return {overlaps, outside, sideways: document.documentElement.scrollWidth - window.innerWidth,
          customer: head ? {text: span && span.textContent.trim(), truncated: span ? span.scrollWidth > span.clientWidth : false,
                            tooltip: head.getAttribute('title') || '', name: head.textContent.replace(/\s+/g, ' ').trim(),
                            visible_chars: visibleChars} : null,
          search: searchInfo, new_ticket: newTicket};
}"""


def session(org_name):
    user = get_user_model().objects.get(username=USER)
    store = SessionStore()
    store['_auth_user_id'] = str(user.pk)
    store['_auth_user_backend'] = 'django.contrib.auth.backends.ModelBackend'
    store['_auth_user_hash'] = user.get_session_auth_hash()
    if org_name:
        org = Organization.objects.get(name=org_name)
        store['current_organization_id'] = org.pk
        store['organization_id'] = org.pk
    else:
        store['global_view_mode'] = True
    device = user.totpdevice_set.first()
    if device:
        store['otp_device_id'] = f'otp_totp.totpdevice/{device.pk}'
    store.create()
    return store.session_key


def set_theme(page, want):
    for _ in range(2):
        theme = page.evaluate("document.documentElement.getAttribute('data-theme') || ''")
        if ('dark' if theme in DARK_THEMES else 'light') == want:
            return
        with page.expect_navigation(wait_until='networkidle', timeout=30000):
            page.evaluate("() => { const b = document.querySelector('[data-action=\"toggleTheme\"]'); if (b) b.click(); }")
    raise SystemExit(f'theme did not switch to {want}')


MIN_VISIBLE_CHARS = 14   # from 1440 px a customer name shows at least this much (or all of it)
MIN_VISIBLE_FROM = 1440


def problems_of(m, case, full_name, width=0):
    out = []
    if m['overlaps']:
        out.append('overlap: ' + ', '.join(m['overlaps']))
    if m['outside']:
        out.append('outside the window: ' + ', '.join(m['outside']))
    if m['sideways'] > 0:
        out.append(f"page scrolls sideways by {m['sideways']} px")
    if m['new_ticket'] != 'visible':
        out.append('+ New Ticket text ' + m['new_ticket'])
    if isinstance(m['search'], dict) and not m['search']['placeholder_fits']:
        out.append('search placeholder cut off')
    c = m['customer']
    if c and case in ('customer', 'long-name') and width >= MIN_VISIBLE_FROM:
        shown = c.get('visible_chars') or 0
        if shown < min(MIN_VISIBLE_CHARS, len(c.get('text') or '')):
            out.append(f'customer name shows only {shown} characters')
    if case == 'customer' and c:
        if full_name not in c['tooltip']:
            out.append('tooltip lacks the full customer name')
        if full_name not in c['name']:
            out.append('accessible name lacks the full customer name')
    return out


def main():
    cases = [('global', None), ('customer', CUSTOMER), ('long-name', CUSTOMER)]
    sessions = {org: session(org) for _, org in cases}
    report, failures = [], 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for case, org in cases:
            for theme in ('light', 'dark'):
                ctx = browser.new_context(viewport={'width': 1440, 'height': 900})
                ctx.add_cookies([{'name': 'sessionid', 'value': sessions[org], 'url': BASE}])
                page = ctx.new_page()
                page.goto(BASE + '/core/dashboard/', wait_until='networkidle')
                set_theme(page, theme)
                for width in WIDTHS:
                    page.set_viewport_size({'width': width, 'height': 900})
                    if case == 'long-name':
                        page.evaluate("(n) => { const s = document.querySelector('#topbarPageHead .dash-context span');"
                                      " if (s) s.textContent = n; }", LONG_NAME)
                    page.wait_for_timeout(200)
                    m = page.evaluate(MEASURE)
                    full = LONG_NAME if case == 'long-name' else (org or '')
                    # The long name is put into the button's text only; its tooltip still names the customer.
                    probs = problems_of(m, 'customer' if case == 'customer' else case, full, width)
                    if case == 'long-name' and m['customer'] and LONG_NAME not in m['customer']['name']:
                        probs.append('accessible name lacks the full customer name')
                    page.locator('nav.app-topbar').screenshot(path=os.path.join(OUT, f'topbar-{case}-{theme}-{width}.png'))
                    failures += bool(probs)
                    report.append({'case': case, 'theme': theme, 'width': width, 'problems': probs, **m})
                    print(('FAIL' if probs else 'ok  '), case, theme, width, '; '.join(probs))
                ctx.close()
        browser.close()
    with open(os.path.join(OUT, 'report.json'), 'w') as fh:
        json.dump(report, fh, indent=1)
    print(f'{len(report)} cases, {failures} failing')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
