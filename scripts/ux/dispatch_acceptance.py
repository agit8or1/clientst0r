"""Dispatch console acceptance pass (roadmap 114.11).

Drives the real board in headless Chromium against an isolated demo instance
(never a deployment): every theme at 390, 768, 1280 and 1920 px in Week view,
every view in light and dark at phone and desktop width, and the main flows
(drag a queue ticket onto a technician's day, confirm, Undo; Enter opens the
quick view; priority change and back; Alt+Right moves the range; another
dispatcher's change patches only the affected rows). Reports
horizontal overflow, controls pushed off screen, page and console errors and
WCAG 2.2 AA contrast of every text node on the board, and saves a screenshot
of each combination.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8097 --insecure &   # the same DEMO_DIR
    python scripts/ux/dispatch_acceptance.py <output dir>

DISPATCH_ACCEPT_QUICK=1 runs the interactions only.

Writes <output dir>/report.json and the screenshots, and prints a summary.
Refuses to run unless the database is the demo SQLite file under DEMO_DIR. The
priority change and the scheduling are undone by the script itself.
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

QUICK = os.environ.get('DISPATCH_ACCEPT_QUICK') == '1'  # interactions only

from core.models import Organization  # noqa: E402
from psa.models import Ticket, TicketAppointment  # noqa: E402

BASE = 'http://127.0.0.1:8097'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
THEMES = ['professional', 'default', 'dark', 'dracula', 'green', 'gruvbox', 'monokai', 'nord', 'ocean',
          'purple', 'solarized', 'sunset', 'system']
WIDTHS = [390, 768, 1280, 1920]
VIEWS = ['day', 'workweek', 'week', 'twoweeks', 'month', 'agenda']

User = get_user_model()
user = User.objects.get(username='demo.tech')
org = Organization.objects.get(name='Northwind Logistics')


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


def set_theme(name):
    p = user.profile
    p.theme = name
    p.save(update_fields=['theme'])


# Contrast of visible dispatch text against its effective background.
CONTRAST_JS = r"""
() => {
  function rgb(s){const m=s.match(/rgba?\(([^)]+)\)/); if(!m) return null; const p=m[1].split(',').map(x=>parseFloat(x)); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1};}
  function lum(c){const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b);}
  function bg(el){let layers=[];while(el){const c=rgb(getComputedStyle(el).backgroundColor);if(c&&c.a>0){layers.push(c);if(c.a>=1)break;}el=el.parentElement;}
    let out={r:255,g:255,b:255}; if(layers.length && layers[layers.length-1].a>=1){out=layers.pop();}
    for(let i=layers.length-1;i>=0;i--){const c=layers[i];out={r:c.r*c.a+out.r*(1-c.a),g:c.g*c.a+out.g*(1-c.a),b:c.b*c.a+out.b*(1-c.a)};}
    return out;}
  const sel='.dispatch-page .dispatch-main *';
  const bad=[]; let n=0;
  for(const el of document.querySelectorAll(sel)){
    if(!el.childNodes.length) continue;
    const own=[...el.childNodes].some(c=>c.nodeType===3&&c.textContent.trim());
    if(!own) continue;
    const r=el.getBoundingClientRect(); if(!r.width||!r.height) continue;
    const cs=getComputedStyle(el); if(cs.visibility==='hidden'||parseFloat(cs.opacity)<0.5) continue;
    const fg=rgb(cs.color); if(!fg) continue; const b=bg(el);
    const L1=lum(fg),L2=lum(b); const ratio=(Math.max(L1,L2)+0.05)/(Math.min(L1,L2)+0.05);
    n++;
    const size=parseFloat(cs.fontSize); const bold=parseInt(cs.fontWeight)>=700;
    const need=(size>=24||(size>=18.66&&bold))?3:4.5;
    if(ratio<need) bad.push({text:el.textContent.trim().slice(0,40),cls:el.className&&el.className.baseVal===undefined?String(el.className).slice(0,60):'',ratio:Math.round(ratio*100)/100,need});
  }
  return {checked:n, bad:bad.slice(0,40), bad_count:bad.length};
}
"""

LAYOUT_JS = r"""
() => ({
  overflow: document.documentElement.scrollWidth - window.innerWidth,
  toolbar: !!document.querySelector('.dispatch-toolbar'),
  grid: !!document.querySelector('.dispatch-scroll, .dispatch-month, .dispatch-agenda'),
  queue: !!document.querySelector('.dispatch-queue'),
  cards: document.querySelectorAll('.dispatch-card').length,
  clipped_buttons: [...document.querySelectorAll('.dispatch-toolbar button, .dispatch-toolbar a, .dispatch-queue button')]
     .filter(b => {const r=b.getBoundingClientRect(); return r.width>0 && (r.right>window.innerWidth+1 || r.left<-1);}).length,
})
"""

report = {'themes': {}, 'views': {}, 'interactions': {}}
key = session()
with sync_playwright() as p:
    browser = p.chromium.launch()

    def page_at(width, height=900):
        ctx = browser.new_context(viewport={'width': width, 'height': height})
        ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
        pg = ctx.new_page()
        errors = []
        pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
        pg.on('console', lambda m: errors.append(f'console {m.type}: {m.text}') if m.type == 'error' else None)
        return ctx, pg, errors

    # 1. Every theme at every width (Week view).
    for theme in ([] if QUICK else THEMES):
        set_theme(theme)
        for w in WIDTHS:
            ctx, pg, errors = page_at(w)
            r = pg.goto(f'{BASE}/psa/dispatch/?view=week', wait_until='networkidle')
            lay = pg.evaluate(LAYOUT_JS)
            con = pg.evaluate(CONTRAST_JS)
            pg.screenshot(path=f'{OUT}/week-{theme}-{w}.png', full_page=False)
            report['themes'][f'{theme}@{w}'] = {'status': r.status, 'layout': lay, 'contrast': con, 'errors': errors}
            ctx.close()

    # 2. Every view, light and dark, desktop and phone.
    for theme in ([] if QUICK else ('default', 'professional')):
        set_theme(theme)
        for w in (390, 1440):
            for v in VIEWS:
                ctx, pg, errors = page_at(w)
                r = pg.goto(f'{BASE}/psa/dispatch/?view={v}', wait_until='networkidle')
                lay = pg.evaluate(LAYOUT_JS)
                pg.screenshot(path=f'{OUT}/view-{v}-{theme}-{w}.png')
                report['views'][f'{v}/{theme}@{w}'] = {'status': r.status, 'layout': lay, 'errors': errors}
                ctx.close()

    # 3. Interactions at 1440, light.
    set_theme('default')
    ctx, pg, errors = page_at(1440, 1000)
    pg.goto(f'{BASE}/psa/dispatch/?view=week', wait_until='networkidle')
    it = report['interactions']
    before = TicketAppointment.objects.filter(status='scheduled').count()
    card = pg.locator('.dispatch-queue .dispatch-ticket[draggable="true"]').first
    number = card.get_attribute('data-ticket')
    target = pg.locator('.dispatch-cell:not(.dispatch-cell-locked)[data-tech]').nth(3)
    card.drag_to(target)
    pg.wait_for_selector('#dispatchDialog.show', timeout=5000)
    it['drag_opens_dialog'] = True
    pg.screenshot(path=f'{OUT}/act-dialog.png')
    pg.locator('#dispatchDialog button[type="submit"], #dispatchDialog [data-dialog-save], #dfSave').first.click()
    pg.wait_for_timeout(2500)
    if pg.locator('#dispatchDialog.show').count():
        # Conflicts listed: confirm by saving again.
        it['conflict_listed'] = pg.locator('#dispatchDialog').inner_text()[:300]
        pg.locator('#dispatchDialog button[type="submit"], #dispatchDialog [data-dialog-save], #dfSave').first.click()
        pg.wait_for_timeout(2500)
    after = TicketAppointment.objects.filter(status='scheduled').count()
    it['schedule_created'] = after == before + 1
    it['scheduled_ticket'] = number
    toast = pg.locator('#dispatch-toast').inner_text()
    it['toast'] = toast[:200]
    # Undo.
    undo = pg.locator('#dispatch-toast [data-toast-undo]')
    if undo.is_visible():
        undo.click()
        pg.wait_for_timeout(2500)
        it['undo_restored'] = TicketAppointment.objects.filter(status='scheduled').count() == before
    pg.screenshot(path=f'{OUT}/act-after-undo.png')

    # Quick view with the keyboard, then priority.
    pg.goto(f'{BASE}/psa/dispatch/?view=week', wait_until='networkidle')
    qcard = pg.locator('.dispatch-queue .dispatch-ticket').first
    qnum = qcard.get_attribute('data-ticket')
    qcard.focus()
    pg.keyboard.press('Enter')
    pg.wait_for_selector('#dispatchDrawer.show', timeout=5000)
    it['enter_opens_quick_view'] = True
    pg.screenshot(path=f'{OUT}/act-drawer.png')
    t = Ticket.objects.get(ticket_number=qnum)
    old_prio = t.priority_id
    sel = pg.locator('#dqPriority')
    values = [o for o in sel.locator('option').evaluate_all('os => os.map(o => o.value)') if o and int(o) != old_prio]
    sel.select_option(values[0])
    pg.wait_for_timeout(3000)
    t.refresh_from_db()
    it['priority_changed'] = t.priority_id == int(values[0])
    it['priority_toast'] = pg.locator('#dispatch-toast').inner_text()[:200]
    # Put it back through the same control.
    pg.goto(f'{BASE}/psa/dispatch/?view=week', wait_until='networkidle')
    c2 = pg.locator(f'.dispatch-card[data-ticket="{qnum}"]').first
    c2.focus()
    pg.keyboard.press('Enter')
    pg.wait_for_selector('#dispatchDrawer.show', timeout=5000)
    pg.locator('#dqPriority').select_option(str(old_prio))
    pg.wait_for_timeout(3000)
    t.refresh_from_db()
    it['priority_restored'] = t.priority_id == old_prio

    # Keyboard navigation: Alt+Right moves the range.
    pg.goto(f'{BASE}/psa/dispatch/?view=week', wait_until='networkidle')
    label = pg.locator('.dispatch-range-label, [data-range-label]').first.inner_text() if pg.locator('.dispatch-range-label, [data-range-label]').count() else pg.url
    pg.locator('.dispatch-range').click()  # focus the page, not the address bar
    try:
        with pg.expect_navigation(timeout=8000):
            pg.keyboard.press('Alt+ArrowRight')
        it['alt_right_moves'] = 'date=' in pg.url
    except Exception as exc:  # noqa: BLE001
        it['alt_right_moves'] = f'no navigation: {exc}'[:200]
    it['url_after_alt_right'] = pg.url

    # Another dispatcher's change (114.10), in each layout: the board patches
    # only the parts that changed (technician rows, month days, agenda days),
    # keeps the queue search and marks the changed card.
    from datetime import timedelta  # noqa: E402
    from django.utils import timezone  # noqa: E402
    appt = (TicketAppointment.objects.filter(status='scheduled', technician__isnull=False, organization=org)
            .order_by('start').last())
    day = timezone.localtime(appt.start).date().isoformat()
    parts = {'week': 'tr[data-tech-row]', 'day': 'tr[data-tech-row]',
             'month': 'td[data-month-cell]', 'agenda': 'section.da-day'}
    it['others_change'] = {}
    for view, sel in parts.items():
        res = it['others_change'][view] = {}
        pg.goto(f'{BASE}/psa/dispatch/?view={view}&date={day}', wait_until='networkidle')
        total = pg.locator(sel).count()
        pg.evaluate("s => document.querySelectorAll(s).forEach(function (r) { r.__kept = 1; })", sel)
        before_cards = pg.evaluate("Object.fromEntries(Array.from(document.querySelectorAll('[data-appt], .dispatch-ticket[data-ticket]')).map(function (c) { return [(c.dataset.appt ? 'a' + c.dataset.appt : 't' + c.dataset.ticket), c.outerHTML]; }))")
        pg.locator('[data-queue-search]').fill('zzz-search-kept')
        old_end, old_version = appt.end, appt.version
        TicketAppointment.objects.filter(pk=appt.pk).update(end=old_end + timedelta(minutes=30),
                                                             version=old_version + 1, updated_at=timezone.now())
        try:
            pg.wait_for_timeout(1100)  # the change stamp has second resolution on some databases
            pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            pg.wait_for_selector(f'[data-appt="{appt.pk}"].is-updated', timeout=8000)
            kept = pg.evaluate("s => Array.from(document.querySelectorAll(s)).filter(function (r) { return r.__kept; }).length", sel)
            marked = pg.evaluate("Array.from(document.querySelectorAll('.is-updated')).map(function (c) { return [(c.dataset.appt ? 'a' + c.dataset.appt : 't' + c.dataset.ticket), c.outerHTML]; })")
            res.update(marked=True, kept=f'{kept} of {total}', patched=0 < kept < total,
                       search_kept=pg.locator('[data-queue-search]').input_value() == 'zzz-search-kept',
                       toast=pg.locator('#dispatch-toast').inner_text()[:200], cards=[k for k, _ in marked])
            json.dump({'before': {k: before_cards.get(k) for k, _ in marked}, 'after': dict(marked)},
                      open(f'{OUT}/others-change-{view}.json', 'w'), indent=1)
            pg.screenshot(path=f'{OUT}/act-others-change-{view}.png')
        except Exception as exc:  # noqa: BLE001
            res['marked'] = f'not marked: {exc}'[:200]
        finally:
            TicketAppointment.objects.filter(pk=appt.pk).update(end=old_end, version=old_version,
                                                                 updated_at=timezone.now())
    it['errors'] = errors
    ctx.close()
    browser.close()

json.dump(report, open(f'{OUT}/report.json', 'w'), indent=1)
bad = {k: v for k, v in report['themes'].items()
       if v['status'] != 200 or v['layout']['overflow'] > 0 or v['layout']['clipped_buttons'] or v['errors']
       or v['contrast']['bad_count']}
print('theme/width combos:', len(report['themes']), 'with problems:', len(bad))
for k, v in list(bad.items())[:40]:
    print(' ', k, 'overflow', v['layout']['overflow'], 'clipped', v['layout']['clipped_buttons'],
          'contrast_bad', v['contrast']['bad_count'], 'errors', len(v['errors']))
vbad = {k: v for k, v in report['views'].items()
        if v['status'] != 200 or v['layout']['overflow'] > 0 or v['layout']['clipped_buttons'] or v['errors']}
print('views:', len(report['views']), 'with problems:', len(vbad))
for k, v in vbad.items():
    print(' ', k, v['layout'], v['errors'][:2])
print('interactions:', json.dumps(report['interactions'], indent=1)[:2500])
