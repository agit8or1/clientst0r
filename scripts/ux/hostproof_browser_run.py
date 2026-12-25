"""Real-browser run of the high-security (host-proof) vault pages — roadmap 151.16 / 151.19 / 151.23.

Drives headless Chromium (Playwright) through the browser crypto of
static/vault/hp/ against an isolated local instance: a runserver of this
worktree on a free high port with scripts/demo/demo_settings.py and a
throwaway SQLite database under DEMO_DIR. Never a deployment. Synthetic users
and entries only (created here, named ``hpb<run id>-…``; each run makes its own).

Flows, each recorded as pass/fail with its detail in <out>/report.json:

 1. enrol      Alice and Bob create their vault keys on "My vault key"
               (passphrase -> key pair in the browser; step-up form answered).
 2. protect    Alice unlocks a standard entry, shares it with Bob and protects
               it: audited reveal, encryption in the browser, fetch-back
               verification, confirm. The server copy of the secret is gone.
 3. open       Bob unlocks and opens it: the password decrypts in his browser.
 4. pins       Alice's page shows Bob's key as pinned; after the server-side
               key of Bob is swapped in the database, Alice's page shows the
               key-change warning and refuses to wrap to him.
 5. approval   The entry is made approval-gated: Bob's open is refused with the
               approval message; Bob requests "Open high-security entry" on the
               entry page, an administrator approves it on the requests page,
               Bob opens it once; a second open is refused (single use).
 6. personal   Alice creates a high-security My Vault note and opens it again.
 7. kit        Alice creates a personal recovery kit and uses it to set a new
               passphrase; unlocking with the new passphrase works.
 8. rotate     Alice rotates her key pair; afterwards she still opens the shared
               entry and her note, and the old key pair is superseded.

    export DEMO_DIR=<scratch dir> DEMO_PORT=<free port>
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py migrate --settings=demo_settings
    python manage.py runserver 127.0.0.1:$DEMO_PORT --insecure --settings=demo_settings &
    DJANGO_SETTINGS_MODULE=demo_settings python scripts/ux/hostproof_browser_run.py <out dir>

Refuses to run unless the database is the SQLite file under DEMO_DIR.
"""
import json
import os
import sys
import time
import traceback

import django

os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only; Playwright sync API runs a loop
django.setup()

from django.conf import settings  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR']), 'not the demo database'
assert settings.DATABASES['default']['ENGINE'].endswith('sqlite3')

from django.contrib.auth import get_user_model  # noqa: E402
from django.urls import reverse  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import make_session  # noqa: E402

from accounts.models import Membership, Role, RoleTemplate  # noqa: E402
from core.models import Organization  # noqa: E402
from vault import policy_state  # noqa: E402
from vault.models import Password, PersonalVault, VaultRevealRequest  # noqa: E402
from vault.models_hostproof import ProtectedPersonalItem, ProtectedSecret, VaultKeyPin, VaultUserKeypair  # noqa: E402

BASE = f"http://127.0.0.1:{os.environ['DEMO_PORT']}"
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
User = get_user_model()

SIGNIN = 'pw-hpb-browser-151!'
PASS_A = 'synthetic harbor lantern velvet 151'
PASS_A2 = 'synthetic orchard copper meadow 151'
PASS_A3 = 'synthetic glacier tulip anchor 151'
PASS_B = 'synthetic bramble cobalt juniper 151'
SECRET = 'Synthetic-Browser-Secret-151-16'
NOTE = 'Synthetic My Vault note 151.16 browser run'

report = {'base': BASE, 'browser': None, 'flows': [], 'console_errors': []}


def record(name, ok, detail=''):
    report['flows'].append({'flow': name, 'ok': bool(ok), 'detail': detail})
    print(('PASS ' if ok else 'FAIL ') + name + (': ' + detail if detail else ''), flush=True)
    return ok


# --- synthetic data -------------------------------------------------------------------------------
RUN_ID = str(int(time.time()))


def seed():
    # Fresh names per run (the demo database keeps earlier runs; the last
    # superuser of an install cannot be deleted, so nothing is removed).
    org = Organization.objects.create(name=f'HPB Browser Clinic {RUN_ID}', slug=f'hpb-clinic-{RUN_ID}')
    role, _ = RoleTemplate.objects.get_or_create(
        name='hpb full', defaults=dict(vault_view=True, vault_view_password=True, vault_create=True,
                                       vault_edit=True))
    users = {}
    for name in ('alice', 'bob'):
        u = User.objects.create_user(f'hpb{RUN_ID}-{name}', f'hpb{RUN_ID}-{name}@example.test', SIGNIN)
        Membership.objects.create(user=u, organization=org, role=Role.ADMIN, role_template=role)
        users[name] = u
    users['admin'] = User.objects.create_superuser(f'hpb{RUN_ID}-admin', f'hpb{RUN_ID}-admin@example.test', SIGNIN)
    entry = Password(organization=org, title='HPB Firewall', username='hpb-fw-admin',
                     url='https://fw.hpb.example.test', notes='synthetic', password_type='website')
    entry.set_password(SECRET)
    entry.save()
    return org, users, entry


