#!/usr/bin/env python3
"""Live OIDC sign-in check against a real Keycloak (roadmap 111.5).

Drives a full authorization code + PKCE (S256) sign-in through Clientst0r's
own OIDC code (oidc_sso: discovery, client, token validation, MSP pin, role
mapping, JIT accounts, 2FA gate, RP logout) against the test identity
provider started by the root helper:

    sudo -n clientst0r-root-helper test-idp start
    venv/bin/python scripts/oidc/live_check.py            # this script
    sudo -n clientst0r-root-helper test-idp stop

The app side is a PRIVATE DEMO COPY: a fresh SQLite database in a new temp
directory (scripts/oidc/live_settings.py; the deployment's .env and database
are never read). Requests to the app go through Django's test client with the
host 127.0.0.1:8765, which is what the test realm's redirect URIs name; the
"browser" side is a requests session talking to Keycloak on 127.0.0.1:18080.
Nothing listens on 8765: the browser stops at Keycloak's redirect and hands
the code to the in-process app, exactly what a browser would request.

Prints PASS / FAIL / SKIP per step (and --json for a machine-readable copy).
Exit code 0 only when every step passed. Secrets (client secret, password,
codes, tokens) are never printed.
"""
import argparse
import base64
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
REALM_FILE = os.path.join(REPO, 'deploy', 'test-idp', 'clientst0r-test-realm.json')
DEFAULT_CREDENTIALS = '/var/lib/clientst0r/test-idp/credentials.json'
APP_HOST = '127.0.0.1:8765'
APP_BASE = f'http://{APP_HOST}'
SLUG = 'keycloak-test'
OTHER_SLUG = 'keycloak-other-org'


class StepFailed(Exception):
    pass


class Report:
    def __init__(self):
        self.steps = []
        self.failed = False

    def run(self, name, fn):
        if self.failed:
            self.steps.append({'step': name, 'result': 'SKIP', 'detail': 'an earlier step failed'})
            print(f'SKIP  {name}', flush=True)
            return None
        started = time.monotonic()
        try:
            detail = fn() or ''
            result = 'PASS'
        except StepFailed as exc:
            detail, result = str(exc), 'FAIL'
        except Exception as exc:   # report, don't crash: the rest is skipped
            detail, result = f'{type(exc).__name__}: {exc}', 'FAIL'
        took = round(time.monotonic() - started, 1)
        self.steps.append({'step': name, 'result': result, 'detail': detail, 'seconds': took})
        print(f'{result:5} {name}' + (f' — {detail}' if detail else '') + f' ({took}s)', flush=True)
        if result == 'FAIL':
            self.failed = True
        return result


def check(cond, message):
    if not cond:
        raise StepFailed(message)


class FormFinder(HTMLParser):
    """The action of the form with the given id."""

    def __init__(self, form_id):
        super().__init__()
        self.form_id, self.action = form_id, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form' and a.get('id') == self.form_id:
            self.action = a.get('action')


def _loopback_session_class():
    import requests

    class LoopbackBrowser(requests.Session):
        """A browser treats http://127.0.0.1 as a secure context and sends
        Secure cookies to it; requests does not. Keycloak 26 marks its
        sign-in cookies Secure, so without this its login form answers 400
        "Restart login cookie not found". Loopback hosts only."""

        def request(self, *args, **kwargs):
            response = super().request(*args, **kwargs)
            for cookie in self.cookies:
                if cookie.secure and cookie.domain.lstrip('.') in ('127.0.0.1', 'localhost'):
                    cookie.secure = False
            return response

    return LoopbackBrowser


def realm_facts():
    with open(REALM_FILE, encoding='utf-8') as f:
        realm = json.load(f)
    client = realm['clients'][0]
    org = next(m for m in client['protocolMappers'] if m['protocolMapper'] == 'oidc-hardcoded-claim-mapper')
    orgs = json.loads(org['config']['claim.value'])
    alias = next(iter(orgs))
    return {'alias': alias, 'org_id': orgs[alias]['id'], 'redirect_uris': client['redirectUris'],
            'post_logout': client['attributes'].get('post.logout.redirect.uris', '')}


