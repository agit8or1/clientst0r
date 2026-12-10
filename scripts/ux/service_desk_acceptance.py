"""Service desk acceptance pass (Batch 3, roadmap 113.18 - 113.24).

Drives the ticket list's split workspace, drafts, the changed-meanwhile hold,
bulk actions with preview and results, the Queues page and the dispatch
console's shared filters in headless Chromium against an isolated demo
instance (never a deployment), with the layout / contrast / error checks of
scripts/ux/acceptance_lib.py, at 1280 px and 390 px (Default Blue, light).

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8133 --insecure &   # the same DEMO_DIR
    DESK_BASE=http://127.0.0.1:8133 python scripts/ux/service_desk_acceptance.py <output dir>

Writes rows only to the demo copy (a colleague's note to trigger the hold, the
replies, time and priority changes the flows make). Exits 1 on any failure.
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
from acceptance_lib import Run, make_session, new_page, set_theme  # noqa: E402

from psa.models import Ticket, TicketComment, TicketPriority  # noqa: E402
from psa.my_work import open_q  # noqa: E402

BASE = os.environ.get('DESK_BASE', 'http://127.0.0.1:8133')
OUT = sys.argv[1]
User = get_user_model()
admin = User.objects.get(username='demo.tech')
colleague = User.objects.filter(username='demo.ipatel').first() or User.objects.exclude(pk=admin.pk).filter(
    is_superuser=True).first()
set_theme(admin, 'default')
run = Run(OUT)
LIST = '/psa/'


def flow_split(browser):
    key = make_session(admin, global_view=True)
    ctx, pg, errors = new_page(browser, BASE, key, 1280)
    pg.goto(BASE + LIST, wait_until='networkidle')
    pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
    run.visit(pg, errors, BASE, 'ticket-list', LIST + '?queue=open', 'default', 1280)
    res = {'ok': True}
    pg.click('[data-desk-split-toggle]')
    pg.wait_for_selector('[data-desk-pane]', timeout=15000)
    rows = pg.locator('tr[data-pane-url]')
    res['rows'] = rows.count()
    first = pg.locator('tr.is-selected').get_attribute('data-ticket')
    res['first'] = first
    res['url_has_ticket'] = f't={first}' in pg.url
    run.check_state(pg, errors, 'split/default@1280', shot='split-view-1280.png')
    # Reply draft + time draft, then move away with j and back with k.
    pg.fill('[data-desk-body]', 'Draft that must survive switching tickets')
    pg.fill('[data-desk-time] [name=minutes]', '25')
    pg.fill('[data-desk-time] [name=notes]', 'Checked the spooler')
    pg.wait_for_timeout(1200)
    pg.locator('tr.is-selected').focus()
    pg.keyboard.press('j')
    pg.wait_for_function(f"() => document.querySelector('[data-desk-pane]') && "
                         f"document.querySelector('[data-desk-pane]').dataset.deskPane !== '{first}'", timeout=15000)
    second = pg.locator('tr.is-selected').get_attribute('data-ticket')
    res['moved_to'] = second
    pg.keyboard.press('k')
    pg.wait_for_function(f"() => document.querySelector('[data-desk-pane]') && "
                         f"document.querySelector('[data-desk-pane]').dataset.deskPane === '{first}'", timeout=15000)
    res['reply_draft_back'] = pg.input_value('[data-desk-body]') == 'Draft that must survive switching tickets'
    res['time_draft_back'] = (pg.input_value('[data-desk-time] [name=minutes]') == '25'
                              and pg.input_value('[data-desk-time] [name=notes]') == 'Checked the spooler')
    # Reload: split still on, same ticket, drafts still there.
    pg.reload(wait_until='networkidle')
    pg.wait_for_selector('[data-desk-pane]', timeout=15000)
    res['after_reload_ticket'] = pg.locator('tr.is-selected').get_attribute('data-ticket') == first
    res['after_reload_reply'] = pg.input_value('[data-desk-body]') == 'Draft that must survive switching tickets'
    res['after_reload_time'] = pg.input_value('[data-desk-time] [name=minutes]') == '25'

    # Someone else adds a note meanwhile: sending is held with who / what / when.
    t = Ticket.objects.get(ticket_number=first)
    # Earlier runs on the same demo copy may have posted the same text: compare counts.
    posted_before = TicketComment.objects.filter(ticket=t, body='Draft that must survive switching tickets').count()
    TicketComment.objects.create(ticket=t, author=colleague, body='Customer called: printer is back', is_internal=True)
    pg.click('[data-desk-reply] button[type=submit]')
    pg.wait_for_selector('[data-desk-changes]:not([hidden]) [data-desk-choice="send"]', timeout=15000)
    text = pg.inner_text('[data-desk-changes]')
    res['hold_lists_change'] = 'printer is back' in text and (colleague.first_name or colleague.username) in text
    res['not_posted_yet'] = TicketComment.objects.filter(
        ticket=t, body='Draft that must survive switching tickets').count() == posted_before
    # The browser logs the held submit's expected 409 answer as a console error.
    errors[:] = [e for e in errors if 'status of 409' not in e]
    run.check_state(pg, errors, 'split-conflict/default@1280', shot='split-changed-meanwhile-1280.png')
    pg.click('[data-desk-choice="edit"]')
    pg.click('[data-desk-reply] button[type=submit]')
    pg.wait_for_timeout(2500)
    res['posted_after_keep_editing'] = TicketComment.objects.filter(
        ticket=t, body='Draft that must survive switching tickets').count() == posted_before + 1
    time_before = t.time_entries.filter(duration_minutes=25, notes='Checked the spooler').count()
    pg.click('[data-desk-time] button[type=submit]')
    pg.wait_for_timeout(2000)
    res['time_logged'] = t.time_entries.filter(duration_minutes=25, notes='Checked the spooler').count() == time_before + 1
    res['time_draft_cleared'] = pg.evaluate(
        "() => Object.keys(localStorage).filter(k => k.startsWith('desk-time:')).length") == 0
    res['errors'] = list(errors)
    res['ok'] = all(v for k, v in res.items() if k not in ('ok', 'rows', 'first', 'moved_to', 'errors')) \
        and not errors and res['rows'] > 1
    run.flow('split_workspace', res)
    ctx.close()


def flow_bulk(browser):
    key = make_session(admin, global_view=True)
    ctx, pg, errors = new_page(browser, BASE, key, 1280)
    pg.goto(BASE + LIST + '?queue=open', wait_until='networkidle')
    picks = pg.locator('[data-bulk-pick]')
    nums = [picks.nth(i).get_attribute('value') for i in range(3)]
    for i in range(3):
        picks.nth(i).check()
    used = set(Ticket.objects.filter(ticket_number__in=nums).values_list('priority_id', flat=True))
    pri = TicketPriority.objects.exclude(pk__in=used).order_by('sort_order').first()
    before = {n: Ticket.objects.get(ticket_number=n).priority_id for n in nums}
    pg.select_option('[data-bulk-action]', 'priority')
    pg.select_option('#bulkPriority', str(pri.pk))
    pg.click('[data-bulk-preview]')
    pg.wait_for_selector('#bulkRows')
    res = {'preview_rows': pg.locator('[data-bulk-row]').count()}
    res['nothing_changed_yet'] = all(Ticket.objects.get(ticket_number=n).priority_id == before[n] for n in nums)
    run.check_state(pg, errors, 'bulk-preview/default@1280', shot='bulk-preview-1280.png')
    changes = pg.locator('[data-bulk-row][data-outcome="change"]').count()
    if changes:
        pg.click('#bulkConfirm')
        pg.wait_for_selector('#bulkRows')
        res['results'] = {o: pg.locator(f'[data-bulk-row][data-outcome="{o}"]').count()
                          for o in ('changed', 'skipped', 'failed')}
        res['applied'] = all(Ticket.objects.get(ticket_number=n).priority_id == pri.pk for n in nums)
        run.check_state(pg, errors, 'bulk-results/default@1280', shot='bulk-results-1280.png')
    res['errors'] = list(errors)
    res['ok'] = res['preview_rows'] == 3 and res['nothing_changed_yet'] and changes == 3 and res['applied'] \
        and res['results']['changed'] == 3 and not errors
    run.flow('bulk_preview_results', res)
    ctx.close()


def flow_pages(browser):
    key = make_session(admin, global_view=True)
    ctx, pg, errors = new_page(browser, BASE, key, 1280)
    run.visit(pg, errors, BASE, 'queues', '/psa/queues/', 'default', 1280)
    run.visit(pg, errors, BASE, 'ticket-list-sla', LIST + '?sla=at_risk', 'default', 1280)
    run.visit(pg, errors, BASE, 'dispatch-sla', '/psa/dispatch/?sla=at_risk', 'default', 1280)
    ctx.close()


def flow_phone(browser):
    key = make_session(admin, global_view=True)
    ctx, pg, errors = new_page(browser, BASE, key, 390)
    pg.goto(BASE + LIST, wait_until='networkidle')
    pg.evaluate("() => { try { localStorage.setItem('desk-split', '1'); } catch (e) {} }")
    run.visit(pg, errors, BASE, 'ticket-list', LIST + '?queue=open', 'default', 390)
    res = {'toggle_hidden': not pg.locator('[data-desk-split-toggle]').is_visible(),
           'pane_hidden': not pg.locator('[data-desk-pane-wrap]').is_visible(),
           'overflow': pg.evaluate('() => document.documentElement.scrollWidth - innerWidth')}
    pg.screenshot(path=os.path.join(OUT, 'ticket-list-phone-390.png'))
    pg.locator('tr[data-pane-url]').first.scroll_into_view_if_needed()
    pg.screenshot(path=os.path.join(OUT, 'ticket-list-phone-rows-390.png'))
    link = pg.locator('tr[data-pane-url] a.ui-primary-cell').first
    href = link.get_attribute('href')
    link.click()
    pg.wait_for_load_state('networkidle')
    res['row_opens_ticket_page'] = pg.url.endswith(href) or href in pg.url
    res['errors'] = list(errors)
    res['ok'] = res['toggle_hidden'] and res['pane_hidden'] and res['overflow'] <= 1 and res['row_opens_ticket_page']
    run.flow('phone_fallback', res)
    ctx.close()


with sync_playwright() as p:
    browser = p.chromium.launch()
    for f in (flow_pages, flow_split, flow_bulk, flow_phone):
        try:
            f(browser)
        except Exception as exc:  # noqa: BLE001
            run.flow(f.__name__, {'ok': False, 'exception': repr(exc)[:500]})
    browser.close()
sys.exit(run.finish())
