"""Shared checks for the headless-browser acceptance passes.

Used by scripts/ux/c360_acceptance.py (Customer 360) and
scripts/ux/si_acceptance.py (Service Intelligence). Both drive headless
Chromium against an isolated demo instance (scripts/demo/demo_settings.py),
never a deployment; the caller has already run django.setup() and asserted
that the database is the demo SQLite file under DEMO_DIR.

A page check reports: HTTP status and that the session is still signed in,
page errors, console errors, horizontal page overflow, controls pushed off
screen (outside any frame that scrolls sideways), also with every disclosure
(<details>) opened, and visible text below WCAG 2.2 AA contrast against its
effective background (layers composited up the tree; disabled controls are
exempt, WCAG 1.4.3).

    run = Run(out_dir)
    key = make_session(user, org)
    ctx, pg, errors = new_page(browser, base, key, 390)
    run.visit(pg, errors, base, 'rules', '/service-intelligence/communication/rules/', 'default', 390)
    run.check_state(pg, errors, 'rules-open/default@390')   # after an interaction
    sys.exit(run.finish())
"""
import json
import os

from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore

THEMES = ['professional', 'default', 'dark', 'dracula', 'green', 'gruvbox', 'monokai', 'nord', 'ocean',
          'purple', 'solarized', 'sunset', 'system']
LIGHT_DARK = ('default', 'professional')   # Default Blue (light) and Professional Dark
WIDTHS = (390, 1280)


def make_session(user, org=None, global_view=False):
    """A signed-in session for `user` (2FA already satisfied), with `org` as
    the current customer when given, or in Global View (MSP staff) with
    `global_view`. Returns the session key."""
    s = SessionStore()
    s['_auth_user_id'] = str(user.pk)
    s['_auth_user_backend'] = 'django.contrib.auth.backends.ModelBackend'
    s['_auth_user_hash'] = user.get_session_auth_hash()
    if org is not None:
        s['current_organization_id'] = org.pk
        s['organization_id'] = org.pk
    if global_view:
        s['global_view_mode'] = True
    s['2fa_prompted'] = True
    d = user.totpdevice_set.first()
    if d:
        s['otp_device_id'] = f'otp_totp.totpdevice/{d.pk}'
    s.create()
    return s.session_key


def set_theme(user, name):
    p = user.profile
    p.theme = name
    p.save(update_fields=['theme'])


def new_page(browser, base, session_key, width):
    """A browser context at `width` signed in with `session_key`; returns
    (context, page, errors) where `errors` collects page and console errors."""
    ctx = browser.new_context(viewport={'width': width, 'height': 844 if width == 390 else 1000})
    ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': session_key, 'url': base}])
    pg = ctx.new_page()
    errors = []
    pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
    pg.on('console', lambda m: errors.append(f'console {m.type}: {m.text}') if m.type == 'error' else None)
    pg.on('dialog', lambda d: d.accept())
    return ctx, pg, errors


