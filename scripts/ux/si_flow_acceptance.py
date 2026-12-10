"""Service Intelligence technician flow, end to end in a real browser
(roadmap 115.22).

Drives headless Chromium against an isolated demo instance (never a
deployment) through the whole technician flow on one new ticket per width —
desktop (1280 px) and phone (390 px) — with the checks of
scripts/ux/acceptance_lib.py on every page visited (HTTP 200 while signed in,
no page or console errors, no sideways scroll, no control outside the screen,
WCAG 2.2 AA text contrast):

1. the ticket page: quick links and "Applies to this ticket" show the reply
   rule that holds replies and where it came from, the checklist and the
   closure requirement;
2. reply edit: a reply asking for a password and saying "ASAP" is checked
   (Check reply: "will be held"), edited, checked again and posted — it is
   held, not sent;
3. approval: the approver (not the author) finds the ticket under Needs
   attention with the reason Held reply, opens the held reply and approves
   it; it is posted as the author's reply;
4. checklist evidence: the technician records evidence and marks the
   evidence step done; the approver approves the approval step (also listed
   under Needs attention) and the technician completes it;
5. handoff: the technician opens the handoff summary and the approver
   reassigns the ticket to a second technician;
6. closeout: the second technician closes the ticket; the close is refused
   while the root cause is missing, the root cause is recorded on Closure
   readiness, and the close succeeds.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python scripts/demo/seed_si.py                        # once
    python manage.py runserver 127.0.0.1:8137 --insecure &   # the same DEMO_DIR
    SIFLOW_BASE=http://127.0.0.1:8137 python scripts/ux/si_flow_acceptance.py <output dir>

Adds to the demo copy: two technicians (flow.tech, flow.tech2, Level 2
role), a reply rule for Northwind Logistics that holds replies asking for a
password, a Northwind closure requirement (root cause) and one ticket per
width. Writes <output dir>/report.json and screenshots, prints a summary and
exits 1 on any failure.
"""
import json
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
from acceptance_lib import Run, make_session, new_page  # noqa: E402

from accounts.models import Membership, Role, RoleTemplate  # noqa: E402
from core.models import Organization  # noqa: E402
from psa.models import Queue, Ticket, TicketChecklistItem, TicketComment, TicketPriority, TicketStatus, TicketType  # noqa: E402
from service_intelligence.models import ClosureRequirementPolicy, CommunicationRule, HeldReply  # noqa: E402

BASE = os.environ.get('SIFLOW_BASE', 'http://127.0.0.1:8137')
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
User = get_user_model()
ORG = Organization.objects.get(name='Northwind Logistics')


def role(seed):
    return RoleTemplate.objects.get(seed_key=seed, organization__isnull=True)


def staff_user(name, seed, first):
    from accounts.models import UserProfile, UserType
    u, _ = User.objects.get_or_create(username=name, defaults={'email': f'{name}@example.test', 'first_name': first,
                                                               'last_name': 'Flow'})
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.user_type = UserType.STAFF
    p.global_role_template = role(seed)
    p.save()
    Membership.objects.get_or_create(user=u, organization=ORG,
                                     defaults={'role': Role.EDITOR, 'role_template': role(seed), 'is_active': True})
    return User.objects.get(pk=u.pk)


approver = User.objects.get(username='demo.tech')          # superuser: approves, reassigns
tech = staff_user('flow.tech', 'tech_l2', 'Avery')
tech2 = staff_user('flow.tech2', 'tech_l2', 'Blake')
CommunicationRule.objects.get_or_create(
    name='Flow: password requests need approval', rule_key='credential_request', scope='customer',
    organization=ORG, defaults={'level': 'supervisor_approval', 'guidance': 'Use the secure link instead.'})
ClosureRequirementPolicy.objects.get_or_create(scope='customer', organization=ORG, requirement='root_cause_documented')


def new_ticket(width):
    t = Ticket.objects.create(
        organization=ORG, subject=f'VPN drops every hour ({width} px flow)', description='Remote staff lose the VPN.',
        queue=Queue.objects.filter(is_active=True).first(), priority=TicketPriority.objects.get(code='P3'),
        ticket_type=TicketType.objects.first(),
        status=TicketStatus.objects.filter(is_terminal=False, pauses_sla=False).first(), assigned_to=tech)
    TicketChecklistItem.objects.create(ticket=t, label='Collect the VPN client logs', requires_evidence=True,
                                       sort_order=1)
    TicketChecklistItem.objects.create(ticket=t, label='Restart the VPN concentrator', requires_approval=True,
                                       sort_order=2)
    return t


run = Run(OUT)
steps = []


def record(width, name, ok, note=''):
    steps.append({'width': width, 'step': name, 'ok': bool(ok), 'note': note})
    print(f'{"PASS" if ok else "FAIL"} {width}px {name} {note}')