# --- browser helpers ------------------------------------------------------------------------------
def page_for(browser, user, org):
    ctx = browser.new_context(viewport={'width': 1280, 'height': 1000})
    ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': make_session(user, org), 'url': BASE}])
    pg = ctx.new_page()
    pg.on('pageerror', lambda e: report['console_errors'].append(f'{user.username} pageerror: {e}'))
    pg.on('console', lambda m: report['console_errors'].append(f'{user.username} console: {m.text}')
          if m.type == 'error' else None)
    pg.on('dialog', lambda d: d.accept())   # fingerprint confirmations: the run accepts like a user who compared
    return pg


def visible(pg, sel):
    try:
        return pg.locator(sel).first.is_visible()
    except Exception:
        return False


def status_text(pg):
    try:
        return pg.locator('#hp-status').inner_text(timeout=500).strip()
    except Exception:
        return ''


def _answer_step_up(pg):
    """Submit the sign-in password in the step-up form when it is shown and still empty."""
    if visible(pg, '#hp-stepup') and pg.locator('#hp-stepup-password').input_value() == '':
        pg.fill('#hp-stepup-password', SIGNIN)
        pg.locator('#hp-stepup button[type=submit]').first.click()


def drive(pg, done, timeout=90, answer_step_up=True):
    """Wait until done(pg) is true, answering the step-up form when it appears.
    Returns (ok, last status). Stops early on an error status."""
    end = time.time() + timeout
    last = ''
    while time.time() < end:
        try:
            if answer_step_up:
                _answer_step_up(pg)
            if done(pg):
                return True, status_text(pg)
            last = status_text(pg)
            cls = pg.locator('#hp-status').get_attribute('class', timeout=500) or ''
            if 'alert-danger' in cls:
                # the message may have changed since it was read: decide on the current one
                if done(pg):
                    return True, status_text(pg)
                return False, status_text(pg)
        except Exception:
            pass   # navigation in progress
        pg.wait_for_timeout(250)
    return False, last or 'timeout'


def unlock(pg, passphrase):
    pg.wait_for_selector('#hp-unlock:not(.d-none)', timeout=20000)
    pg.fill('#hp-passphrase', passphrase)
    pg.locator('#hp-unlock-form button[type=submit]').first.click()


def enrol(pg, passphrase):
    pg.goto(BASE + reverse('vault:hp_keys'), wait_until='networkidle')
    pg.wait_for_selector('#hp-enrol:not(.d-none)', timeout=20000)
    pg.fill('#hp-new-pass', passphrase)
    pg.fill('#hp-new-pass2', passphrase)
    if pg.locator('#hp-ack-loss').count():
        pg.check('#hp-ack-loss')
    pg.locator('#hp-enrol-form button[type=submit]').first.click()


