"""Headless browser check for the vault disclosure changes (117.20).

Against an isolated demo instance only (scripts/demo/demo_settings.py):

    export DEMO_DIR=/var/tmp/clientst0r-demo-<name> DJANGO_SETTINGS_MODULE=demo_settings DEMO_PORT=8131
    export PYTHONPATH=scripts/demo:.:<playwright site-packages>
    python manage.py runserver 127.0.0.1:8131 --insecure &
    python scripts/ux/vault_disclosure_acceptance.py docs/images/vault-security

Checks, at 1280 px and 390 px: the reveal answer carries Cache-Control:
no-store; an entry under an access rule that requires identity confirmation
opens the confirmation dialog instead of showing the secret, a wrong password
is refused, the right one reveals it; the TOTP QR code is only loaded on
request. Writes screenshots and report.json; exits 1 on any failure.
"""
import json
import os
import sys

import django
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # demo DB only
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

assert str(settings.DATABASES['default']['NAME']).startswith(os.environ['DEMO_DIR'])

from playwright.sync_api import sync_playwright  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acceptance_lib import make_session, new_page  # noqa: E402

from accounts.models import Membership, Role  # noqa: E402
from core.models import Organization  # noqa: E402
from vault.models import Password, VaultAccessRule  # noqa: E402

BASE = f"http://127.0.0.1:{os.environ.get('DEMO_PORT', '8131')}"
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
PW = 'Vault-accept-117!'
SECRET = 'Demo-Router-Secret-117'

User = get_user_model()
org, _ = Organization.objects.get_or_create(name='Vault Accept Co', defaults={'slug': 'vault-accept-117'})
user, _ = User.objects.get_or_create(username='vault.accept', defaults={'email': 'va@example.test'})
user.set_password(PW)
user.is_superuser = True
user.is_staff = True
user.save()
Membership.objects.update_or_create(user=user, organization=org, defaults={'role': Role.OWNER, 'is_active': True})
plain, _ = Password.objects.get_or_create(organization=org, title='Branch router (no rule)')
plain.set_password(SECRET)
plain.save()
otp, _ = Password.objects.get_or_create(organization=org, title='Branch router TOTP')
otp.password_type = 'otp'
otp.set_otp_secret('JBSWY3DPEHPK3PXPJBSWY3DP')
otp.save()
other = Organization.objects.filter(name='Vault Accept Step-up').first() or Organization.objects.create(
    name='Vault Accept Step-up', slug='vault-accept-117-su')
Membership.objects.update_or_create(user=user, organization=other, defaults={'role': Role.OWNER, 'is_active': True})
gated, _ = Password.objects.get_or_create(organization=other, title='Domain admin (confirm identity)')
gated.set_password(SECRET)
gated.save()
VaultAccessRule.objects.get_or_create(organization=other, name='Confirm before reveal',
                                      defaults={'scope': 'organization', 'effect': 'allow',
                                                'require_reauth': True})

results, failures = [], []


def check(cond, label):
    results.append({'check': label, 'ok': bool(cond)})
    if not cond:
        failures.append(label)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width in (1280, 390):
        # Plain entry: reveal works and the answer is no-store.
        key = make_session(user, org)
        ctx, pg, errors = new_page(browser, BASE, key, width)
        pg.goto(f'{BASE}/vault/{plain.pk}/', wait_until='networkidle')
        with pg.expect_response(lambda r: '/reveal/' in r.url) as resp_info:
            pg.click('#reveal-btn')
        resp = resp_info.value
        check('no-store' in (resp.headers.get('cache-control') or ''), f'reveal answer is no-store @{width}')
        pg.wait_for_function("document.getElementById('password-field').value !== '**********'")
        check(pg.input_value('#password-field') == SECRET, f'plain reveal shows the secret @{width}')
        pg.screenshot(path=os.path.join(OUT, f'reveal-{width}.png'))
        check(not [e for e in errors if 'pageerror' in e], f'no page errors (plain) @{width}: {errors}')
        pg.goto(f'{BASE}/vault/{otp.pk}/', wait_until='networkidle')
        check(pg.locator('#otp-qr-img').get_attribute('src') is None, f'QR not loaded until asked @{width}')
        with pg.expect_response(lambda r: '/qrcode/' in r.url) as qr_info:
            pg.click('#show-qr-btn')
        check('no-store' in (qr_info.value.headers.get('cache-control') or ''), f'QR answer is no-store @{width}')
        pg.wait_for_selector('#otp-qr-img:not(.d-none)', timeout=10000)
        check(True, f'QR shown on request @{width}')
        pg.screenshot(path=os.path.join(OUT, f'totp-qr-{width}.png'))
        check(not [e for e in errors if 'pageerror' in e], f'no page errors (totp) @{width}: {errors}')
        ctx.close()

        # Entry under a confirm-identity rule.
        key = make_session(user, other)
        ctx, pg, errors = new_page(browser, BASE, key, width)
        pg.goto(f'{BASE}/vault/{gated.pk}/', wait_until='networkidle')
        pg.click('#reveal-btn')
        pg.wait_for_selector('#vault-step-up[open]', timeout=10000)
        check(pg.input_value('#password-field') != SECRET, f'secret hidden while confirming @{width}')
        pg.screenshot(path=os.path.join(OUT, f'step-up-dialog-{width}.png'))
        pg.fill('#vault-step-up-password', 'wrong-password')
        pg.click('#vault-step-up-submit')
        pg.wait_for_function("document.getElementById('vault-step-up-error').textContent.length > 0")
        check(pg.locator('#vault-step-up[open]').count() == 1, f'wrong password keeps the dialog @{width}')
        pg.screenshot(path=os.path.join(OUT, f'step-up-wrong-{width}.png'))
        pg.fill('#vault-step-up-password', PW)
        pg.click('#vault-step-up-submit')
        pg.wait_for_function(f"document.getElementById('password-field').value === {json.dumps(SECRET)}",
                             timeout=10000)
        check(True, f'confirmed identity reveals the secret @{width}')
        overflow = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check(overflow <= 1, f'no horizontal overflow @{width} ({overflow})')
        check(not [e for e in errors if 'pageerror' in e], f'no page errors (step-up) @{width}: {errors}')
        ctx.close()
        # Reset the fresh confirmation for the next width.
        from django.contrib.sessions.models import Session
        Session.objects.filter(session_key=key).delete()
    browser.close()

with open(os.path.join(OUT, 'report.json'), 'w') as fh:
    json.dump({'results': results, 'failures': failures}, fh, indent=1)
print(f'{len(results) - len(failures)}/{len(results)} checks passed')
for f in failures:
    print('FAIL', f)
sys.exit(1 if failures else 0)