def setup_django(demo_dir):
    os.environ['OIDC_LIVE_DIR'] = demo_dir
    os.environ['OIDC_LIVE_SECRET_KEY'] = secrets.token_urlsafe(48)
    os.environ['OIDC_LIVE_MASTER_KEY'] = base64.b64encode(secrets.token_bytes(32)).decode()
    os.environ['DJANGO_SETTINGS_MODULE'] = 'live_settings'
    sys.path[:0] = [HERE, REPO]
    import django
    django.setup()
    from django.conf import settings
    db = str(settings.DATABASES['default']['NAME'])
    if not os.path.realpath(db).startswith(os.path.realpath(demo_dir) + os.sep):
        raise SystemExit(f'refusing to run: database {db} is not inside the demo directory')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--credentials', default=DEFAULT_CREDENTIALS,
                        help='JSON written by `clientst0r-root-helper test-idp start`')
    parser.add_argument('--keep', action='store_true', help='keep the demo copy directory (for debugging)')
    parser.add_argument('--json', metavar='FILE', help='also write the step results as JSON')
    args = parser.parse_args()

    try:
        with open(args.credentials, encoding='utf-8') as f:
            creds = json.load(f)
    except OSError as exc:
        print(f'cannot read {args.credentials}: {exc}. Start the test IdP first: '
              'sudo -n clientst0r-root-helper test-idp start', file=sys.stderr)
        return 2
    facts = realm_facts()
    demo_dir = tempfile.mkdtemp(prefix='clientst0r-oidc-live-')
    os.chmod(demo_dir, 0o700)
    report = Report()
    ctx = {}
    try:
        setup_django(demo_dir)
        steps(report, ctx, creds, facts)
    finally:
        if not args.keep:
            shutil.rmtree(demo_dir, ignore_errors=True)
    summary = {'checked_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'issuer': creds.get('issuer'),
               'image': creds.get('image'), 'passed': not report.failed, 'steps': report.steps}
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(summary, f, indent=1)
    print(f'\n{"ALL STEPS PASSED" if not report.failed else "FAILED"}: '
          f'{sum(s["result"] == "PASS" for s in report.steps)}/{len(report.steps)} steps passed'
          + (f'; demo copy kept at {demo_dir}' if args.keep else ''))
    return 0 if not report.failed else 1