# Visible text inside `root` (default the page content) against its effective
# background. Disabled controls are exempt (WCAG 1.4.3).
CONTRAST_JS = r"""
(root) => {
  root = root || '#main-content';
  function rgb(s){const m=s.match(/rgba?\(([^)]+)\)/); if(!m) return null; const p=m[1].split(',').map(x=>parseFloat(x)); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1};}
  function lum(c){const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b);}
  function bg(el){let layers=[];while(el){const c=rgb(getComputedStyle(el).backgroundColor);if(c&&c.a>0){layers.push(c);if(c.a>=1)break;}el=el.parentElement;}
    let out={r:255,g:255,b:255}; if(layers.length && layers[layers.length-1].a>=1){out=layers.pop();}
    for(let i=layers.length-1;i>=0;i--){const c=layers[i];out={r:c.r*c.a+out.r*(1-c.a),g:c.g*c.a+out.g*(1-c.a),b:c.b*c.a+out.b*(1-c.a)};}
    return out;}
  function faded(el){while(el){if(parseFloat(getComputedStyle(el).opacity)<0.5) return true; el=el.parentElement;} return false;}
  const bad=[]; let n=0;
  for(const r0 of document.querySelectorAll(root)) for(const el of r0.querySelectorAll('*')){
    const own=[...el.childNodes].some(c=>c.nodeType===3&&c.textContent.trim());
    if(!own) continue;
    const r=el.getBoundingClientRect(); if(r.width<2||r.height<2) continue;
    const cs=getComputedStyle(el); if(cs.visibility==='hidden') continue;
    if(el.closest('[disabled], .disabled, [aria-disabled="true"], .visually-hidden, option')) continue;
    if(faded(el)) continue;
    const fg=rgb(cs.color); if(!fg) continue; const b=bg(el);
    const c={r:fg.r*fg.a+b.r*(1-fg.a),g:fg.g*fg.a+b.g*(1-fg.a),b:fg.b*fg.a+b.b*(1-fg.a)};
    const L1=lum(c),L2=lum(b); const ratio=(Math.max(L1,L2)+0.05)/(Math.min(L1,L2)+0.05);
    n++;
    const size=parseFloat(cs.fontSize); const bold=parseInt(cs.fontWeight)>=700;
    const need=(size>=24||(size>=18.66&&bold))?3:4.5;
    if(ratio<need-0.005) bad.push({text:el.textContent.trim().slice(0,50),tag:el.tagName,cls:typeof el.className==='string'?el.className.slice(0,60):'',
                             ratio:Math.round(ratio*100)/100,need,fg:cs.color,bg:`rgb(${Math.round(b.r)}, ${Math.round(b.g)}, ${Math.round(b.b)})`});
  }
  return {checked:n, bad:bad.slice(0,30), bad_count:bad.length};
}
"""

# Page overflow and controls inside `root` outside the viewport that no
# scrolling frame can bring back (a control inside a frame that scrolls
# sideways is reachable).
LAYOUT_JS = r"""
(root) => {
  root = root || '#main-content';
  const W = window.innerWidth;
  function inFrame(el){let a=el.parentElement; while(a && a!==document.body){const ox=getComputedStyle(a).overflowX;
     if(ox==='auto'||ox==='scroll') return true; a=a.parentElement;} return false;}
  const off=[];
  const roots=[...document.querySelectorAll(root)];
  const controls=roots.flatMap(r0=>[...r0.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary')]);
  for(const el of controls){
    const r=el.getBoundingClientRect(); if(r.width<2||r.height<2) continue;
    const cs=getComputedStyle(el); if(cs.visibility==='hidden') continue;
    if(el.closest('.visually-hidden, .visually-hidden-focusable')) continue;
    // Content of a closed <details> is not shown (the pass opens them separately).
    const d=el.closest('details'); if(d && !d.open && !el.closest('summary')) continue;
    if((r.right>W+1 || r.left<-1) && !inFrame(el))
      off.push({tag:el.tagName, text:(el.getAttribute('aria-label')||el.textContent||el.name||'').trim().slice(0,40), left:Math.round(r.left), right:Math.round(r.right)});
  }
  // Elements wider than the page (the usual cause of sideways scroll).
  const wide=[];
  if(document.documentElement.scrollWidth > W + 1){
    for(const el of roots.flatMap(r0=>[...r0.querySelectorAll('*')])){
      const r=el.getBoundingClientRect(); if(r.right>W+1 && !inFrame(el)) wide.push((el.tagName+'.'+(typeof el.className==='string'?el.className:'')).slice(0,70));
      if(wide.length>8) break;
    }
  }
  return {overflow: document.documentElement.scrollWidth - W, off: off.slice(0,15), off_count: off.length, wide,
          has_main: !!document.querySelector('#main-content'), title: document.title};
}
"""

OPEN_DETAILS_JS = r"""
() => { let n=0; for (const d of document.querySelectorAll('#main-content details:not([open])')) {
          if (d.getBoundingClientRect().width < 2) continue; d.open = true; d.dataset.accOpened = '1'; n++; } return n; }
"""
CLOSE_DETAILS_JS = r"""
() => { for (const d of document.querySelectorAll('details[data-acc-opened]')) { d.open = false; delete d.dataset.accOpened; } }
"""

