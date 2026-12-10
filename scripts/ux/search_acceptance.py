"""Search acceptance pass (Batch 3, roadmap 113.25–113.30).

Drives the search page and the Ctrl+K palette in headless Chromium against an
isolated demo instance (never a deployment), with the checks of
scripts/ux/acceptance_lib.py (no page or console errors, no sideways scroll,
no control off screen, WCAG 2.2 AA text contrast) and these flows:

- a folder path ("Network/Firewalls/Site A") finds the document in that
  nested folder and the result shows the path;
- a word from a document's body finds it, with the matched words highlighted
  and its related records (asset, ticket, Customer 360);
- an alias ("fw") finds the firewall asset; a short ticket number ("#N")
  lists that ticket first;
- the palette shows the snippet and related records for a body match;
- phone width (390 px): the results stack without sideways scroll;
- a customer (portal) user searching a word only another customer's document
  holds gets no result, no count and no snippet.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8137 --insecure &   # the same DEMO_DIR
    SEARCH_BASE=http://127.0.0.1:8137 python scripts/ux/search_acceptance.py <output dir>

Adds to the demo copy, if missing: a Network / Firewalls / Site A folder
chain at Northwind Logistics with one document in it, linked to a firewall
asset and cited by a ticket, and one document at another customer holding a
word only it has. Writes <output dir>/report.json and the screenshots, prints
a summary and exits 1 on any failure.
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
from acceptance_lib import CONTRAST_JS, LAYOUT_JS, Run, layout_problems, make_session, new_page  # noqa: E402

from assets.models import Asset, Relationship  # noqa: E402
from core.models import Organization  # noqa: E402
from docs.models import Document, DocumentCategory  # noqa: E402
from psa.models import Ticket, TicketKBLink  # noqa: E402

BASE = os.environ.get('SEARCH_BASE', 'http://127.0.0.1:8137')
OUT = sys.argv[1]
User = get_user_model()
NORTHWIND = Organization.objects.get(name='Northwind Logistics')
OTHER = Organization.objects.exclude(pk=NORTHWIND.pk).filter(is_active=True, parent__isnull=True).first()
admin = User.objects.get(username='demo.tech')


def folder(org, name, parent=None):
    from django.utils.text import slugify
    c, _ = DocumentCategory.objects.get_or_create(organization=org, slug=slugify(f'{name}-{parent.pk if parent else 0}'),
                                                  defaults={'name': name, 'parent': parent})
    return c


net = folder(NORTHWIND, 'Network')
fws = folder(NORTHWIND, 'Firewalls', net)
site = folder(NORTHWIND, 'Site A', fws)
doc, _ = Document.objects.get_or_create(
    organization=NORTHWIND, slug='edge-firewall-runbook-site-a',
    defaults={'title': 'Edge firewall runbook', 'category': site, 'is_published': True, 'created_by': admin,
              'body': '<p>Failover steps for the edge pair at the warehouse. After a firmware update, '
                      're-apply the outbound NAT rules and confirm the IPsec tunnel to head office '
                      'comes back before closing the change.</p>'})
fw, _ = Asset.objects.get_or_create(
    organization=NORTHWIND, name='NW-EDGE-FW1',
    defaults={'asset_type': 'firewall', 'hostname': 'edge-fw1.northwind.local', 'serial_number': 'FGT60F-NW0042',
              'ip_address': '10.20.0.1', 'manufacturer': 'Fortinet', 'model': 'FortiGate 60F'})
Relationship.objects.get_or_create(organization=NORTHWIND, source_type='asset', source_id=fw.pk,
                                   target_type='document', target_id=doc.pk, relation_type='documents')
ticket = Ticket.objects.filter(organization=NORTHWIND).order_by('-created_at').first()
if ticket and not TicketKBLink.objects.filter(ticket=ticket, article=doc).exists():
    TicketKBLink.objects.create(ticket=ticket, article=doc)
if ticket and not ticket.related_asset_id:
    Ticket.objects.filter(pk=ticket.pk).update(related_asset=fw)
secret_doc, _ = Document.objects.get_or_create(
    organization=OTHER, slug='other-customer-quarantine-note',
    defaults={'title': 'Mail quarantine note', 'is_published': True, 'is_client_visible': True,
              'body': 'Only this customer has the word marsupialgate in a document.'})
portal = (User.objects.filter(memberships__organization=NORTHWIND, profile__user_type='org_user',
                              is_superuser=False).exclude(username__startswith='demo.tech').first())

run = Run(OUT)


def check(pg, errors, key, shot, root='#main-content'):
    lay = pg.evaluate(LAYOUT_JS, root)
    con = pg.evaluate(CONTRAST_JS, root)
    problems = layout_problems(lay, con, errors)
    pg.screenshot(path=os.path.join(OUT, shot), full_page=False)
    return problems


def search_page(browser, user, q, width=1366, org=NORTHWIND):
    key = make_session(user, org)
    ctx, pg, errors = new_page(browser, BASE, key, width)
    resp = pg.goto(f'{BASE}/core/search/?q={q}', wait_until='networkidle')
    return ctx, pg, errors, resp


def flow(name, fn):
    try:
        problems = fn()
    except Exception as exc:  # noqa: BLE001
        problems = [f'exception: {exc}'[:300]]
    run.report['flows'][name] = {'ok': not problems, 'problems': problems}
    if problems:
        run.failures.append((name, problems))
    print(('FAIL ' if problems else 'ok   ') + name + (f' {problems}' if problems else ''))


with sync_playwright() as p:
    browser = p.chromium.launch()

    def folder_path():
        from urllib.parse import quote
        ctx, pg, errors, resp = search_page(browser, admin, quote('Network/Firewalls/Site A'))
        probs = [] if resp.status == 200 else [f'status {resp.status}']
        html = pg.content()
        if 'Edge firewall runbook' not in html:
            probs.append('document not found by folder path')
        if 'Network / Firewalls / Site A' not in html:
            probs.append('folder path not shown')
        pg.locator('.search-hit', has_text='Edge firewall runbook').first.scroll_into_view_if_needed()
        probs += check(pg, errors, 'folder', 'search-folder-path.png')
        ctx.close()
        return probs

    def body_match():
        ctx, pg, errors, resp = search_page(browser, admin, 'ipsec+tunnel')
        probs = [] if resp.status == 200 else [f'status {resp.status}']
        hit = pg.locator('.search-hit', has_text='Edge firewall runbook')
        if not hit.count():
            return probs + ['body words did not find the document']
        text = hit.first.inner_text()
        if 'IPsec' not in hit.first.locator('mark').all_inner_texts():
            probs.append('matched word not highlighted')
        for want in ('NW-EDGE-FW1', 'Customer 360'):
            if want not in text:
                probs.append(f'related {want} missing')
        hit.first.scroll_into_view_if_needed()
        probs += check(pg, errors, 'body', 'search-body-snippet-related.png')
        ctx.close()
        return probs

    def alias_and_ticket():
        probs = []
        ctx, pg, errors, resp = search_page(browser, admin, 'fw')
        if 'NW-EDGE-FW1' not in pg.content():
            probs.append('alias fw did not find the firewall')
        probs += check(pg, errors, 'alias', 'search-alias-fw.png')
        ctx.close()
        if ticket:
            n = int(ticket.ticket_number.rsplit('-', 1)[1])
            ctx, pg, errors, resp = search_page(browser, admin, f'%23{n}')
            first = pg.locator('#search-tickets .search-hit').first
            if not first.count() or ticket.ticket_number not in first.inner_text():
                probs.append(f'#{n} did not list {ticket.ticket_number} first')
            probs += check(pg, errors, 'ticket', 'search-ticket-number.png')
            ctx.close()
        return probs

    def palette():
        key = make_session(admin, NORTHWIND)
        ctx, pg, errors = new_page(browser, BASE, key, 1366)
        pg.goto(f'{BASE}/', wait_until='networkidle')
        pg.keyboard.press('Control+k')
        pg.wait_for_selector('.cmdk input', timeout=10000)
        pg.keyboard.type('nat rules')
        pg.wait_for_selector('.cmdk__opt-snippet', timeout=15000)
        pg.wait_for_timeout(400)
        probs = []
        opt = pg.locator('.cmdk__opt', has_text='Edge firewall runbook')
        if not opt.count():
            probs.append('palette did not list the document')
        else:
            t = opt.first.inner_text()
            if 'NAT rules' not in t:
                probs.append('palette snippet missing')
            if 'NW-EDGE-FW1' not in t:
                probs.append('palette related asset missing')
            if 'Network / Firewalls / Site A' not in t:
                probs.append('palette folder path missing')
        if errors:
            probs.append(f'errors {errors[:3]}')
        pg.screenshot(path=os.path.join(OUT, 'palette-snippet-related.png'))
        ctx.close()
        return probs

    def phone():
        ctx, pg, errors, resp = search_page(browser, admin, 'firewall', width=390)
        probs = check(pg, errors, 'phone', 'search-phone-390.png')
        ctx.close()
        return probs

    def portal_boundary():
        if not portal:
            return ['no portal user on the demo copy']
        ctx, pg, errors, resp = search_page(browser, portal, 'marsupialgate')
        html = pg.content()
        probs = []
        if 'Mail quarantine note' in html or 'Only this customer' in html:
            probs.append('another customer\'s document or snippet shown')
        if '/core/search/' in pg.url and 'Found <strong>0</strong>' not in html:
            probs.append('count is not 0')
        # A portal user is sent to the portal (the staff search page is not
        # theirs); the palette's search endpoint answers them nothing either.
        r = pg.request.get(f'{BASE}/core/palette/search.json', headers={'X-Palette-Query': 'marsupialgate'})
        if r.status == 200 and 'marsupialgate' in r.text().lower().replace('"q"', ''):
            probs.append('palette returned the other customer\'s record')
        run.report['flows_notes'] = {'portal_landing': pg.url, 'palette_status': r.status}
        pg.screenshot(path=os.path.join(OUT, 'search-portal-boundary.png'))
        ctx.close()
        return probs

    flow('folder path finds nested document and shows the path', folder_path)
    flow('body words, highlight and related records', body_match)
    flow('alias and ticket number', alias_and_ticket)
    flow('palette snippet, folder and related', palette)
    flow('phone 390 px', phone)
    flow('portal user: no other customer result, count or snippet', portal_boundary)
    browser.close()

sys.exit(run.finish())
