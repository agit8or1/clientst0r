"""Batch 3 acceptance pass: Integration health (63.21), Customer 360 facts on the
ticket (116.40) and policy assignment requests (63.23).

Drives headless Chromium against an isolated demo instance (never a
deployment), with the checks of scripts/ux/acceptance_lib.py (HTTP 200 while
signed in, no page or console errors, no sideways scroll, no control off
screen, WCAG 2.2 AA text contrast) at 1280 and 390 px in Default Blue and
Professional Dark.

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name>      # a copy of the demo instance
    export DJANGO_SETTINGS_MODULE=demo_settings PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8141 --insecure &   # the same DEMO_DIR
    C360H_BASE=http://127.0.0.1:8141 python scripts/ux/c360_health_acceptance.py <output dir>

Adds to the demo copy only: a failing (inactive, invented host) RMM health
row, an Intune connection with two devices for Northwind, one domain, one
hosting service, a ticket, and one policy assignment request taken through
approval and hand-off. Nothing contacts a provider.
"""
import os
import sys
from datetime import timedelta

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only; Playwright sync API runs a loop

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import LIGHT_DARK, Run, make_session, set_theme  # noqa: E402

from core.models import Organization  # noqa: E402
from customer360 import verification  # noqa: E402
from customer360.models import CustomerDomain, HostingService  # noqa: E402
from integrations import health  # noqa: E402
from integrations.models import RMMConnection  # noqa: E402
from mdm.models import MdmConnection, MdmDevice, PolicyAssignmentRequest  # noqa: E402

BASE = os.environ.get('C360H_BASE', 'http://127.0.0.1:8141')
OUT = sys.argv[1]
User = get_user_model()
NW = Organization.objects.get(name='Northwind Logistics')
admin = User.objects.get(username='demo.tech')
now = timezone.now()

# --- data (idempotent) ---------------------------------------------------------------
from core.models import SystemSetting  # noqa: E402
_ss = SystemSetting.get_settings()
if not _ss.mdm_enabled:   # the demo has device management switched off; the pages 404 while it is
    _ss.mdm_enabled = True
    _ss.save()
rmm = RMMConnection.objects.filter(organization=NW).first()
if rmm is None:
    rmm = RMMConnection.objects.create(organization=NW, provider_type='tactical_rmm', name='Northwind Tactical',
                                       base_url='https://rmm.northwind.example', is_active=True)
health.record_sync(rmm, 'rmm', status='success', updated=12, when=now - timedelta(days=2), update_connection=False)
health.record_sync(rmm, 'rmm', status='error', error='Connection refused (rmm.northwind.example:443)',
                   update_connection=False)
mdm, _ = MdmConnection.objects.get_or_create(
    organization=NW, provider='intune', name='Northwind Intune',
    defaults={'account_ref': '00000000-0000-0000-0000-000000000001', 'active': False,
              'last_sync_at': now - timedelta(hours=3), 'last_sync_attempt_at': now - timedelta(hours=3),
              'last_sync_status': 'ok'})
for i, name in enumerate(('NW-LT-101', 'NW-LT-102')):
    MdmDevice.objects.get_or_create(connection=mdm, provider_id=f'nw-intune-{i}',
                                    defaults={'organization': NW, 'name': name, 'platform': 'windows',
                                              'serial_number': f'NWSN{i}'})
dom, _ = CustomerDomain.objects.get_or_create(
    organization=NW, name='northwind-logistics.example',
    defaults={'registrar': 'Example Registrar', 'dns_host': 'Example DNS', 'website_host': 'Example Hosting',
              'email_host': 'Microsoft 365', 'expires_on': timezone.localdate() + timedelta(days=25), 'auto_renew': False,
              'discovery_enabled': True, 'last_discovery_ok_at': now - timedelta(days=6),
              'last_discovery_at': now - timedelta(days=6)})
host, _ = HostingService.objects.get_or_create(organization=NW, name='Website hosting',
                                               defaults={'service_type': 'managed_wordpress', 'plan': 'Business',
                                                         'renewal_date': timezone.localdate() + timedelta(days=60)})
verification.verify(host, admin, source='manual')
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType  # noqa: E402
ticket = Ticket.objects.filter(organization=NW, subject='Website shows certificate warning').first()
if ticket is None:
    ticket = Ticket.objects.create(organization=NW, subject='Website shows certificate warning',
                                   queue=Queue.objects.first(), status=TicketStatus.objects.first(),
                                   priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first())
par = PolicyAssignmentRequest.objects.filter(organization=NW).first()

# Two L3 technicians at Northwind (the demo administrator has no RMM tier, so it
# sees the request page with the reason it cannot request). The L3 role gets the
# integration flags device management needs, on this demo copy only.
from accounts.models import RoleTemplate  # noqa: E402
from tech_access.testing import grant, make_tech  # noqa: E402
l3_role = RoleTemplate.objects.get(rmm_tier='l3', organization__isnull=True)
l3_role.integrations_view = l3_role.integrations_configure = True
l3_role.save()


def l3_user(name):
    u = User.objects.filter(username=name).first() or make_tech(name)
    prof = u.profile
    prof.global_role_template = l3_role
    prof.theme = 'default'
    prof.save()
    from tech_access.models import AccessAssignment
    if not AccessAssignment.objects.filter(user=u, organization=NW).exists():
        grant(u, NW, 'l3')
    return User.objects.get(pk=u.pk)


requester, approver = l3_user('pol.requester'), l3_user('pol.approver')