SI_PANEL_BUTTON = '#serviceIntelligencePanel [data-bs-target="#serviceIntelligenceBody"]'
SI_PANEL_LOADED_JS = ("() => { const b = document.querySelector('[data-si-panel-body]');"
                      " return b && !b.querySelector('[data-si-panel-status]'); }")


def open_si_panel(pg, timeout=15000):
    """Open the Service Intelligence panel on a ticket page and wait until
    its sections have loaded (the body loads on open). Returns None when
    loaded, else a problem string."""
    btn = pg.locator(SI_PANEL_BUTTON)
    if not btn.count():
        return 'no Service Intelligence panel'
    btn.first.click()
    try:
        pg.wait_for_function(SI_PANEL_LOADED_JS, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return f'panel did not load: {exc}'[:200]
    pg.wait_for_timeout(300)
    return None


def layout_problems(lay, con, errors):
    problems = []
    if lay['overflow'] > 1:
        problems.append(f"overflow {lay['overflow']}px {lay['wide'][:3]}")
    if lay['off_count']:
        problems.append(f"{lay['off_count']} controls off screen {lay['off'][:3]}")
    if con['bad_count']:
        problems.append(f"{con['bad_count']} low-contrast texts {con['bad'][:3]}")
    if errors:
        problems.append(f'errors {errors[:3]}')
    return problems


class Run:
    """Collects page and flow results; `finish()` writes report.json, prints
    the summary and returns the exit code (1 on any failure)."""

    def __init__(self, out):
        self.out = out
        os.makedirs(out, exist_ok=True)
        self.report = {'pages': {}, 'flows': {}, 'missing': []}
        self.failures = []

    def _record(self, key, res, problems):
        res['problems'] = problems
        self.report['pages'][key] = res
        if problems:
            self.failures.append((key, problems))
        return res

    def visit(self, pg, errors, base, name, path, theme, width, shot=True):
        """Load `path` and check it, also with every disclosure opened."""
        errors.clear()
        resp = pg.goto(base + path, wait_until='networkidle')
        pg.wait_for_timeout(150)
        lay = pg.evaluate(LAYOUT_JS)
        con = pg.evaluate(CONTRAST_JS)
        opened = pg.evaluate(OPEN_DETAILS_JS)
        if opened:
            pg.wait_for_timeout(100)
            lay_open = pg.evaluate(LAYOUT_JS)
            con_open = pg.evaluate(CONTRAST_JS)
            pg.evaluate(CLOSE_DETAILS_JS)
            lay['details_opened'] = opened
            lay['off'] += [dict(o, opened=True) for o in lay_open['off']]
            lay['off_count'] += lay_open['off_count']
            lay['overflow'] = max(lay['overflow'], lay_open['overflow'])
            lay['wide'] = lay['wide'] or lay_open['wide']
            seen = {(b['text'], b['tag']) for b in con['bad']}
            extra = [dict(b, opened=True) for b in con_open['bad'] if (b['text'], b['tag']) not in seen]
            con['bad'] += extra
            con['bad_count'] += len(extra)
        key = f'{name}/{theme}@{width}'
        if shot:
            pg.screenshot(path=os.path.join(self.out, f'{name}-{theme}-{width}.png'), full_page=False)
        signed_in = '/login' not in pg.url and '/account/login' not in pg.url
        res = {'path': path, 'status': resp.status if resp else None, 'signed_in': signed_in, 'layout': lay,
               'contrast': con, 'errors': list(errors)}
        problems = []
        if res['status'] != 200 or not signed_in:
            problems.append(f"status {res['status']} url {pg.url}")
        problems += layout_problems(lay, con, errors)
        return self._record(key, res, problems)

    def check_state(self, pg, errors, key, root=None, shot=None, extra_problems=()):
        """Check the page as it is now (after an interaction): layout and
        contrast inside `root` (default the page content), errors since the
        caller last cleared them. `shot` is a file name or a (locator, name).
        The pointer is moved off the page and colour transitions (0.15 s on
        buttons) are let finish first, so a hover or a button that was just
        re-enabled is not measured half-way."""
        pg.mouse.move(0, 0)
        pg.wait_for_timeout(400)
        lay, con = pg.evaluate(LAYOUT_JS, root), pg.evaluate(CONTRAST_JS, root)
        if shot:
            if isinstance(shot, tuple):
                shot[0].screenshot(path=os.path.join(self.out, shot[1]))
            else:
                pg.screenshot(path=os.path.join(self.out, shot))
        res = {'path': pg.url, 'status': 200, 'signed_in': True, 'layout': lay, 'contrast': con,
               'errors': list(errors), 'root': root or '#main-content'}
        return self._record(key, res, list(extra_problems) + layout_problems(lay, con, errors))

    def flow(self, name, result):
        self.report['flows'][name] = result
        if not result.get('ok'):
            self.failures.append((f'flow:{name}', [json.dumps(result, default=str)[:400]]))

    def finish(self):
        report = self.report
        with open(os.path.join(self.out, 'report.json'), 'w') as fh:
            json.dump(report, fh, indent=1, default=str)
        print(f"pages checked: {len(report['pages'])}; with problems: "
              f"{sum(1 for v in report['pages'].values() if v['problems'])}; missing demo rows: {report['missing']}")
        print('flows:', json.dumps({k: v.get('ok') for k, v in report['flows'].items()}))
        for what, probs in self.failures[:80]:
            print('FAIL', what, ' | '.join(probs)[:500])
        return 1 if self.failures else 0


# -- shared flows: standards conflict warning (116.7) and scoped customer switcher (116.33) --

def flow_standards_warning(run, pg, errors, base, tag, pages, maker='Acer'):
    """Each (name, path) page shows the standards conflict box naming the
    prohibited `maker`; the box is checked for layout and contrast."""
    for name, path in pages:
        errors.clear()
        pg.goto(base + path, wait_until='networkidle')
        box = pg.locator('#main-content [data-standards-warnings]')
        problems = []
        text = box.first.inner_text() if box.count() else ''
        if not box.count():
            problems.append('no standards warning')
        elif 'prohibited' not in text.lower() or maker not in text:   # the badge is upper-cased by CSS
            problems.append(f'warning does not name the prohibited {maker} product: {text[:160]!r}')
        else:
            box.first.scroll_into_view_if_needed()
        res = run.check_state(pg, errors, f'flow-standards-{name}/{tag}',
                              shot=(box.first, f'flow-standards-{name}-{tag.replace("@", "-")}.png')
                              if box.count() else None, extra_problems=problems)
        run.flow(f'standards-{name}/{tag}', {'ok': not res['problems'], 'warning': text[:200],
                                             'problems': res['problems']})


def flow_scoped_switcher(run, pg, errors, base, tag, user):
    """The customer switcher, opened as a technician with a limited client
    scope, lists exactly the customers that user may open and no Global View."""
    import re
    from django.urls import reverse
    from accounts.permission_utils import navigable_org_ids
    from core.models import Organization
    errors.clear()
    pg.goto(base + reverse('core:dashboard'), wait_until='networkidle')
    problems = []
    toggler = pg.locator('.navbar-toggler:visible')
    if toggler.count() and not pg.locator('#orgDropdown').is_visible():
        toggler.first.click()
        pg.wait_for_timeout(400)
    dd = pg.locator('#orgDropdown')
    listed = set()
    expected = set(navigable_org_ids(user) or ())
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
            problems.append(f'listed {sorted(names.get(i, i) for i in listed)} '
                            f'expected {sorted(names.get(i, i) for i in expected)}')
        if any('global' in (h or '').lower() for h in hrefs):
            problems.append('Global View offered to a scoped technician')
        if not expected:
            problems.append('the scoped technician has no customer in scope (seed_si.py not run?)')
    res = run.check_state(pg, errors, f'flow-switcher/{tag}', root='.client-switcher-menu',
                          shot=f'flow-switcher-{tag.replace("@", "-")}.png', extra_problems=problems)
    run.flow(f'switcher-scoped/{tag}', {'ok': not res['problems'], 'listed': sorted(listed),
                                        'expected': sorted(expected), 'problems': res['problems']})