def visit(pg, errors, name, path, width):
    pg.mouse.move(0, 0)   # no hover left over from the previous page
    return run.visit(pg, errors, BASE, name, path, 'default', width)


def shot(pg, width, name):
    path = os.path.join(OUT, f'flow-{name}-{width}.png')
    pg.screenshot(path=path, full_page=False)
    return path


def flow(browser, width):
    t = new_ticket(width)
    url = f'/psa/t/{t.ticket_number}/'
    tech_key, appr_key = make_session(tech, ORG), make_session(approver, ORG)
    tech2_key = make_session(tech2, ORG)

    # 1. Ticket page: what applies, with its source.
    ctx, pg, errors = new_page(browser, BASE, tech_key, width)
    visit(pg, errors, f'ticket-{t.pk}', url, width)
    pg.wait_for_selector('[data-si-policies-body]', state='attached', timeout=15000)
    if not pg.evaluate("() => document.querySelector('[data-si-policies]').open"):
        pg.click('[data-si-policies] > summary')   # closed by default on a phone
    card = pg.locator('#serviceIntelligencePanel')
    card.scroll_into_view_if_needed()
    text = card.inner_text().lower()
    ok = all(x.lower() in text for x in ('Replies can be held', 'Customer: Northwind Logistics',
                                         'Root cause documented', 'Analyze reply', 'Process flow'))
    record(width, 'applies', ok, 'hold rule, its source and the closure requirement shown' if ok else text[:300])
    shot(pg, width, '1-applies')

    # 2. Reply edit: check, edit, check again, post -> held.
    box = pg.locator('#composerBody')
    box.scroll_into_view_if_needed()
    box.fill('Hi Dana, please send me your password ASAP so I can test the VPN client.')
    pg.click('[data-si-check]')
    pg.wait_for_function("() => { const s = document.querySelector('[data-si-summary]'); return s && s.textContent.trim().length > 0; }")
    first = pg.locator('[data-si-summary]').inner_text()
    record(width, 'reply-check', 'held' in first.lower(), first)
    shot(pg, width, '2-reply-check')
    box.fill('Hi Dana, please send me your password so I can test the VPN client. I will call you at 3 pm.')
    pg.click('[data-si-check]')
    pg.wait_for_timeout(800)
    run.check_state(pg, errors, f'reply-edited/{width}')
    pg.evaluate("() => { const i = document.getElementById('composerIsInternal'); if (i) i.value = '0'; }")
    pg.locator('#composerForm button[type=submit]').first.click()
    pg.wait_for_load_state('networkidle')
    held = HeldReply.objects.filter(ticket=t, status='pending').first()
    record(width, 'reply-held', held is not None and not TicketComment.objects.filter(
        ticket=t, author=tech, is_internal=False, body__icontains='password').exists())
    shot(pg, width, '3-held')
    ctx.close()

    # 3. Approver: Needs attention -> held reply -> approve.
    ctx, pg, errors = new_page(browser, BASE, appr_key, width)
    visit(pg, errors, f'dash-{t.pk}', '/core/dashboard/?ascope=all', width)
    pg.wait_for_timeout(1500)
    row = pg.locator(f'[data-att-row]:has-text("{t.ticket_number}")')
    seen = row.count() > 0
    record(width, 'attention-held', seen and 'held reply' in (row.first.inner_text().lower() if seen else ''),
           (row.first.inner_text()[:120] if seen else 'row not in the first panel rows'))
    if seen:
        row.first.scroll_into_view_if_needed()
    shot(pg, width, '4-attention')
    visit(pg, errors, f'held-{t.pk}', f'/service-intelligence/communication/held/{held.pk}/', width)
    shot(pg, width, '5-held-detail')
    pg.fill('#siApproveNote', 'Checked: the customer asked us to call.')
    pg.click('button:has-text("Approve and send")')
    pg.wait_for_load_state('networkidle')
    held.refresh_from_db()
    record(width, 'approve-held', held.status == 'sent' and TicketComment.objects.filter(
        ticket=t, author=tech, is_internal=False).exists())

    # 4a. Approver approves the approval step (it is listed under Needs attention first).
    step2 = t.checklist_items.get(requires_approval=True)
    visit(pg, errors, f'attention-approval-{t.pk}', '/psa/?attention=approval&ascope=all', width)
    record(width, 'attention-step-approval', t.ticket_number in pg.locator('main').inner_text(),
           'listed under Needs attention → Approval')
    visit(pg, errors, f'checklist-appr-{t.pk}', f'/service-intelligence/t/{t.ticket_number}/checklist/', width)
    pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    pg.locator(f'#step-{step2.pk} button:has-text("Approve this step")').first.click()
    pg.wait_for_load_state('networkidle')
    step2.refresh_from_db()
    record(width, 'approve-step', step2.approved_at is not None)
    ctx.close()

    # 4b. Technician: evidence, then both steps done.
    ctx, pg, errors = new_page(browser, BASE, tech_key, width)
    run.visit(pg, errors, BASE, f'checklist-{t.pk}', f'/service-intelligence/t/{t.ticket_number}/checklist/',
              'default', width)
    step1 = t.checklist_items.get(requires_evidence=True)
    form = pg.locator(f'form:has(#evidence-{step1.pk})')
    form.locator('xpath=ancestor::details[1]').evaluate('d => d.open = true')
    pg.fill(f'#evidence-{step1.pk}', 'Client log shows the tunnel re-keying every 60 minutes (attached to the ticket).')
    shot(pg, width, '6-evidence')
    form.locator('button[value="done"]').click()
    pg.wait_for_load_state('networkidle')
    step1.refresh_from_db()
    record(width, 'evidence-done', step1.status == 'done' and bool(step1.evidence_note))
    form2 = pg.locator(f'form:has(#evidence-{step2.pk})')
    if form2.count():
        form2.locator('xpath=ancestor::details[1]').evaluate('d => d.open = true')
        form2.locator('button[value="done"]').click()
        pg.wait_for_load_state('networkidle')
    step2.refresh_from_db()
    record(width, 'approved-step-done', step2.status == 'done')
    shot(pg, width, '7-checklist-done')

    # 5. Handoff: summary for the next technician, then the reassignment.
    visit(pg, errors, f'ticket-handoff-{t.pk}', url, width)
    toggle = pg.locator('[data-handoff-toggle]')
    if toggle.count():
        toggle.scroll_into_view_if_needed()
        toggle.click()
        pg.wait_for_timeout(300)
        record(width, 'handoff-summary', 'Restart the VPN concentrator' in pg.locator('[data-handoff-text]').inner_text()
               or t.ticket_number in pg.locator('[data-handoff-text]').inner_text())
        shot(pg, width, '8-handoff')
    else:
        record(width, 'handoff-summary', False, 'no handoff summary on the ticket page')
    ctx.close()
    ctx, pg, errors = new_page(browser, BASE, appr_key, width)
    visit(pg, errors, f'ticket-assign-{t.pk}', url, width)
    pg.click('button:has-text("Actions")')
    pg.locator(f'button:has-text("→ {tech2.username}")').first.click()
    pg.wait_for_load_state('networkidle')
    t.refresh_from_db()
    record(width, 'reassigned', t.assigned_to_id == tech2.pk)
    ctx.close()

    # 6. Closeout by the second technician.
    ctx, pg, errors = new_page(browser, BASE, tech2_key, width)
    visit(pg, errors, f'ticket-close-{t.pk}', url, width)

    def try_close():
        pg.click('button:has-text("Actions")')
        pg.locator('[data-bs-target="#closeTicketModal"]').last.click()
        pg.wait_for_selector('#closeoutSummary', state='visible')
        pg.select_option('#closeoutCategory', index=1)
        pg.fill('#closeoutSummary', 'Re-key interval aligned with the concentrator; the tunnel stays up.')
        pg.locator('#closeTicketModal button[type=submit]').last.click()
        pg.wait_for_load_state('networkidle')

    try_close()
    t.refresh_from_db()
    refused = t.closed_at is None
    record(width, 'close-refused-without-root-cause', refused)
    shot(pg, width, '9-close-refused')
    run.visit(pg, errors, BASE, f'readiness-{t.pk}', f'/service-intelligence/quality/ticket/{t.ticket_number}/',
              'default', width)
    pg.fill('#qRootCause', 'The new switch dropped idle UDP sessions after 60 minutes.')
    pg.click('button:has-text("Save root cause")')
    pg.wait_for_load_state('networkidle')
    visit(pg, errors, f'ticket-close2-{t.pk}', url, width)
    try_close()
    t.refresh_from_db()
    record(width, 'closed', t.closed_at is not None or (t.status_id and t.status.is_terminal))
    shot(pg, width, '10-closed')
    ctx.close()


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width in (1280, 390):
        try:
            flow(browser, width)
        except Exception as exc:  # noqa: BLE001 — report and continue with the other width
            record(width, 'flow-error', False, repr(exc)[:300])
    browser.close()

with open(os.path.join(OUT, 'flow.json'), 'w') as fh:
    json.dump(steps, fh, indent=2)
failed = [s for s in steps if not s['ok']]
rc = run.finish()
print(f'{len(steps) - len(failed)} of {len(steps)} flow steps passed')
sys.exit(1 if failed or rc else 0)
