"""Customer 360 acceptance pass (roadmap 116.31).

Drives headless Chromium against an isolated demo instance (never a
deployment) and checks Customer 360 the way a technician sees it:

- the customer page with every Customer 360 tab (customer360.sections) and the
  profile search with a query, at 390 px (phone) and 1280 px, in a light
  (Default Blue) and a dark (Professional Dark) theme, and every theme at
  1280 px;
- the main list, detail and form pages of every record type (domains, host
  names, hosting, vendors, sites and infrastructure, cloud services,
  applications (with the outage impact page), phone systems, numbers and trunks, physical security, security
  controls, backup and DR plans, standards, contracts and licensing, lifecycle
  and roadmap items, support policy, documentation proposals and the customer's
  SLA overrides page) at 390 and 1280 px in both themes.

Each page reports: HTTP status, page errors, console errors, horizontal page
overflow, controls pushed off screen (outside any frame that scrolls), and
visible text below WCAG 2.2 AA contrast against its effective background. A
screenshot of each combination is saved.

Also the Customer 360 parts of other pages: the location page, the ticket
page (policy alert, Service Intelligence panel), the new-ticket form,
approvals and a customer's technology standard.

Flows (1280 px, light): the profile search returns results for a seeded
value; the ticket page shows the critical customer instructions and the
Service Intelligence panel loads its Customer context section (checked for
layout and contrast while open); picking the customer on the new-ticket form
loads its policy notice; a host name create form submits, then the new record is archived
through its own Archive button (the script removes the test row afterwards);
the Verify button on a phone system records a verification (the previous
verification state is restored afterwards).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings DEMO_PORT=8095
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>:<dnspython>
    python manage.py runserver 127.0.0.1:8095 --insecure &   # the same DEMO_DIR
    python scripts/demo/seed_c360.py                         # once
    python scripts/ux/c360_acceptance.py <output dir>

C360_ACCEPT_QUICK=1 runs the flows and the customer page only.

Writes <output dir>/report.json and the screenshots, prints a summary and
exits 1 on any failure. Refuses to run unless the database is the demo
SQLite file under DEMO_DIR.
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
from customer360 import models as M  # noqa: E402
from customer360.sections import all_sections  # noqa: E402

QUICK = os.environ.get('C360_ACCEPT_QUICK') == '1'
BASE = f"http://127.0.0.1:{os.environ.get('DEMO_PORT', '8095')}"
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
THEMES = ['professional', 'default', 'dark', 'dracula', 'green', 'gruvbox', 'monokai', 'nord', 'ocean',
          'purple', 'solarized', 'sunset', 'system']
LIGHT_DARK = ('default', 'professional')
WIDTHS = (390, 1280)
SEARCH_TERM = 'SIP'
POLICY_TICKET = 'Dock 4 scanner keeps dropping off Wi-Fi'  # seed_c360.py: requester not authorized (116.11)  # a seeded phone trunk / system value (scripts/demo/seed_c360.py)

User = get_user_model()
user = User.objects.get(username='demo.tech')
org = Organization.objects.get(name='Northwind Logistics')
original_theme = user.profile.theme


def first(model, **kw):
    return model.objects.filter(organization=org, **kw).order_by('pk').values_list('pk', flat=True).first()


def r(name, *args, **kw):
    return reverse(f'customer360:{name}', args=args, kwargs=kw or None)


def build_pages():
    """name -> path for every record page; a record type with no demo row is
    listed in `missing` (reported, never silently skipped)."""
    o = org.pk
    pages, missing = {}, []

    def add(name, path_fn, pk):
        if pk is None:
            missing.append(name)
        else:
            pages[name] = path_fn(pk)

    from assets.models import Contact
    from locations.models import Location
    pages.update({
        'profile-edit': r('profile_edit', o),
        'domains-list': r('domain_list', o), 'domain-new': r('domain_create', o),
        'hostnames-list': r('hostname_list', o), 'hostname-new': r('hostname_create', o),
        'hosting-list': r('hosting_list', o), 'hosting-new': r('hosting_create', o),
        'vendors-list': r('vendor_account_list', o), 'vendor-new': r('vendor_account_create', o),
        'vendor-catalog': r('vendor_catalog'),
        'infrastructure': r('infrastructure', o),
        'cloud-list': r('cloud_list', o), 'cloud-new': r('cloud_create', o),
        'apps-list': r('app_list', o), 'app-new': r('app_create', o),
        'phone-overview': r('phone_overview', o), 'phone-system-new': r('phone_system_create', o),
        'phone-number-new': r('phone_record_create', o, 'number'),
        'phone-trunk-new': r('phone_record_create', o, 'trunk'),
        'security-control-edit': r('security_control_edit', o, 'mfa'),
        'security-exception-new': r('security_exception_create', o),
        'security-assessment-new': r('security_assessment_create', o),
        'backup-plan-new': r('backup_plan_create', o), 'dr-plan-new': r('dr_plan_create', o),
        'restore-test-new': r('restore_test_add', o),
        'standards-customer': r('customer_standards', o), 'standards-defaults': r('standards_defaults'),
        'budget-list': r('budget_list', o), 'budget-new': r('budget_create', o),
        'lifecycle-findings': r('lifecycle_findings', o),
        'roadmap-list': r('roadmap_list', o), 'roadmap-new': r('roadmap_create', o),
        'policy-detail': r('policy_detail', o), 'policy-edit': r('policy_edit', o),
        'doc-proposals': r('doc_proposal_list', o),
        'sla-overrides': reverse('accounts:organization_sla_overrides', args=[o]),
        'search': reverse('accounts:organization_detail', args=[o]) + f'?tab=search&q={SEARCH_TERM}',
    })
    for kind in ('directory', 'vpn', 'dhcp', 'ha'):
        pages[f'infra-{kind}-new'] = r('infra_record_create', o, kind)
    for kind in ('access', 'door', 'video', 'camera', 'alarm'):
        pages[f'physsec-{kind}-new'] = r('physsec_create', o, kind)
    add('domain-detail', lambda pk: r('domain_detail', pk=pk), first(M.CustomerDomain, archived=False)
        if hasattr(M.CustomerDomain, 'archived') else first(M.CustomerDomain))
    add('domain-edit', lambda pk: r('domain_edit', pk=pk), first(M.CustomerDomain))
    add('hostname-detail', lambda pk: r('hostname_detail', pk=pk), first(M.CustomerHostname))
    add('hostname-edit', lambda pk: r('hostname_edit', pk=pk), first(M.CustomerHostname))
    add('hosting-detail', lambda pk: r('hosting_detail', pk=pk), first(M.HostingService))
    add('hosting-edit', lambda pk: r('hosting_edit', pk=pk), first(M.HostingService))
    add('vendor-detail', lambda pk: r('vendor_account_detail', o, pk), first(M.CustomerVendorAccount))
    add('vendor-edit', lambda pk: r('vendor_account_edit', o, pk), first(M.CustomerVendorAccount))
    loc = Location.objects.filter(organization=org).order_by('pk').values_list('pk', flat=True).first()
    add('site-sheet', lambda pk: r('site_sheet', o, pk), loc)
    add('site-facility-edit', lambda pk: r('facility_edit', o, pk), loc)
    add('site-infrastructure', lambda pk: r('site_infrastructure', o, pk), loc)
    add('cloud-detail', lambda pk: r('cloud_detail', o, pk), first(M.CloudService))
    add('cloud-edit', lambda pk: r('cloud_edit', o, pk), first(M.CloudService))
    app_pk = M.BusinessApplication.objects.filter(service__organization=org).order_by('pk').values_list(
        'pk', flat=True).first()
    add('app-detail', lambda pk: r('app_detail', o, pk), app_pk)
    add('app-impact', lambda pk: r('app_impact', o, pk), app_pk)
    add('app-edit', lambda pk: r('app_edit', o, pk), app_pk)
    add('phone-system-detail', lambda pk: r('phone_system_detail', o, pk), first(M.PhoneSystem))
    add('phone-system-edit', lambda pk: r('phone_system_edit', o, pk), first(M.PhoneSystem))
    add('phone-number-edit', lambda pk: r('phone_record_edit', o, 'number', pk), first(M.PhoneNumber))
    add('phone-trunk-edit', lambda pk: r('phone_record_edit', o, 'trunk', pk), first(M.PhoneTrunk))
    for kind, model in (('access', M.AccessControlSystem), ('door', M.AccessDoor),
                        ('video', M.VideoSurveillanceSystem), ('camera', M.Camera),
                        ('alarm', M.IntrusionAlarmSystem)):
        add(f'physsec-{kind}-edit', lambda pk, k=kind: r('physsec_edit', o, k, pk), first(model))
    add('backup-plan-edit', lambda pk: r('backup_plan_edit', o, pk), first(M.BackupPlan))
    add('dr-plan-edit', lambda pk: r('dr_plan_edit', o, pk), first(M.DisasterRecoveryPlan))
    add('roadmap-detail', lambda pk: r('roadmap_detail', o, pk), first(M.TechnologyRoadmapItem))
    add('roadmap-edit', lambda pk: r('roadmap_edit', o, pk), first(M.TechnologyRoadmapItem))
    add('budget-edit', lambda pk: r('budget_edit', o, pk), first(M.TechnologyBudgetLine))
    # Customer 360 on other pages: the location page (116.32), the ticket
    # page and new-ticket form (116.11 / 116.24), approvals (116.35), a
    # customer's standard (116.6).
    from psa.models import Ticket
    loc_pk = loc
    add('location-page', lambda pk: reverse('locations:location_detail', args=[pk]), loc_pk)
    ticket = Ticket.objects.filter(organization=org, subject=POLICY_TICKET).values_list('ticket_number', flat=True).first()
    add('ticket-detail', lambda num: reverse('psa:ticket_detail', args=[num]), ticket)
    pages['ticket-new'] = reverse('psa:ticket_create')
    pages['approvals'] = reverse('psa:approval_list')
    slug = M.TechnologyCategory.objects.order_by('pk').values_list('slug', flat=True).first()
    add('standard-customer-edit', lambda sl: r('customer_standard_edit', o, sl), slug)
    contact = Contact.objects.filter(organization=org).order_by('pk').values_list('pk', flat=True).first()
    add('contact-roles', lambda pk: r('contact_roles', o, pk), contact)
    return pages, missing


def customer_tabs():
    base = reverse('accounts:organization_detail', args=[org.pk])
    return {f'tab-{s.key}': f'{base}?tab={s.key}' for s in all_sections() if s.show_tab}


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


# Visible text inside the page content against its effective background
# (layers composited up the tree). Disabled controls are exempt (WCAG 1.4.3).
CONTRAST_JS = r"""
() => {
  function rgb(s){const m=s.match(/rgba?\(([^)]+)\)/); if(!m) return null; const p=m[1].split(',').map(x=>parseFloat(x)); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1};}
  function lum(c){const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b);}
  function bg(el){let layers=[];while(el){const c=rgb(getComputedStyle(el).backgroundColor);if(c&&c.a>0){layers.push(c);if(c.a>=1)break;}el=el.parentElement;}
    let out={r:255,g:255,b:255}; if(layers.length && layers[layers.length-1].a>=1){out=layers.pop();}
    for(let i=layers.length-1;i>=0;i--){const c=layers[i];out={r:c.r*c.a+out.r*(1-c.a),g:c.g*c.a+out.g*(1-c.a),b:c.b*c.a+out.b*(1-c.a)};}
    return out;}
  function faded(el){while(el){if(parseFloat(getComputedStyle(el).opacity)<0.5) return true; el=el.parentElement;} return false;}
  const bad=[]; let n=0;
  for(const el of document.querySelectorAll('#main-content *')){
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

# Page overflow and controls outside the viewport that no scrolling frame can
# bring back (a control inside a frame that scrolls sideways is reachable).
LAYOUT_JS = r"""
() => {
  const W = window.innerWidth;
  function inFrame(el){let a=el.parentElement; while(a && a!==document.body){const ox=getComputedStyle(a).overflowX;
     if(ox==='auto'||ox==='scroll') return true; a=a.parentElement;} return false;}
  const off=[];
  for(const el of document.querySelectorAll('#main-content a[href], #main-content button, #main-content input:not([type=hidden]), #main-content select, #main-content textarea, #main-content summary')){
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
    for(const el of document.querySelectorAll('#main-content *')){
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

report = {'pages': {}, 'flows': {}, 'missing': []}
failures = []


def panel_open(pg, errors, theme, width):
    """The ticket page with its Service Intelligence panel open (Customer
    context, 116.24): the panel body loads on open, so check it again."""
    key = f'ticket-si-panel/{theme}@{width}'
    btn = pg.locator('#serviceIntelligencePanel [data-bs-target="#serviceIntelligenceBody"]')
    problems, res = [], {'path': pg.url, 'status': 200, 'signed_in': True, 'errors': []}
    if not btn.count():
        problems.append('no Service Intelligence panel')
    else:
        errors.clear()
        btn.first.click()
        try:
            pg.wait_for_function("() => { const b = document.querySelector('[data-si-panel-body]');"
                                 " return b && !b.querySelector('[data-si-panel-status]'); }", timeout=15000)
        except Exception as exc:  # noqa: BLE001
            problems.append(f'panel did not load: {exc}'[:200])
        pg.wait_for_timeout(300)
        lay, con = pg.evaluate(LAYOUT_JS), pg.evaluate(CONTRAST_JS)
        body = pg.locator('[data-si-panel-body]').inner_text()
        res.update(layout=lay, contrast=con, errors=list(errors), customer_context='Customer context' in body)
        pg.locator('#serviceIntelligencePanel').screenshot(path=os.path.join(OUT, f'ticket-si-panel-{theme}-{width}.png'))
        if 'Customer context' not in body:
            problems.append('Customer context section missing')
        if lay['overflow'] > 1:
            problems.append(f"overflow {lay['overflow']}px {lay['wide'][:3]}")
        if lay['off_count']:
            problems.append(f"{lay['off_count']} controls off screen {lay['off'][:3]}")
        if con['bad_count']:
            problems.append(f"{con['bad_count']} low-contrast texts {con['bad'][:3]}")
        if errors:
            problems.append(f'errors {errors[:3]}')
    res['problems'] = problems
    report['pages'][key] = res
    if problems:
        failures.append((key, problems))


def visit(pg, errors, name, path, theme, width, shot=True):
    errors.clear()
    resp = pg.goto(BASE + path, wait_until='networkidle')
    pg.wait_for_timeout(150)
    lay = pg.evaluate(LAYOUT_JS)
    con = pg.evaluate(CONTRAST_JS)
    # Open every disclosure (verification Status, "more" panels) and check the
    # controls inside them fit the page too, then close them again.
    opened = pg.evaluate(OPEN_DETAILS_JS)
    if opened:
        pg.wait_for_timeout(100)
        lay_open = pg.evaluate(LAYOUT_JS)
        pg.evaluate(CLOSE_DETAILS_JS)
        lay['details_opened'] = opened
        lay['off'] += [dict(o, opened=True) for o in lay_open['off']]
        lay['off_count'] += lay_open['off_count']
        lay['overflow'] = max(lay['overflow'], lay_open['overflow'])
        lay['wide'] = lay['wide'] or lay_open['wide']
    key = f'{name}/{theme}@{width}'
    if shot:
        pg.screenshot(path=os.path.join(OUT, f'{name}-{theme}-{width}.png'), full_page=False)
    signed_in = '/login' not in pg.url and '/account/login' not in pg.url
    res = {'path': path, 'status': resp.status if resp else None, 'signed_in': signed_in, 'layout': lay,
           'contrast': con, 'errors': list(errors)}
    problems = []
    if res['status'] != 200 or not signed_in:
        problems.append(f"status {res['status']} url {pg.url}")
    if lay['overflow'] > 1:
        problems.append(f"overflow {lay['overflow']}px {lay['wide'][:3]}")
    if lay['off_count']:
        problems.append(f"{lay['off_count']} controls off screen {lay['off'][:3]}")
    if con['bad_count']:
        problems.append(f"{con['bad_count']} low-contrast texts {con['bad'][:3]}")
    if errors:
        problems.append(f'errors {errors[:3]}')
    res['problems'] = problems
    report['pages'][key] = res
    if problems:
        failures.append((key, problems))
    return res


def run():
    pages, missing = build_pages()
    report['missing'] = missing
    tabs = customer_tabs()
    key = session()
    with sync_playwright() as p:
        browser = p.chromium.launch()

        def page_at(width):
            ctx = browser.new_context(viewport={'width': width, 'height': 844 if width == 390 else 1000})
            ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
            pg = ctx.new_page()
            errors = []
            pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
            pg.on('console', lambda m: errors.append(f'console {m.type}: {m.text}') if m.type == 'error' else None)
            pg.on('dialog', lambda d: d.accept())
            return ctx, pg, errors

        try:
            # 1. Customer page tabs + record pages, light and dark, phone and desktop.
            for theme in LIGHT_DARK:
                set_theme(theme)
                for w in WIDTHS:
                    ctx, pg, errors = page_at(w)
                    for name, path in tabs.items():
                        visit(pg, errors, name, path, theme, w)
                    if not QUICK:
                        for name, path in pages.items():
                            visit(pg, errors, name, path, theme, w)
                            if name == 'ticket-detail':
                                panel_open(pg, errors, theme, w)
                    ctx.close()
            # 2. Every theme at 1280 for the customer page tabs.
            for theme in THEMES:
                if theme in LIGHT_DARK:
                    continue
                set_theme(theme)
                ctx, pg, errors = page_at(1280)
                for name, path in tabs.items():
                    visit(pg, errors, name, path, theme, 1280, shot=(name in ('tab-profile', 'tab-domains')))
                ctx.close()
            # 3. Flows.
            set_theme('default')
            ctx, pg, errors = page_at(1280)
            flows(pg, errors)
            ctx.close()
        finally:
            set_theme(original_theme)
            browser.close()


def flows(pg, errors):
    fl = report['flows']
    # Search returns results.
    errors.clear()
    pg.goto(BASE + reverse('accounts:organization_detail', args=[org.pk]) + '?tab=search', wait_until='networkidle')
    box = pg.locator('#main-content input[name="q"]').first
    box.fill(SEARCH_TERM)
    box.press('Enter')
    pg.wait_for_load_state('networkidle')
    text = pg.locator('#main-content').inner_text()
    hits = pg.locator('#main-content [data-search-result], #main-content .c360-search-result, #main-content li a, #main-content tbody tr').count()
    fl['search'] = {'url': pg.url, 'result_elements': hits, 'term_in_results': SEARCH_TERM.lower() in text.lower(),
                    'no_results_message': 'no results' in text.lower() or 'nothing found' in text.lower(),
                    'errors': list(errors)}
    pg.screenshot(path=os.path.join(OUT, 'flow-search.png'))
    fl['search']['ok'] = (f"q={SEARCH_TERM}" in pg.url and hits > 0 and fl['search']['term_in_results']
                          and not fl['search']['no_results_message'] and not errors)

    # Create a host name through the form, then archive it with its own button.
    errors.clear()
    fqdn = 'acceptance-check.northwind.example'
    M.CustomerHostname.objects.filter(organization=org, fqdn=fqdn).delete()
    pg.goto(BASE + r('hostname_create', org.pk), wait_until='networkidle')
    pg.locator('#main-content [name="fqdn"]').fill(fqdn)
    pg.locator('#main-content form[method="post"] button[type="submit"]').last.click()
    pg.wait_for_load_state('networkidle')
    created = M.CustomerHostname.objects.filter(organization=org, fqdn=fqdn).first()
    fc = fl['create_hostname'] = {'created': bool(created), 'url_after': pg.url,
                                  'message': pg.locator('.alert, .toast, [role=alert]').first.inner_text()[:120]
                                  if pg.locator('.alert, .toast, [role=alert]').count() else ''}
    pg.screenshot(path=os.path.join(OUT, 'flow-create-hostname.png'))
    if created:
        archive = pg.locator('#main-content form[action$="/archive/"] button')
        fc['archive_button'] = archive.count()
        if archive.count():
            archive.first.click()
            pg.wait_for_load_state('networkidle')
            created.refresh_from_db()
            fc['archived'] = bool(getattr(created, 'archived', False) or getattr(created, 'is_archived', False))
            pg.screenshot(path=os.path.join(OUT, 'flow-archive-hostname.png'))
        M.CustomerHostname.objects.filter(pk=created.pk).delete()  # leave the demo as it was
    fc['errors'] = list(errors)
    fc['ok'] = fc['created'] and fc.get('archived') is True and not errors

    # Verify button on a phone system.
    from customer360.models import RecordVerification
    from django.contrib.contenttypes.models import ContentType
    errors.clear()
    sys_pk = first(M.PhoneSystem)
    ct = ContentType.objects.get_for_model(M.PhoneSystem)
    before = list(RecordVerification.objects.filter(content_type=ct, object_id=sys_pk).values())
    pg.goto(BASE + r('phone_system_detail', org.pk, sys_pk), wait_until='networkidle')
    btn = pg.locator('#main-content .c360-verif__form button[type="submit"]').first
    fv = fl['verify'] = {'button': btn.count()}
    if btn.count():
        btn.click()
        pg.wait_for_load_state('networkidle')
        v = RecordVerification.objects.filter(content_type=ct, object_id=sys_pk).first()
        fv.update(status=v and v.status, verified_by=v and v.verified_by_id == user.pk,
                  badge=pg.locator(f'#main-content [data-verification$=":{sys_pk}"]').first.get_attribute('data-status')
                  if pg.locator(f'#main-content [data-verification$=":{sys_pk}"]').count() else None,
                  url_after=pg.url)
        pg.screenshot(path=os.path.join(OUT, 'flow-verify.png'))
        # Restore the previous verification state.
        RecordVerification.objects.filter(content_type=ct, object_id=sys_pk).delete()
        for row in before:
            RecordVerification.objects.create(**row)
    fv['errors'] = list(errors)
    fv['ok'] = fv.get('status') == 'verified' and fv.get('verified_by') and not errors

    # 116.11 critical instructions on the ticket page and the new-ticket form;
    # 116.24 Customer context in the Service Intelligence panel.
    from psa.models import Ticket
    errors.clear()
    num = Ticket.objects.filter(organization=org, subject=POLICY_TICKET).values_list('ticket_number', flat=True).first()
    ft = fl['ticket_policy_and_context'] = {'ticket': num}
    if num:
        pg.goto(BASE + reverse('psa:ticket_detail', args=[num]), wait_until='networkidle')
        alert = pg.locator('#main-content .c360-policy-alert')
        ft['policy_alert'] = alert.count()
        ft['policy_alert_text'] = alert.first.inner_text()[:160] if alert.count() else ''
        panel = pg.locator('#serviceIntelligencePanel [data-bs-target="#serviceIntelligenceBody"]')
        ft['si_panel'] = panel.count()
        if panel.count():
            panel.first.click()
            try:
                pg.wait_for_function("() => { const b = document.querySelector('[data-si-panel-body]');"
                                     " return b && !b.querySelector('[data-si-panel-status]'); }", timeout=15000)
                body = pg.locator('[data-si-panel-body]').inner_text()
                ft['customer_context_section'] = 'Customer context' in body
            except Exception as exc:  # noqa: BLE001
                ft['customer_context_section'] = f'panel did not load: {exc}'[:200]
            pg.wait_for_timeout(300)
            lay, con = pg.evaluate(LAYOUT_JS), pg.evaluate(CONTRAST_JS)
            ft['panel_open_overflow'], ft['panel_open_off'] = lay['overflow'], lay['off_count']
            ft['panel_open_low_contrast'] = con['bad'][:5]
            pg.screenshot(path=os.path.join(OUT, 'flow-ticket-panel.png'), full_page=True)
    pg.goto(BASE + reverse('psa:ticket_create'), wait_until='networkidle')
    client = pg.locator('select[name="client"]')
    ft['new_ticket_client_select'] = client.count()
    if client.count() and pg.locator('#c360-policy-notice').count():
        client.select_option(str(org.pk))
        try:
            pg.wait_for_function("() => document.getElementById('c360-policy-notice').innerText.trim().length > 0",
                                 timeout=10000)
            ft['new_ticket_notice'] = pg.locator('#c360-policy-notice').inner_text()[:160]
        except Exception as exc:  # noqa: BLE001
            ft['new_ticket_notice'] = ''
            ft['new_ticket_notice_error'] = str(exc)[:200]
        pg.screenshot(path=os.path.join(OUT, 'flow-new-ticket-notice.png'))
    ft['errors'] = list(errors)
    ft['ok'] = bool(ft.get('policy_alert') and ft.get('customer_context_section') is True and ft.get('new_ticket_notice')
                    and ft.get('panel_open_overflow', 0) <= 1 and not ft.get('panel_open_off')
                    and not ft.get('panel_open_low_contrast') and not errors)

    for name, res in fl.items():
        if not res.get('ok'):
            failures.append((f'flow:{name}', [json.dumps(res, default=str)[:400]]))


run()
with open(os.path.join(OUT, 'report.json'), 'w') as fh:
    json.dump(report, fh, indent=1, default=str)
print(f"pages checked: {len(report['pages'])}; with problems: "
      f"{sum(1 for v in report['pages'].values() if v['problems'])}; missing demo rows: {report['missing']}")
print('flows:', json.dumps({k: v.get('ok') for k, v in report['flows'].items()}))
for what, probs in failures[:80]:
    print('FAIL', what, ' | '.join(probs)[:500])
sys.exit(1 if failures else 0)