run = Run(OUT)


def shots(pg, errors, name, path, theme, width):
    return run.visit(pg, errors, BASE, name, path, theme, width)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for theme in LIGHT_DARK:
        set_theme(admin, theme)
        key = make_session(admin, global_view=True)
        for width in (1280, 390):
            ctx = browser.new_context(viewport={'width': width, 'height': 844 if width == 390 else 1000})
            ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': key, 'url': BASE}])
            pg = ctx.new_page()
            errors = []
            pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
            pg.on('console', lambda m: errors.append(f'console {m.type}: {m.text}') if m.type == 'error' else None)
            pg.on('dialog', lambda d: d.accept())
            shots(pg, errors, 'integration-health', '/integrations/health/', theme, width)
            shots(pg, errors, 'integration-health-failing', '/integrations/health/?state=failing', theme, width)
            # Ticket: the Customer 360 card loads after the page.
            errors.clear()
            pg.goto(f'{BASE}/psa/t/{ticket.ticket_number}/', wait_until='networkidle')
            try:
                pg.wait_for_selector('#ticket-c360-card [data-c360-facts-body]', timeout=15000)
                ok = True
            except Exception:
                ok = False
            card = pg.locator('#ticket-c360-card')
            card.scroll_into_view_if_needed()
            run.check_state(pg, errors, f'ticket-c360-card/{theme}@{width}', root='#ticket-c360-card',
                            shot=(card, f'ticket-c360-card-{theme}-{width}.png'))
            text = card.inner_text()
            run.flow(f'ticket-card/{theme}@{width}', {
                'ok': ok and 'Example Registrar' in text and 'Stale' in text and 'Verified' in text,
                'loaded': ok, 'has_stale': 'Stale' in text})
            shots(pg, errors, 'mdm-provider-intune', f'/device-management/connections/{mdm.pk}/edit/', theme, width)
            ctx.close()
    browser.close()

# Policy assignment pages: the requester previews and submits; a second L3
# technician approves (the same approvals.approve the RMM Approvals page calls,
# with a fresh password re-check); the requester hands it off and records results.
from mdm import policy_assignment as pa  # noqa: E402
from rmm_permissions import approvals  # noqa: E402
from tech_access import protected  # noqa: E402
from tech_access.testing import FakeRequest  # noqa: E402
NEW = f'/device-management/policy-assignments/new/?customer={NW.pk}&connection=mdm:{mdm.pk}'
with sync_playwright() as p:
    browser = p.chromium.launch()
    for width in (1280, 390):
        ctx = browser.new_context(viewport={'width': width, 'height': 844 if width == 390 else 1000})
        ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': make_session(requester, NW), 'url': BASE}])
        pg = ctx.new_page()
        errors = []
        pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
        pg.on('console', lambda m: errors.append(f'console {m.type}: {m.text}') if m.type == 'error' else None)
        shots(pg, errors, 'policy-new', NEW, 'default', width)
        if width == 1280 and par is None:
            pg.fill('#pa-ref', 'cfg-bitlocker-baseline')
            pg.fill('#pa-name', 'BitLocker baseline')
            for box in pg.locator('input[name=devices]').all():
                box.check()
            pg.click('button[name=step][value=preview]')
            pg.wait_for_load_state('networkidle')
            run.check_state(pg, errors, 'policy-preview/default@1280', shot='policy-preview-default-1280.png')
            run.flow('policy-preview', {'ok': 'would be affected' in pg.content()
                                        and pg.locator('button[name=step][value=submit]').is_enabled()})
            pg.fill('#pa-reason', 'Encryption baseline for laptops')
            pg.click('button[name=step][value=submit]')
            pg.wait_for_load_state('networkidle')
            par = PolicyAssignmentRequest.objects.filter(organization=NW).first()
            run.flow('policy-submit', {'ok': par is not None and par.status == 'pending_approval'})
            shots(pg, errors, 'policy-detail-pending', f'/device-management/policy-assignments/{par.pk}/',
                  'default', width)
            fr = FakeRequest(approver)
            assert protected.reauthenticate(fr, 'pw-pol.approver') == ''
            ok, msg = approvals.approve(par.approval, fr)
            run.flow('policy-approve', {'ok': ok, 'msg': msg})
            pg.goto(f'{BASE}/device-management/policy-assignments/{par.pk}/', wait_until='networkidle')
            pg.click('button:has-text("Hand off to the provider console")')
            pg.wait_for_load_state('networkidle')
            par.refresh_from_db()
            run.flow('policy-handoff', {'ok': par.status == 'handed_off', 'status': par.status})
            t = par.targets.order_by('device_name').first()
            pa.record_result(FakeRequest(requester), par, t, 'failed', 'Device not enrolled in the Entra group')
        if par is not None:
            shots(pg, errors, 'policy-detail', f'/device-management/policy-assignments/{par.pk}/', 'default', width)
        shots(pg, errors, 'policy-list', '/device-management/policy-assignments/', 'default', width)
        ctx.close()
    # The demo administrator has no RMM tier: the page says why and offers no request.
    ctx = browser.new_context(viewport={'width': 1280, 'height': 1000})
    ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': make_session(admin, global_view=True),
                      'url': BASE}])
    pg = ctx.new_page()
    errors = []
    pg.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
    shots(pg, errors, 'policy-new-denied', NEW, 'default', 1280)
    run.flow('policy-denied-reason', {'ok': 'You cannot request this' in pg.content()})
    ctx.close()
    browser.close()

sys.exit(run.finish())
