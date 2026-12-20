"""Applying a vault security profile and the validation run (roadmap 151.22).

What a profile sets (only settings an administrator can change on the web
without a key operation; every change is the same change its own page makes):

  detection rule modes    Standard: every enforceable rule in monitor mode.
                          Enhanced: the volume rules (reveal_burst_suspend,
                          unlock_failures) enforcing, the others monitoring.
                          Maximum: every enforceable rule enforcing (also the
                          unrecognised-device step-up).
  detection rules on      every rule switched on.
  incident e-mail         on.
  hardware-key mode       Standard: unchanged. Enhanced: at least optional.
                          Maximum: enforced by rules (accounts.hardware_keys
                          refuses it when the rules would lock out every vault
                          security administrator; rules are added on the
                          Security keys page).

Custom: the administrator picks each of these values; only what differs from
the current state is saved.

What no profile does: create or rotate keys, switch envelope writes or the
migration (Vault Migration with its own preflight, dry run and recovery-kit
requirement), classify entries or edit classification policies (Vault
Classifications), set the lockdown recovery code (shown once, its own form),
or anything host-proof.

Recovery gate: applying a profile is refused until recovery is ready, because
enforcing controls without a way back can lock the install out: the lockdown
recovery code is set and, in root-key mode, a verified recovery kit covers the
current root keys (vault.keystore). The plan shows the gate's problems.

apply_profile() runs in one transaction with a durable audit row (no audit,
no change) listing exactly what changed (before / after).

validation_run(): read-only checks of the controls (key store, recovery kit,
audit chain verification, policy service fails closed, detection rules
readable, lockdown recovery code, notifications), recorded in the audit log
only (the latest result is read back from it).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from django.db import transaction

PROFILE_KEYS = ('standard', 'enhanced', 'maximum', 'custom')
CONFIRM_PREFIX = 'APPLY'
VOLUME_RULES = ('reveal_burst_suspend', 'unlock_failures')
HW_RANK = {'disabled': 0, 'optional': 1, 'enforced_by_rules': 2}


class ProfileError(Exception):
    """A profile that cannot be applied (message shown to the administrator)."""


@dataclass
class Change:
    what: str
    key: str
    before: object
    after: object


@dataclass
class Plan:
    profile: str
    changes: list = field(default_factory=list)
    gate_problems: list = field(default_factory=list)

    @property
    def empty(self):
        return not self.changes


def confirmation_phrase(profile) -> str:
    return f'{CONFIRM_PREFIX} {profile.upper()}'


def _enforceable_rules():
    from . import detection
    return [k for k in detection.RULE_ORDER if detection.RULES[k].enforceable]


def target_values(profile, custom=None):
    """{'modes': {rule: mode}, 'enabled': bool, 'notify_email': bool, 'hardware_mode': str|None}."""
    custom = custom or {}
    rules = _enforceable_rules()
    if profile == 'custom':
        return _custom_target_values(rules, custom)
    modes, hw = _fixed_profile_modes(profile, rules)
    return {'modes': modes, 'enabled': True, 'notify_email': True, 'hardware_mode': hw, 'hardware_exact': False}


def _fixed_profile_modes(profile, rules):
    """(rule modes, hardware key mode) of a predefined profile; ProfileError for an unknown one."""
    if profile == 'standard':
        return {k: 'monitor' for k in rules}, None
    if profile == 'enhanced':
        return {k: ('enforce' if k in VOLUME_RULES else 'monitor') for k in rules}, 'optional'
    if profile == 'maximum':
        return {k: 'enforce' for k in rules}, 'enforced_by_rules'
    raise ProfileError('Choose a profile.')


def _custom_target_values(rules, custom):
    modes = {k: custom.get('modes', {}).get(k) for k in rules if custom.get('modes', {}).get(k)}
    hw = custom.get('hardware_mode') or None
    bad = [m for m in modes.values() if m not in ('monitor', 'enforce')]
    if bad or (hw is not None and hw not in HW_RANK):
        raise ProfileError('Choose monitor or enforce for each rule and a valid security key mode.')
    return {'modes': modes, 'enabled': None, 'notify_email': custom.get('notify_email'), 'hardware_mode': hw,
            'hardware_exact': True}


def gate_problems():
    """Why a profile cannot be applied yet (empty = recovery is ready)."""
    from . import lockdown
    problems = []
    try:
        if not lockdown.recovery_code_configured():
            problems.append('Set the emergency lockdown recovery code first (step 3).')
    except Exception:  # noqa: BLE001 - unknown is not ready
        problems.append('The lockdown recovery code state could not be read.')
    try:
        from . import keystore
        st = keystore.status()
        if st['mode'] == 'error':
            problems.append('The root key file has problems (manage.py vault_keys status).')
        elif st['mode'] != 'legacy' and not st['kit_current']:
            problems.append('Verify a recovery kit that covers the current root keys first (step 2).')
    except Exception:  # noqa: BLE001
        problems.append('The key store state could not be read.')
    return problems


def plan(profile, custom=None) -> Plan:
    """Exactly what applying `profile` would change now (nothing is saved)."""
    from accounts import hardware_keys

    from . import detection
    from .models_security import VaultSecuritySettings
    target = target_values(profile, custom)
    configs = detection.rule_configs()
    out = Plan(profile=profile, gate_problems=gate_problems())
    for key, mode in target['modes'].items():
        if configs[key].mode != mode:
            out.changes.append(Change(f'Detection rule "{detection.RULES[key].label}" mode', f'rule:{key}:mode',
                                      configs[key].mode, mode))
    if target['enabled']:
        for key in detection.RULE_ORDER:
            if not configs[key].enabled:
                out.changes.append(Change(f'Detection rule "{detection.RULES[key].label}"', f'rule:{key}:enabled',
                                          'off', 'on'))
    if target['notify_email'] is not None:
        row = VaultSecuritySettings.objects.filter(pk=1).values('notify_email').first()  # never created on a read
        current = row['notify_email'] if row else VaultSecuritySettings._meta.get_field('notify_email').default
        if bool(current) != bool(target['notify_email']):
            out.changes.append(Change('E-mail about new high and critical incidents', 'notify_email',
                                      'on' if current else 'off', 'on' if target['notify_email'] else 'off'))
    hw = target['hardware_mode']
    if hw is not None:
        current = hardware_keys.get_mode()
        if (current != hw) if target.get('hardware_exact') else (HW_RANK.get(current, 0) < HW_RANK[hw]):
            out.changes.append(Change('Hardware security key mode', 'hardware_mode', current, hw))
    return out


def _apply_rule_change(ch, configs, user):
    from .models_detection import VaultDetectionRule
    _r, key, attr = ch.key.split(':')
    c = configs[key]
    row, _created = VaultDetectionRule.objects.get_or_create(
        key=key, defaults={'enabled': c.enabled, 'mode': c.mode, 'threshold': c.threshold,
                           'window_seconds': c.window_seconds, 'suspend_seconds': c.suspend_seconds,
                           'severity': c.severity})
    if attr == 'mode':
        row.mode = ch.after
    else:
        row.enabled = True
    row.updated_by = user
    row.save()


def _apply_change(ch, configs, user, request):
    """Write one planned change (inside apply_profile's transaction)."""
    from accounts import hardware_keys

    from .models_security import VaultSecuritySettings
    if ch.key.startswith('rule:'):
        _apply_rule_change(ch, configs, user)
    elif ch.key == 'notify_email':
        sec = VaultSecuritySettings.get_solo()
        sec.notify_email = ch.after == 'on'
        sec.updated_by = user
        sec.save()
    elif ch.key == 'hardware_mode':
        try:
            hardware_keys.set_mode(ch.after, by=user, request=request)
        except hardware_keys.HardwareKeyError as exc:
            raise ProfileError(str(exc)) from None


def apply_profile(profile, *, user, request=None, confirm='', custom=None) -> Plan:
    """Apply the plan. The caller checked install-wide vault_security_admin
    and a confirmed identity. Raises ProfileError (nothing changed) or
    audit.guard.AuditUnavailable (nothing changed)."""
    from audit.vault_fields import require_security_audit
    if (confirm or '').strip() != confirmation_phrase(profile):
        raise ProfileError(f'Type "{confirmation_phrase(profile)}" exactly to apply the profile.')
    p = plan(profile, custom)
    if p.gate_problems:
        raise ProfileError('Recovery is not ready: ' + ' '.join(p.gate_problems))
    if p.empty:
        raise ProfileError('Nothing to change: the install already matches this profile.')
    from . import detection
    configs = detection.rule_configs()
    with transaction.atomic():
        for ch in p.changes:
            _apply_change(ch, configs, user, request)
        require_security_audit(
            'vault_security_profile_applied', user=user, request=request, object_type='vault_security_settings',
            object_id=1, object_repr='Vault security profile',
            description=f'Vault security profile "{profile}" applied: {len(p.changes)} change(s)',
            extra={'profile': profile,
                   'changes': [{'what': c.key, 'before': str(c.before), 'after': str(c.after)} for c in p.changes]})
    return p


# --- validation run ------------------------------------------------------------------------

VALIDATION_OPERATION = 'vault_security_validation_run'


def validation_run(*, user, request=None):
    """Read-only checks; returns [(check, ok|None, detail)] and records them
    in one audit row. ok None = could not be evaluated (never a pass)."""
    from audit.guard import audit_or_report
    results = []

    def add(name, fn):
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            ok, detail = None, f'could not be checked ({type(exc).__name__})'
        results.append((name, ok, detail))

    def keys():
        from . import keystore
        st = keystore.status()
        if st['mode'] == 'legacy':
            return None, 'legacy mode: no root key file (nothing to verify)'
        if st['problems']:
            return False, '; '.join(st['problems'])[:300]
        return bool(st['kit_current']), ('recovery kit verified and current' if st['kit_current']
                                         else 'no verified recovery kit covers the current root keys')

    def chain():
        from audit import chain as audit_chain
        ok, problems = audit_chain.verify(record=True, max_problems=5)
        return bool(ok), 'audit chain verified' if ok else '; '.join(str(p) for p in problems)[:300]

    def fails_closed():
        from django.contrib.auth.models import AnonymousUser

        from .policy import AccessRequest, decide
        decision = decide(AccessRequest(user=AnonymousUser(), request=None, channel='system',
                                        action='reveal_password', credential=None))
        return (not decision.allowed), f'an anonymous system request is refused ({decision.code})'

    def rules():
        from . import detection
        configs = detection.rule_configs()
        off = [k for k, c in configs.items() if not c.enabled]
        return (not off), (f'{len(configs)} rules readable, all on' if not off
                           else f'switched off: {", ".join(off)}')

    def code():
        from . import lockdown
        ok = lockdown.recovery_code_configured()
        return ok, 'lockdown recovery code set' if ok else 'no lockdown recovery code'

    def notify():
        from .models_security import VaultSecuritySettings
        ok = VaultSecuritySettings.get_solo().notify_email
        return bool(ok), 'incident e-mail on' if ok else 'incident e-mail off'

    add('Root key and recovery kit', keys)
    add('Audit chain', chain)
    add('Policy service refuses unauthenticated access', fails_closed)
    add('Detection rules', rules)
    add('Lockdown recovery code', code)
    add('Incident notifications', notify)
    passed = all(ok is not False for _n, ok, _d in results)
    audit_or_report(VALIDATION_OPERATION, user=user, request=request, action='update',
                    object_type='vault_security_settings', object_id=1, object_repr='Vault security validation',
                    description=f'Vault security validation run: {"passed" if passed else "problems found"}',
                    extra_data={'event_class': 'vault', 'results': [
                        {'check': n, 'ok': ok, 'detail': d} for n, ok, d in results]},
                    success=passed)
    return results


def latest_validation():
    """(when, by, results) of the last validation run from the audit log, or None."""
    from audit.models import AuditLog
    row = (AuditLog.objects.filter(extra_data__operation=VALIDATION_OPERATION).order_by('-timestamp', '-id')
           .values('timestamp', 'username', 'extra_data').first())
    if row is None:
        return None
    return row['timestamp'], row['username'], (row['extra_data'] or {}).get('results') or []
