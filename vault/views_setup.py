"""Vault -> Vault Security -> Setup guide (roadmap 151.22, WP-17).

A guided, read-only walk through the optional vault security controls in a
safe order: recovery first (root key, recovery kit, lockdown recovery code),
then who may reveal what (multi-factor, classifications, approvals), then the
automatic controls (detection, notifications, hardware keys), then
verification. Every step shows its current state from the database and links
to the existing page or console command that makes the change.

The guide itself performs no key operation. Three POST actions exist
(151.22, vault.setup_profiles), each for an install-wide
``vault_security_admin`` with a confirmed identity:

* ``security_setup_apply`` applies a profile (Standard, Enhanced, Maximum
  Security) or the custom values: the page shows exactly what changes first
  (detection rule modes, rules switched on, incident e-mail, hardware-key
  mode), the administrator types ``APPLY <PROFILE>``, only what differs is
  saved, in one transaction with a durable audit row. Refused until recovery
  is ready (lockdown recovery code set; in root-key mode a verified recovery
  kit covering the current keys).
* ``security_setup_validate`` runs the read-only validation checks and
  records them in the audit log.
* the lockdown recovery code step posts to the existing recovery-code form
  (vault.views_lockdown.recovery_code: typed confirmation, step-up, shown
  once).

Everything else keeps its own page's permission check, confirmation, step-up
and audit trail. Key operations stay console-only (``manage.py vault_keys``).

Choosing a profile highlights the steps where the install differs from it
and shows the compatibility warnings for those changes. Custom means "show
the steps without a recommendation" and lets the administrator choose each
value the profiles set.

Who: ``vault_security_view`` or ``_admin`` install-wide (the controls are
install-wide).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from . import setup_profiles

from .policy_state import can_admin_vault_security, can_view_vault_security
from .security_summary import UNKNOWN, summary

PROFILES = {
    'standard': ('Standard', 'Recovery prepared, multi-factor for staff, detection in monitor mode. Nothing that '
                             'blocks day-to-day work.'),
    'enhanced': ('Enhanced', 'Standard, plus privileged entries classified, the volume rules enforcing, and '
                             'security keys available to those who want them.'),
    'maximum': ('Maximum Security', 'Enhanced, plus approval before privileged reveals, every enforceable rule '
                                    'enforcing and an approved security key required by rule. Expect more '
                                    'prompts and approvals.'),
    'custom': ('Custom', 'No recommendation: review each step and decide for yourself.'),
}

DONE, TODO, OPTIONAL, UNAVAILABLE, UNKNOWN_STATE = 'done', 'todo', 'optional', 'unavailable', 'unknown'


def _sec(data, key):
    v = data.get(key)
    return None if not v or v.get(UNKNOWN) else v


def _step(key, title, status, detail, why, *, links=(), commands=(), recommend=None, gap=None, warning=''):
    return {'key': key, 'title': title, 'status': status, 'detail': detail, 'why': why, 'links': list(links),
            'commands': list(commands), 'recommend': recommend or {}, 'gap': gap, 'warning': warning}


def build_steps(data, profile, user):
    """The ordered steps. `gap` is True when the install differs from the
    chosen profile's recommendation, None when there is no recommendation or
    the state is unknown."""
    p = profile if profile in ('standard', 'enhanced', 'maximum') else None
    ks = _sec(data, 'keystore')
    enc = _sec(data, 'encryption')
    lk = _sec(data, 'lockdowns')
    cls = _sec(data, 'classifications')
    mfa = _sec(data, 'mfa')
    det = _sec(data, 'detection')
    hk = _sec(data, 'hardware_keys')
    ac = _sec(data, 'audit_chain')
    ap = _sec(data, 'approvals')
    steps = []

    # 1. Review the current encryption.
    if ks is None or enc is None:
        st, detail = UNKNOWN_STATE, 'The key store state could not be read.'
    else:
        mode = {'legacy': 'legacy mode (application master key only)', 'ready': 'root key file ready',
                'error': 'root key file has problems'}.get(ks['mode'], ks['mode'])
        detail = (f'{mode}; {enc["entries_total"]} shared entries, {enc["entries_v3"]} in envelope format v3; '
                  f'envelope writes for new entries {"on" if ks["envelope_writes"] is True else "off"}.')
        st = TODO if ks['mode'] == 'error' else DONE
    steps.append(_step(
        'review', 'Review the current encryption', st, detail,
        'Nothing changes automatically. Legacy mode keeps every entry readable exactly as before; the root key '
        'adds a key that is kept outside the database.',
        links=[('Vault key rotation', reverse('vault:key_rotation'))],
        commands=['python manage.py vault_keys status']))

    # 2. Root key and recovery kit (before anything that depends on them).
    if ks is None:
        st, gap, detail = UNKNOWN_STATE, None, 'Unknown.'
    else:
        ready = ks['mode'] == 'ready'
        kit = ks['kit_state'] == 'current'
        st = DONE if ready and kit else (TODO if ks['mode'] == 'error' or ready else OPTIONAL)
        detail = ('No root key file yet.' if ks['mode'] == 'legacy' else
                  f'Root key file {ks["mode"]}, active key {ks["active_kid"] or "-"}; recovery kit '
                  + {'current': 'verified and covers the current keys',
                     'outdated': 'verified but does not cover the current keys',
                     'never': 'never verified'}.get(ks['kit_state'], ks['kit_state']) + '.')
        gap = None if p is None else not (ready and kit) if p != 'standard' else (ready and not kit)
    steps.append(_step(
        'root_key', 'Create the root key and verify an offline recovery kit', st, detail,
        'Losing the server without a verified kit loses the root key. Export the kit to offline storage and '
        'verify it before relying on the root key. These are console-only commands; the web interface never '
        'shows or downloads key material.',
        commands=['python manage.py vault_keys init', 'python manage.py vault_keys export-recovery-kit --out FILE',
                  'python manage.py vault_keys verify-recovery-kit FILE'],
        recommend={'standard': 'Optional; if the root key exists, its kit must be verified',
                   'enhanced': 'Root key with a verified kit', 'maximum': 'Root key with a verified kit'},
        gap=gap))

    # 3. Lockdown recovery code.
    if lk is None:
        st, gap, detail = UNKNOWN_STATE, None, 'Unknown.'
    else:
        ok = lk.get('recovery_code_configured')
        st, detail = (DONE, 'A recovery code is set.') if ok else (TODO, 'No lockdown recovery code is set.')
        gap = None if p is None else not ok
    steps.append(_step(
        'lockdown_code', 'Set the emergency lockdown recovery code', st, detail,
        'A lockdown is lifted with this code. Keep it offline, apart from the server; without it a lockdown is '
        'lifted only from the server console.',
        links=[('Emergency Lockdown', reverse('vault:lockdown_overview'))],
        commands=['python manage.py vault_lockdown recovery-code'],
        recommend={k: 'Set' for k in ('standard', 'enhanced', 'maximum')}, gap=gap))

    # 4. Multi-factor for staff.
    if mfa is None:
        st, gap, detail, warn = UNKNOWN_STATE, None, 'Unknown.', ''
    else:
        n = mfa['without_mfa']
        st = DONE if n == 0 else TODO
        detail = f'{n} of {mfa["staff"]} active staff accounts have no authenticator app or passkey.'
        gap = None if p is None else n > 0
        warn = (f'{n} staff account(s) without a second factor cannot reveal entries whose classification '
                f'requires MFA.' if n else '')
    links = [('Security Settings', reverse('core:settings_security'))] if user.is_superuser else []
    steps.append(_step(
        'mfa', 'Require multi-factor authentication for staff', st, detail,
        'Sensitive and higher classifications need a second factor to reveal. Each user enrols under '
        'Your account; the sign-in policy is under Administration → Security Settings.',
        links=links, recommend={k: 'Every staff account' for k in ('standard', 'enhanced', 'maximum')},
        gap=gap, warning=warn))

    # 5. Classifications.
    if cls is None:
        st, gap, detail = UNKNOWN_STATE, None, 'Unknown.'
    else:
        raised = cls['sensitive'] + cls['privileged'] + cls['critical']
        detail = (f'{cls["standard"]} standard, {cls["sensitive"]} sensitive, {cls["privileged"]} privileged, '
                  f'{cls["critical"]} critical; {cls["global_rows"]} install-wide and {cls["customer_rows"]} '
                  f'customer policy rows.')
        st = DONE if raised or cls['global_rows'] else TODO
        gap = None if p in (None, 'standard') else not (cls['privileged'] + cls['critical'])
    steps.append(_step(
        'classifications', 'Review classifications', st, detail,
        'Existing entries stay Standard until someone classifies them. Raising an entry adds reveal '
        'requirements; lowering one needs a vault security administrator and identity confirmation.',
        links=[('Vault Classifications', reverse('vault:classification_policy'))],
        recommend={'standard': 'Review the defaults', 'enhanced': 'Classify privileged entries',
                   'maximum': 'Classify privileged entries; approval required by policy'},
        gap=gap))

    # 6. Approvals.
    if cls is None or ap is None:
        st, gap, detail = UNKNOWN_STATE, None, 'Unknown.'
    else:
        detail = (f'{cls["approval_flag"]} entries require reveal approval; {ap["pending_requests"]} requests '
                  f'pending, {ap["active_grants"]} active grants, {ap["active_checkouts"]} checkouts.')
        st = OPTIONAL
        gap = None if p != 'maximum' else not cls['approval_flag']
    steps.append(_step(
        'approvals', 'Decide which entries need approval', st, detail,
        'Approval before a reveal slows emergencies; break-glass access stays available and is audited and '
        'notified. Two-person approval is set per classification.',
        links=[('Vault Classifications', reverse('vault:classification_policy')),
               ('Reveal Requests', reverse('vault:reveal_request_list'))],
        recommend={'standard': 'None required', 'enhanced': 'For selected entries',
                   'maximum': 'For privileged and critical entries'},
        gap=gap))

    # 7. Detection rules.
    if det is None or 'rules_total' not in det:
        st, gap, detail, warn = UNKNOWN_STATE, None, 'Unknown.', ''
    else:
        detail = (f'{det["rules_enforcing"]} enforcing, {det["rules_monitor"]} monitoring, '
                  f'{det["rules_disabled"]} off; {det["open"]} open incidents.')
        st = DONE
        gap = None if p in (None, 'standard') else det['rules_enforcing'] == 0
        warn = ('Enforcing rules suspend or throttle disclosures automatically, including for integrations and '
                'scripts that read credentials through the API, extension or mobile app.')
    steps.append(_step(
        'detection', 'Choose detection modes', st, detail,
        'Monitor mode records incidents and notifies; enforce mode also suspends or throttles. Start in monitor '
        'mode and switch a rule to enforce once its threshold fits normal work.',
        links=[('Detection rules', reverse('vault:security_detection')),
               ('Vault Security Incidents', reverse('vault:security_incidents'))],
        recommend={'standard': 'Monitor', 'enhanced': 'Enforce the volume rules',
                   'maximum': 'Enforce every enforceable rule'},
        gap=gap, warning=warn if p in ('enhanced', 'maximum') else ''))

    # 8. Notifications.
    notify = data.get('notify_email')
    if notify is None:
        st, gap, detail = UNKNOWN_STATE, None, 'Unknown.'
    else:
        st = DONE if notify else TODO
        detail = ('Security administrators are e-mailed about new high and critical incidents.' if notify
                  else 'E-mail about new incidents is off.')
        gap = None if p is None else not notify
    steps.append(_step(
        'notifications', 'Turn on incident notifications', st, detail,
        'Administrators holding Vault security admin for every customer receive them (superusers when there are '
        'none). Incidents can also open tickets in a queue.',
        links=[('Detection rules', reverse('vault:security_detection'))],
        recommend={k: 'On' for k in ('standard', 'enhanced', 'maximum')}, gap=gap))

    # 9. Hardware security keys.
    if hk is None:
        st, gap, detail, warn = UNKNOWN_STATE, None, 'Unknown.', ''
    else:
        want = {'standard': None, 'enhanced': 'optional', 'maximum': 'enforced_by_rules'}.get(p)
        rank = {'disabled': 0, 'optional': 1, 'enforced_by_rules': 2}
        detail = (f'Mode {hk["mode"]}; {hk["approved_models"]} approved models, {hk["keys"]} keys registered '
                  f'by {hk["users"]} users.')
        st = DONE if hk['mode'] != 'disabled' else OPTIONAL
        gap = None if want is None else rank.get(hk['mode'], 0) < rank[want]
        warn = ''
        if p == 'maximum' and mfa is not None:
            warn = (f'Enforcing by rules: users covered by a rule who have no approved key cannot reveal the '
                    f'covered entries ({hk["users"]} of {mfa["staff"]} staff have a key registered). The page '
                    f'refuses a mode or rule that would lock every vault security administrator out.')
    steps.append(_step(
        'hardware_keys', 'Optionally use hardware security keys', st, detail,
        'Off by default; sign-in, passkeys and authenticator codes are unchanged. Approve key models first, then '
        'let users register, then add rules.',
        links=[('Security keys', reverse('accounts:security_keys_admin'))],
        recommend={'standard': 'Disabled or optional', 'enhanced': 'Optional',
                   'maximum': 'Enforced by rules for privileged entries'},
        gap=gap, warning=warn))

    # 10. High-security (client-side encrypted) entries, 151.16 / 151.19: optional.
    try:
        from django.db.models import Count, Q
        from .models import Password
        from .models_hostproof import VaultRecoveryKey, VaultUserKeypair
        agg = VaultUserKeypair.objects.filter(status='active').aggregate(
            n=Count('pk'), opted=Count('pk', filter=~Q(recovery_wrapped_private_key='')))
        enrolled, opted_in = agg['n'], agg['opted']
        has_recovery = VaultRecoveryKey.objects.filter(status='active').exists()
        hp_count = Password._base_manager.filter(protection='host_proof').count()
        st = OPTIONAL
        detail = (f'{hp_count} high-security entr{"y" if hp_count == 1 else "ies"}; {enrolled} user key'
                  f'{"" if enrolled == 1 else "s"}, {opted_in} opted in to recovery; recovery key '
                  + ('set up.' if has_recovery else 'not set up (a forgotten passphrase means lost entries).'))
    except Exception:  # noqa: BLE001 - unknown, never "fine"
        st, detail = UNKNOWN_STATE, 'Unknown.'
    steps.append(_step(
        'host_proof', 'Optionally use high-security (client-side encrypted) entries', st, detail,
        'Entries encrypted in the browser: a stolen database or backup and routine server administration do '
        'not reveal them, but a compromised server could serve modified page code. Set up the recovery key '
        'first if forgotten passphrases must be recoverable. Envelope encryption for new entries is the '
        'Vault Migration page.',
        links=[('High-security recovery', reverse('vault:hp_recovery')), ('My vault key', reverse('vault:hp_keys'))],
        recommend={'standard': 'Off', 'enhanced': 'Optional, recovery key set up',
                   'maximum': 'For Critical entries, recovery key set up'}))

    # 11. Verify recovery capability and audit integrity.
    if ac is None or ks is None:
        st, detail = UNKNOWN_STATE, 'Unknown.'
    else:
        kit_txt = {'current': 'recovery kit verified', 'outdated': 'recovery kit outdated',
                   'never': 'recovery kit never verified', 'not_applicable': 'no root key'}.get(ks['kit_state'],
                                                                                         ks['kit_state'])
        chain_txt = {'ok': 'audit chain verified recently', 'stale': 'audit chain not checked for 48 hours',
                     'broken': 'audit chain verification FAILED', 'never_verified': 'audit chain never verified',
                     'not_started': 'audit chain not started'}.get(ac['state'], ac['state'])
        detail = f'{kit_txt}; {chain_txt}.'
        st = DONE if ac['state'] in ('ok', 'not_started') and ks['kit_state'] in ('current', 'not_applicable') \
            else TODO
    steps.append(_step(
        'verify', 'Verify recovery and audit integrity', st, detail,
        'Re-verify the recovery kit after every root key change, and check the audit chain after any incident.',
        links=[('Audit integrity', reverse('audit:integrity'))],
        commands=['python manage.py vault_keys verify-recovery-kit FILE', 'python manage.py audit_chain verify']))

    # 12. Final status.
    steps.append(_step(
        'status', 'Review the final security status', DONE,
        'The Vault Security dashboard shows every figure above in one place.',
        'Come back after each change; this guide reads the current state every time.',
        links=[('Vault Security dashboard', reverse('vault:security_dashboard'))]))
    return steps


def _notify_email_setting():
    """The stored e-mail notification setting (the field default before the row exists); None when unreadable."""
    try:
        from .models_security import VaultSecuritySettings
        row = VaultSecuritySettings.objects.filter(pk=1).values('notify_email').first()
        return bool(row['notify_email']) if row else VaultSecuritySettings._meta.get_field(
            'notify_email').default
    except Exception:  # noqa: BLE001 - shown as unknown
        return None


def _profile_plan(profile, custom):
    """(plan, '') or (None, why no profile can be applied)."""
    try:
        return setup_profiles.plan(profile, custom), ''
    except setup_profiles.ProfileError as exc:
        return None, str(exc)
    except Exception:  # noqa: BLE001 - unknown plan: nothing can be applied
        return None, 'The current settings could not be read, so no profile can be applied.'


@login_required
@never_cache
@require_GET
def security_setup(request):
    user = request.user
    if not can_view_vault_security(user, None):
        raise PermissionDenied('The vault security setup guide needs the Vault security permission for every '
                               'customer.')
    profile = request.GET.get('profile', 'custom')
    if profile not in PROFILES:
        profile = 'custom'
    data = summary(user, ('install', None))
    data['notify_email'] = _notify_email_setting()
    steps = build_steps(data, profile, user)
    can_admin = can_admin_vault_security(user, None)
    custom = _custom_values(request.GET) if profile == 'custom' else None
    the_plan, plan_error = _profile_plan(profile, custom)
    from . import detection
    from accounts import hardware_keys
    from .lockdown import recovery_code_configured
    configs = detection.rule_configs()
    return render(request, 'vault/security/setup.html', {
        'plan': the_plan,
        'plan_error': plan_error,
        'confirm_phrase': setup_profiles.confirmation_phrase(profile),
        'enforceable': [(k, detection.RULES[k].label, configs[k].mode) for k in setup_profiles._enforceable_rules()],
        'hardware_mode': hardware_keys.get_mode(),
        'hardware_modes': list(setup_profiles.HW_RANK),
        'notify_email': data.get('notify_email'),
        'validation': setup_profiles.latest_validation(),
        'recovery_code_set': recovery_code_configured(),
        'recovery_code_confirm': 'NEW CODE',
        'step_up_seconds': 60,
        'steps': steps,
        'profile': profile,
        'profiles': PROFILES,
        'profile_label': PROFILES[profile][0],
        'gaps': sum(1 for s in steps if s['gap']),
        'done': sum(1 for s in steps if s['status'] == DONE),
        'can_admin': can_admin,
    })


def _custom_values(data):
    modes = {}
    for key in setup_profiles._enforceable_rules():
        value = data.get(f'mode-{key}', '')
        if value in ('monitor', 'enforce'):
            modes[key] = value
    notify = data.get('notify_email', '')
    hw = data.get('hardware_mode', '')
    return {'modes': modes, 'notify_email': {'on': True, 'off': False}.get(notify),
            'hardware_mode': hw if hw in setup_profiles.HW_RANK else None}


def _require_admin(request):
    if not can_admin_vault_security(request.user, None):
        raise PermissionDenied('Only an install-wide vault security administrator can change vault security '
                               'settings.')


@login_required
@require_POST
@never_cache
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def security_setup_apply(request):
    _require_admin(request)
    profile = request.POST.get('profile', '')
    back = reverse('vault:security_setup') + f'?profile={profile if profile in PROFILES else "custom"}'
    if profile not in setup_profiles.PROFILE_KEYS:
        messages.error(request, 'Choose a profile.')
        return redirect(back)
    from .views_lockdown import _fresh_auth
    err = _fresh_auth(request)
    if err:
        messages.error(request, err)
        return redirect(back)
    custom = _custom_values(request.POST) if profile == 'custom' else None
    from audit.guard import AuditUnavailable
    try:
        applied = setup_profiles.apply_profile(profile, user=request.user, request=request,
                                               confirm=request.POST.get('confirm_text', ''), custom=custom)
    except setup_profiles.ProfileError as exc:
        messages.error(request, str(exc))
        return redirect(back)
    except AuditUnavailable:
        messages.error(request, 'The change could not be recorded in the audit log, so nothing was changed.')
        return redirect(back)
    messages.success(request, f'{PROFILES[profile][0]} applied: ' + '; '.join(
        f'{c.what}: {c.before} -> {c.after}' for c in applied.changes) + '.')
    return redirect(back)


@login_required
@require_POST
@never_cache
@sensitive_post_parameters('confirm_password', 'confirm_otp')
def security_setup_validate(request):
    _require_admin(request)
    back = reverse('vault:security_setup')
    from .views_lockdown import _fresh_auth
    err = _fresh_auth(request)
    if err:
        messages.error(request, err)
        return redirect(back)
    results = setup_profiles.validation_run(user=request.user, request=request)
    failed = [n for n, ok, _d in results if ok is False]
    unknown = [n for n, ok, _d in results if ok is None]
    (messages.success if not failed else messages.warning)(
        request, 'Validation run: ' + ('every check passed' if not failed and not unknown else
                                       f'{len(failed)} failed, {len(unknown)} could not be checked') + '.')
    return redirect(back + '#validation')
