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

Standards and the customer switcher (116.7, 116.33), in both themes at 390 and
1280 px: the quote and the requisition with a line that conflicts with the
customer's laptop standard (seeded by seed_si.py: a prohibited Acer laptop),
detail and edit pages, opened in Global View as a technician does (they belong
to the MSP, the customer is their client), each showing the standards warning
that names the prohibited product (checked for layout and contrast); and the
customer switcher opened as demo.cmorgan, whose client scope is two customers,
listing exactly the customers that user may open and no Global View (the open
menu checked too).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings DEMO_PORT=8095
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>:<dnspython>
    python manage.py runserver 127.0.0.1:8095 --insecure &   # the same DEMO_DIR
    python scripts/demo/seed_c360.py && python scripts/demo/seed_si.py   # once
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
from django.urls import reverse  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import (  # noqa: E402
    CONTRAST_JS, LAYOUT_JS, LIGHT_DARK, THEMES, WIDTHS, SI_PANEL_BUTTON, Run, flow_scoped_switcher,
    flow_standards_warning, make_session, new_page, open_si_panel)
from acceptance_lib import set_theme as lib_set_theme  # noqa: E402

from core.models import Organization  # noqa: E402
from customer360 import models as M  # noqa: E402
from customer360.sections import all_sections  # noqa: E402

QUICK = os.environ.get('C360_ACCEPT_QUICK') == '1'
BASE = f"http://127.0.0.1:{os.environ.get('DEMO_PORT', '8095')}"
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
SEARCH_TERM = 'SIP'
POLICY_TICKET = 'Dock 4 scanner keeps dropping off Wi-Fi'  # seed_c360.py: requester not authorized (116.11)  # a seeded phone trunk / system value (scripts/demo/seed_c360.py)

User = get_user_model()
user = User.objects.get(username='demo.tech')
org = Organization.objects.get(name='Northwind Logistics')
original_theme = user.profile.theme
# 116.7 / 116.33 (scripts/demo/seed_si.py): a quote and a requisition with a
# prohibited Acer laptop line; a technician whose client scope is two customers.
STANDARDS_TITLE = 'Dispatch office laptops — 2 seats'
scoped = User.objects.filter(username='demo.cmorgan').first()
scoped_theme = scoped.profile.theme if scoped else None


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
        'reconciliation': r('reconciliation', o), 'reconciliation-all': r('reconciliation', o) + '?status=all',
        'intelligence': r('intelligence', o), 'intelligence-onsite': r('intelligence', o) + '?kind=onsite',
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


def standards_pages():
    """(name, path) of the quote and requisition pages with a standards
    conflict; missing seed rows are reported, never skipped silently."""
    from psa.models import PurchaseRequisition, Quote
    out = []
    quote = Quote.objects.filter(client_org=org, title=STANDARDS_TITLE).first()
    pr = PurchaseRequisition.objects.filter(client_org=org, title=STANDARDS_TITLE).first()
    if quote is None:
        report['missing'].append('standards-quote (seed_si.py)')
    else:
        out += [('quote', reverse('psa:quote_detail', args=[quote.pk])),
                ('quote-edit', reverse('psa:quote_edit', args=[quote.pk]))]
    if pr is None:
        report['missing'].append('standards-requisition (seed_si.py)')
    else:
        out += [('requisition', reverse('psa:requisition_detail', args=[pr.pk])),
                ('requisition-edit', reverse('psa:requisition_edit', args=[pr.pk]))]
    return out


def customer_tabs():
    base = reverse('accounts:organization_detail', args=[org.pk])
    return {f'tab-{s.key}': f'{base}?tab={s.key}' for s in all_sections() if s.show_tab}


def session():
    return make_session(user, org)


def set_theme(name):
    lib_set_theme(user, name)


RUN = Run(OUT)
report = RUN.report
failures = RUN.failures


def panel_open(pg, errors, theme, width):
    """The ticket page with its Service Intelligence panel open (Customer
    context, 116.24): the panel body loads on open, so check it again."""
    key = f'ticket-si-panel/{theme}@{width}'
    errors.clear()
    problem = open_si_panel(pg)
    if problem:
        report['pages'][key] = {'path': pg.url, 'status': 200, 'signed_in': True, 'errors': list(errors),
                                'problems': [problem]}
        failures.append((key, [problem]))
        return
    body = pg.locator('[data-si-panel-body]').inner_text()
    res = RUN.check_state(pg, errors, key,
                          shot=(pg.locator('#serviceIntelligencePanel'), f'ticket-si-panel-{theme}-{width}.png'),
                          extra_problems=[] if 'Customer context' in body else ['Customer context section missing'])
    res['customer_context'] = 'Customer context' in body


def visit(pg, errors, name, path, theme, width, shot=True):
    return RUN.visit(pg, errors, BASE, name, path, theme, width, shot=shot)



def run():
    pages, missing = build_pages()
    report['missing'] = missing
    tabs = customer_tabs()
    key = session()
    with sync_playwright() as p:
        browser = p.chromium.launch()

        def page_at(width):
            return new_page(browser, BASE, key, width)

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
            # 4. Standards conflict warnings on the quote and requisition (116.7) and the
            #    customer switcher for a scoped technician (116.33), both themes and widths.
            std_pages = standards_pages()
            if not std_pages:
                failures.append(('flow:standards', ['no quote or requisition with a standards conflict']))
            if scoped is None:
                report['missing'].append('demo.cmorgan (seed_si.py)')
                failures.append(('flow:switcher-scoped', ['no scoped technician demo.cmorgan']))
            global_key = make_session(user, global_view=True)
            scoped_key = make_session(scoped, org) if scoped else None
            for theme in LIGHT_DARK:
                set_theme(theme)
                if scoped:
                    lib_set_theme(scoped, theme)
                for w in WIDTHS:
                    tag = f'{theme}@{w}'
                    ctx, pg, errors = new_page(browser, BASE, global_key, w)
                    for name, path in std_pages:
                        visit(pg, errors, f'standards-{name}', path, theme, w)
                    flow_standards_warning(RUN, pg, errors, BASE, tag,
                                           [(n, p) for n, p in std_pages if not n.endswith('-edit')])
                    ctx.close()
                    if scoped_key:
                        ctx, pg, errors = new_page(browser, BASE, scoped_key, w)
                        flow_scoped_switcher(RUN, pg, errors, BASE, tag, scoped)
                        ctx.close()
        finally:
            set_theme(original_theme)
            if scoped is not None:
                lib_set_theme(scoped, scoped_theme)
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
        ft['si_panel'] = pg.locator(SI_PANEL_BUTTON).count()
        if ft['si_panel']:
            problem = open_si_panel(pg)
            ft['customer_context_section'] = problem or (
                'Customer context' in pg.locator('[data-si-panel-body]').inner_text())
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
sys.exit(RUN.finish())