def steps(report, ctx, creds, facts):
    import jwt
    import requests
    from django.core.management import call_command
    from django.test import Client
    from django.urls import reverse

    from accounts.models import RoleTemplate
    from audit.models import AuditLog
    from oidc_sso import claims as claimlib
    from oidc_sso import client as oidc_client
    from oidc_sso import discovery
    from oidc_sso.http import OPError
    from oidc_sso.models import OIDCIdentity, OIDCProvider, OIDCRoleMapping
    from oidc_sso.views import S_ID_TOKEN

    browser = _loopback_session_class()()
    browser.trust_env = False

    def app():
        return Client(HTTP_HOST=APP_HOST)

    def callback_path(slug):
        return reverse('oidc_sso:callback', args=[slug])

    def denied_reason(since_pk):
        row = AuditLog.objects.filter(action='sso_login_denied', pk__gt=since_pk).order_by('-pk').first()
        return (row.extra_data or {}).get('reason') if row else None

    def last_audit_pk():
        row = AuditLog.objects.order_by('-pk').first()
        return row.pk if row else 0

    def start_login(c, slug):
        r = c.get(reverse('oidc_sso:login', args=[slug]) + '?next=/core/dashboard/')
        check(r.status_code == 302, f'sign-in start answered {r.status_code}, expected a redirect')
        return r['Location']

    def op_redirect(auth_url, expect_form):
        """Follow the browser to Keycloak; sign in when the form is shown.
        Returns the redirect_uri URL carrying code + state."""
        r = browser.get(auth_url, allow_redirects=False, timeout=20)
        if r.status_code == 200:
            check(expect_form, 'Keycloak asked for the password although a session should exist')
            finder = FormFinder('kc-form-login')
            finder.feed(r.text)
            check(finder.action, 'no Keycloak sign-in form (kc-form-login) on the authorization page')
            r = browser.post(finder.action.replace('&amp;', '&'), timeout=20, allow_redirects=False,
                             data={'username': creds['username'], 'password': creds['password'],
                                   'credentialId': ''})
        check(r.status_code in (302, 303), f'Keycloak answered {r.status_code}, expected a redirect to the app')
        return r.headers['Location']

    # 1. demo copy ------------------------------------------------------------------------
    def demo_db():
        call_command('migrate', interactive=False, verbosity=0)
        from django.conf import settings
        return f'fresh SQLite copy migrated ({os.path.basename(str(settings.DATABASES["default"]["NAME"]))} ' \
               'in a private temp directory)'
    report.run('private demo copy of the app (fresh database, no production data)', demo_db)

    # 2. provider rows --------------------------------------------------------------------
    def configure():
        for slug in (SLUG, OTHER_SLUG):
            uri = APP_BASE + callback_path(slug)
            check(uri in facts['redirect_uris'], f'{uri} is not a redirect URI of the test realm')
        role = RoleTemplate.objects.create(name='SSO Technician (live check)', audience='internal')
        common = dict(issuer=creds['issuer'], client_id=creds['client_id'],
                      client_auth_method=OIDCProvider.AUTH_CLIENT_SECRET_BASIC,
                      client_secret=creds['client_secret'], scopes='openid email profile',
                      allow_private_network=True, org_claim='organization', jit_provisioning=True,
                      require_email_verified=True, accept_idp_mfa=False, rp_logout=True, enabled=True)
        ctx['provider'] = OIDCProvider.objects.create(name='Keycloak live check', slug=SLUG,
                                                      msp_org_alias=facts['alias'], msp_org_id=facts['org_id'],
                                                      **common)
        ctx['other'] = OIDCProvider.objects.create(name='Keycloak other organization', slug=OTHER_SLUG,
                                                   msp_org_alias='another-msp', **common)
        for p in (ctx['provider'], ctx['other']):
            OIDCRoleMapping.objects.create(provider=p, role_key='technician', target='staff', role_template=role)
        ctx['role'] = role
        return f'client_secret_basic, MSP pin {facts["alias"]} + org id, JIT on, IdP MFA not accepted'
    report.run('configure the OIDC provider in the demo copy', configure)

    # 3. discovery + JWKS -----------------------------------------------------------------
    def disco():
        p = ctx['provider']
        meta = discovery.get_metadata(p, force=True)
        check(meta['issuer'] == creds['issuer'], f'issuer {meta["issuer"]!r} != {creds["issuer"]!r}')
        # fetch_metadata refuses an OP without S256 but keeps only the fields
        # it uses; read the raw document through the same guarded client.
        _status, raw = discovery.request_json(p, 'GET', discovery.check_url(p, discovery.discovery_url(p)))
        check('S256' in (raw.get('code_challenge_methods_supported') or []), 'S256 PKCE not advertised')
        jwks = discovery.get_jwks(p, force=True)
        n = len((jwks or {}).get('keys', []))
        check(n > 0, 'JWKS has no keys')
        ctx['meta'] = meta
        return f'issuer matches; {n} signing key(s); S256 advertised'
    report.run('discovery document and JWKS through the guarded client', disco)

    # 4. authorization request ------------------------------------------------------------
    def authorize():
        c = app()
        url = start_login(c, SLUG)
        check(url.startswith(ctx['meta']['authorization_endpoint'] + '?'), 'not sent to the authorization endpoint')
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        check(q.get('code_challenge_method') == 'S256' and len(q.get('code_challenge', '')) >= 43,
              'no S256 code challenge')
        check(q.get('response_type') == 'code', 'response_type is not code')
        check(q.get('state') and q.get('nonce'), 'state or nonce missing')
        check(q.get('redirect_uri') == APP_BASE + callback_path(SLUG), f'redirect_uri {q.get("redirect_uri")}')
        ctx.update(c=c, auth_url=url, state=q['state'],
                   flow=dict(c.session['oidc_sso_pending'][q['state']]))
        return 'code flow, S256 challenge, state + nonce, loopback redirect URI'
    report.run('authorization request from the app (PKCE S256)', authorize)

    # 5. sign in at Keycloak --------------------------------------------------------------
    def signin():
        loc = op_redirect(ctx['auth_url'], expect_form=True)
        check(loc.startswith(APP_BASE + callback_path(SLUG) + '?'), 'Keycloak did not redirect to the callback')
        q = {k: v[0] for k, v in parse_qs(urlsplit(loc).query).items()}
        check(q.get('state') == ctx['state'], 'state changed on the way back')
        check(q.get('code'), 'no authorization code' + (f' (error {q.get("error")})' if q.get('error') else ''))
        ctx['callback_query'], ctx['code'] = urlsplit(loc).query, q['code']
        return 'test user signed in with the password; redirected back with code + same state'
    report.run('test user signs in at Keycloak', signin)

    # 6. callback ---------------------------------------------------------------------------
    def callback():
        c = ctx['c']
        before = last_audit_pk()
        r = c.get(callback_path(SLUG) + '?' + ctx['callback_query'])
        check(r.status_code == 302, f'callback answered {r.status_code}')
        uid = c.session.get('_auth_user_id')
        reason = denied_reason(before)
        check(uid, f'not signed in (redirect to {r["Location"]}; audit reason {reason})')
        ident = OIDCIdentity.objects.select_related('user__profile').get(provider=ctx['provider'])
        check(str(ident.user_id) == str(uid), 'session user is not the linked identity')
        check(ident.issuer == creds['issuer'] and ident.sub, 'identity is not keyed by (issuer, sub)')
        check(ident.manages_staff_role, 'JIT account is not SSO-managed')
        prof = ident.user.profile
        check(prof.global_role_template_id == ctx['role'].pk,
              f'staff role {prof.global_role_template_id} != mapped technician role')
        check(AuditLog.objects.filter(action='sso_login', pk__gt=before, user=ident.user).exists(),
              'no sso_login audit entry')
        ctx['user'] = ident.user
        return f'signed in as JIT account {ident.user.username!r}; staff role from the mapping; audited'
    report.run('callback: token exchange, ID token validation, JIT account, session', callback)

    # 7. claims ------------------------------------------------------------------------------
    def claims_check():
        token = ctx['c'].session.get(S_ID_TOKEN)
        check(token, 'no ID token kept for logout')
        payload = jwt.decode(token, options={'verify_signature': False})   # already validated by the app
        raw = claimlib.claim_path(payload, ctx['provider'].roles_claim, ctx['provider'].client_id) or []
        roles = claimlib.extract_roles(ctx['provider'], payload)
        check('other-msp:technician' in raw, 'test realm did not send the other organization role')
        check(roles.staff == {'technician'} and not roles.customers, f'mapped roles {roles.staff}')
        ctx['id_token_alg'] = jwt.get_unverified_header(token).get('alg')
        return f'{ctx["id_token_alg"]} ID token; other organization role discarded; MSP role kept'
    report.run('token claims: MSP pin and role prefix filtering', claims_check)

    # 8. 2FA gate --------------------------------------------------------------------------
    def mfa_gate():
        from django_otp.oath import TOTP
        from django_otp.plugins.otp_totp.models import TOTPDevice
        c = ctx['c']
        # (a) A new JIT account has no authenticator: it must enrol one first.
        r = c.get('/core/dashboard/')
        setup = reverse('two_factor:setup')
        check(r.status_code == 302 and urlsplit(r['Location']).path == setup,
              f'password-only IdP sign-in without an authenticator was not sent to 2FA setup '
              f'({r.status_code} {r.get("Location", "")})')
        # (b) With an authenticator, the session must enter its code.
        user = ctx['user']
        device = TOTPDevice.objects.create(user=user, name='live-check', confirmed=True)
        r = c.get('/core/dashboard/')
        verify = reverse('oidc_sso:verify')
        check(r.status_code == 302 and urlsplit(r['Location']).path == verify,
              f'password-only IdP sign-in was not sent to local verification ({r.status_code} '
              f'{r.get("Location", "")})')
        r = c.post(verify, {'token': '000000x'})
        check(r.status_code == 400 and b'not valid' in r.content, f'a wrong code was not refused ({r.status_code})')
        check(c.get('/core/dashboard/').status_code == 302, 'dashboard reachable before the code')
        # django-otp throttles the device after the wrong code (1 s, doubling per failure);
        # wait it out like a person would, then use the current code.
        time.sleep(2.5)
        totp = TOTP(device.bin_key, device.step, device.t0, device.digits, device.drift)
        r = c.post(verify, {'token': f'{totp.token():0{device.digits}d}', 'next': '/core/dashboard/'})
        check(r.status_code == 302 and urlsplit(r['Location']).path == '/core/dashboard/',
              f'a valid local code did not complete the sign-in ({r.status_code})')
        check(c.get('/core/dashboard/').status_code == 200, 'dashboard not reachable after the local code')
        return ('IdP MFA not accepted: no authenticator -> 2FA setup; with one -> local code required, '
                'refused until a valid code, then signed in')
    report.run('local 2FA still required after a password-only IdP sign-in', mfa_gate)

    # 9. state replay ------------------------------------------------------------------------
    def replay_state():
        before = last_audit_pk()
        c = app()
        c.get(callback_path(SLUG) + '?' + ctx['callback_query'])
        check(not c.session.get('_auth_user_id'), 'a replayed callback signed someone in')
        reason = denied_reason(before)
        check(reason == 'bad_state', f'audit reason {reason!r}, expected bad_state')
        return 'refused (bad_state), audited'
    report.run('replayed callback (state) in another browser is refused', replay_state)

    # 10. code reuse -------------------------------------------------------------------------
    def reuse_code():
        try:
            oidc_client.exchange_code(ctx['provider'], ctx['code'], ctx['flow'])
        except OPError as exc:
            return f'Keycloak refused the used code ({exc})'
        raise StepFailed('Keycloak accepted an authorization code a second time')
    report.run('authorization code cannot be redeemed twice', reuse_code)

    # 11. PKCE -------------------------------------------------------------------------------
    def pkce():
        c = app()
        url = start_login(c, SLUG)
        state = parse_qs(urlsplit(url).query)['state'][0]
        flow = dict(c.session['oidc_sso_pending'][state])
        loc = op_redirect(url, expect_form=False)    # Keycloak session: no password asked
        code = parse_qs(urlsplit(loc).query).get('code', [''])[0]
        check(code, 'no code on the single sign-on round trip')
        wrong = dict(flow, verifier=secrets.token_urlsafe(64)[:96])
        try:
            oidc_client.exchange_code(ctx['provider'], code, wrong)
        except OPError as exc:
            return f'wrong code_verifier refused ({exc})'
        raise StepFailed('Keycloak issued tokens for a wrong code_verifier')
    report.run('PKCE: a code with the wrong verifier is refused', pkce)

    # 12. organization pin ------------------------------------------------------------------
    def org_pin():
        c = app()
        before = last_audit_pk()
        loc = op_redirect(start_login(c, OTHER_SLUG), expect_form=False)
        c.get(callback_path(OTHER_SLUG) + '?' + urlsplit(loc).query)
        check(not c.session.get('_auth_user_id'), 'signed in although the MSP organization differs')
        reason = denied_reason(before)
        check(reason == 'org_mismatch', f'audit reason {reason!r}, expected org_mismatch')
        return 'a valid token for another MSP organization is refused (org_mismatch)'
    report.run('MSP organization pin refuses another organization', org_pin)

    # 13. logout -----------------------------------------------------------------------------
    def logout():
        c = ctx['c']
        r = c.post(reverse('logout'))
        check(r.status_code == 302, f'logout answered {r.status_code}')
        check(not c.session.get('_auth_user_id'), 'still signed in locally')
        end = r['Location']
        check(ctx['meta'].get('end_session_endpoint') and end.startswith(ctx['meta']['end_session_endpoint']),
              f'not sent to the end_session_endpoint ({end[:120]})')
        q = parse_qs(urlsplit(end).query)
        post = q.get('post_logout_redirect_uri', [''])[0]
        check(post == facts['post_logout'], f'post_logout_redirect_uri {post} is not the realm\'s')
        check(q.get('id_token_hint'), 'no id_token_hint')
        r = browser.get(end, allow_redirects=False, timeout=20)
        check(r.status_code in (302, 303) and r.headers.get('Location', '').startswith(post),
              f'Keycloak logout answered {r.status_code}')
        # The Keycloak session is gone: a new sign-in asks for the password again.
        r = browser.get(start_login(app(), SLUG), allow_redirects=False, timeout=20)
        check(r.status_code == 200 and 'kc-form-login' in r.text, 'Keycloak session survived the logout')
        return 'local session ended, RP-initiated logout at Keycloak, OP session gone'
    report.run('sign-out ends the Keycloak session (RP-initiated logout)', logout)


if __name__ == '__main__':
    sys.exit(main())