# --- flows ----------------------------------------------------------------------------------------
def run(browser):
    org, users, entry = seed()
    alice, bob, admin = users['alice'], users['bob'], users['admin']
    pa, pb = page_for(browser, alice, org), page_for(browser, bob, org)

    # 1. enrol
    for user, pg, pw in ((alice, pa, PASS_A), (bob, pb, PASS_B)):
        enrol(pg, pw)
        ok, st = drive(pg, lambda p, u=user: VaultUserKeypair.objects.filter(user=u, status='active').exists())
        record(f'enrol/{user.username}', ok, st)

    # 2. protect, shared with Bob
    pa.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
    unlock(pa, PASS_A)
    pa.wait_for_selector(f'#hp-recipients [data-hp-recipient="{bob.pk}"]', timeout=30000)
    box = pa.locator(f'#hp-recipients input[type=checkbox][value="{bob.pk}"]')
    if box.count():
        box.first.check()
    pa.click('#hp-protect-btn')
    ok, st = drive(pa, lambda p: ProtectedSecret.objects.filter(password=entry, status='active').exists()
                   and VaultKeyPin.objects.filter(owner=alice, subject=bob).exists(), 120)
    entry.refresh_from_db()
    server_copy_gone = entry.protection == 'host_proof' and not (entry.encrypted_password or '')
    record('protect/alice', ok and server_copy_gone, f'{st}; host-proof={entry.protection == "host_proof"}, '
           f'server copy removed={server_copy_gone}')
    pins = list(VaultKeyPin.objects.filter(owner=alice).values_list('subject_id', 'verified'))
    record('pins/alice-pinned-bob-on-share', any(s == bob.pk for s, _v in pins), f'pins={pins}')

    # 3. Bob opens
    pb.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
    unlock(pb, PASS_B)
    ok, st = drive(pb, lambda p: visible(p, '#hp-open') and p.input_value('#hp-f-password') != '', 60)
    record('open/bob', ok and pb.input_value('#hp-f-password') == SECRET, st or 'decrypted in the browser')

    # 4. key-change warning: the server's copy of Bob's public key is swapped
    kp = VaultUserKeypair.objects.get(user=bob, status='active')
    saved = (kp.public_key, kp.fingerprint)
    from vault.tests_hostproof import BrowserKey   # a real P-256 key made like the browser makes one
    fake = BrowserKey(bob)
    VaultUserKeypair.objects.filter(pk=kp.pk).update(public_key=fake.record['public_key'],
                                                    fingerprint=fake.record['fingerprint'])
    pa.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
    unlock(pa, PASS_A)
    ok, _ = drive(pa, lambda p: p.locator(f'[data-hp-recipient="{bob.pk}"][data-hp-pin="changed"]').count() > 0, 60)
    record('pins/key-change-warning', ok, 'Bob\'s row shows the changed-key warning' if ok else 'no warning shown')
    VaultUserKeypair.objects.filter(pk=kp.pk).update(public_key=saved[0], fingerprint=saved[1])

    # 5. approval-gated open
    Password.objects.filter(pk=entry.pk).update(requires_reveal_approval=True,
                                                policy_overrides={'approval_required': True})
    policy_state.clear_snapshot_cache()
    pb.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
    unlock(pb, PASS_B)
    ok, st = drive(pb, lambda p: 'approved request' in status_text(p), 60)
    record('approval/refused-before-request', ok and not visible(pb, '#hp-open'), st)
    pb.goto(BASE + reverse('vault:password_detail', args=[entry.pk]), wait_until='networkidle')
    has_option = pb.locator('#rq-action option[value="hp_fetch"]').count() > 0
    if has_option:
        pb.locator('details:has(#rq-just) > summary').first.click()   # "Request approval" disclosure
        pb.fill('#rq-just', 'Synthetic browser run: firewall maintenance window 151.16')
        pb.select_option('#rq-action', 'hp_fetch')
        pb.locator('form[action$="request-reveal/"] button, form:has(#rq-just) button').first.click()
        pb.wait_for_load_state('networkidle')
    req = VaultRevealRequest.objects.filter(password=entry, requester=bob, action='hp_fetch').order_by('-pk').first()
    record('approval/request-from-entry-page', has_option and req is not None,
           f'option present={has_option}, pending request={req is not None and req.status == "pending"}')
    if req is not None:
        pad = page_for(browser, admin, None)
        pad.goto(BASE + reverse('vault:reveal_request_list'), wait_until='networkidle')
        pad.locator(f'form[action="{reverse("vault:reveal_request_decide", args=[req.pk])}"] '
                    'button[value=approve]').first.click()
        pad.wait_for_load_state('networkidle')
        req.refresh_from_db()
        record('approval/approved-by-admin', req.status == 'approved')
        pb.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
        unlock(pb, PASS_B)
        ok, st = drive(pb, lambda p: visible(p, '#hp-open') and p.input_value('#hp-f-password') == SECRET, 60)
        record('approval/open-once', ok, st or 'opened with the approval')
        pb.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
        unlock(pb, PASS_B)
        # The spent approval no longer counts: refused like an entry without one
        # (`approval_already_used` is the answer to the loser of a concurrent claim).
        ok, st = drive(pb, lambda p: 'approved request' in status_text(p) or 'already used' in status_text(p), 60)
        record('approval/second-open-refused', ok and not visible(pb, '#hp-open'), st)
    Password.objects.filter(pk=entry.pk).update(requires_reveal_approval=False, policy_overrides={})
    policy_state.clear_snapshot_cache()

    # 6. My Vault note
    pa.goto(BASE + reverse('vault:hp_personal_new'), wait_until='networkidle')
    unlock(pa, PASS_A)
    pa.wait_for_selector('#hp-personal-new-form', state='visible', timeout=20000)
    pa.fill('#hp-f-title', 'HPB note')
    pa.fill('#hp-f-content', NOTE)
    pa.locator('#hp-personal-new-form button[type=submit]').first.click()
    ok, st = drive(pa, lambda p: ProtectedPersonalItem.objects.filter(item__user=alice, status='active').exists(), 60)
    note = PersonalVault.objects.filter(user=alice, title='HPB note').first()  # alice is new each run
    record('personal/create', ok and note is not None and note.protection == 'host_proof'
           and not (note.encrypted_content or ''), st)
    if note is not None:
        pa.goto(BASE + reverse('vault:hp_personal', args=[note.pk]), wait_until='networkidle')
        unlock(pa, PASS_A)
        ok, st = drive(pa, lambda p: visible(p, '#hp-open') and p.input_value('#hp-f-content') == NOTE, 60)
        record('personal/open', ok, st or 'decrypted in the browser')

    # 7. recovery kit: create, then use it to set a new passphrase
    pa.goto(BASE + reverse('vault:hp_keys'), wait_until='networkidle')
    unlock(pa, PASS_A)
    pa.wait_for_selector('#hp-manage:not(.d-none)', timeout=20000)
    pa.click('#hp-kit-create')
    ok, st = drive(pa, lambda p: visible(p, '#hp-kit-box') and p.locator('#hp-kit-code').inner_text().strip() != '', 60)
    code = pa.locator('#hp-kit-code').inner_text().strip() if ok else ''
    kp = VaultUserKeypair.objects.get(user=alice, status='active')
    record('kit/create', ok and bool(kp.kit_id), f'kit stored={bool(kp.kit_id)}; code shown once ({len(code)} chars)')
    if code:
        pa.click('#hp-kit-done')
        pa.goto(BASE + reverse('vault:hp_keys'), wait_until='networkidle')
        pa.wait_for_selector('#hp-kit-use:not(.d-none)', timeout=20000)
        pa.fill('#hp-kit-use-code', code)
        pa.fill('#hp-kit-new-pass', PASS_A2)
        pa.fill('#hp-kit-new-pass2', PASS_A2)
        pa.locator('#hp-kit-use-form button[type=submit]').first.click()
        before = kp.wrapped_private_key
        ok, st = drive(pa, lambda p: VaultUserKeypair.objects.get(pk=kp.pk).wrapped_private_key != before, 90)
        record('kit/use-sets-new-passphrase', ok, st)
        pa.goto(BASE + reverse('vault:hp_keys'), wait_until='networkidle')
        unlock(pa, PASS_A2)
        ok, st = drive(pa, lambda p: visible(p, '#hp-manage'), 30)
        record('kit/unlock-with-new-passphrase', ok, st)

    # 8. key-pair rotation
    current = PASS_A2 if code else PASS_A
    if not visible(pa, '#hp-manage'):
        pa.goto(BASE + reverse('vault:hp_keys'), wait_until='networkidle')
        unlock(pa, current)
        pa.wait_for_selector('#hp-manage:not(.d-none)', timeout=20000)
    old = VaultUserKeypair.objects.get(user=alice, status='active')
    pa.fill('#hp-rotate-pass', PASS_A3)
    pa.fill('#hp-rotate-pass2', PASS_A3)
    pa.locator('#hp-rotate-form button[type=submit]').first.click()
    ok, st = drive(pa, lambda p: VaultUserKeypair.objects.filter(user=alice, status='active',
                                                                 version__gt=old.version).exists(), 180)
    old.refresh_from_db()
    record('rotate/finish', ok and old.status == 'superseded', f'{st}; old key pair superseded={old.status == "superseded"}')
    pa.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
    unlock(pa, PASS_A3)
    ok, st = drive(pa, lambda p: visible(p, '#hp-open') and p.input_value('#hp-f-password') == SECRET, 60)
    record('rotate/entry-opens-with-new-key', ok, st)
    if note is not None:
        pa.goto(BASE + reverse('vault:hp_personal', args=[note.pk]), wait_until='networkidle')
        unlock(pa, PASS_A3)
        ok, st = drive(pa, lambda p: visible(p, '#hp-open') and p.input_value('#hp-f-content') == NOTE, 60)
        record('rotate/note-opens-with-new-key', ok, st)
    pb.goto(BASE + reverse('vault:hp_entry', args=[entry.pk]), wait_until='networkidle')
    unlock(pb, PASS_B)
    ok, st = drive(pb, lambda p: visible(p, '#hp-open') and p.input_value('#hp-f-password') == SECRET, 60)
    record('rotate/bob-still-opens', ok, st)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        report['browser'] = f'chromium {browser.version} (headless)'
        try:
            run(browser)
        except Exception as e:  # noqa: BLE001 - recorded as a failed step
            record('run/aborted', False, f'{type(e).__name__}: {e}')
            traceback.print_exc()
        finally:
            browser.close()
    # Expected 4xx answers (refused open, step-up required) log as console errors; keep them for review.
    passed = sum(1 for f in report['flows'] if f['ok'])
    report['summary'] = {'steps': len(report['flows']), 'passed': passed, 'failed': len(report['flows']) - passed}
    with open(os.path.join(OUT, 'report.json'), 'w') as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps(report['summary']))
    return 0 if report['summary']['failed'] == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
