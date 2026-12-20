"""Vault security score, 0-100, higher is better (roadmap 151.20,
ARCHITECTURE.md section 12).

Computed from the read-only summary (vault.security_summary) and password
health (vault.password_health): every check is ``pass``, ``fail`` (with its
deduction, an explanation and the page that fixes it) or ``unknown``. An
unknown check deducts nothing and is never shown as a pass; the share of
checks that are known is the score's coverage. Install-wide checks are left
out for a viewer limited to some customers (``out_of_scope``).

Deductions (maximum points):
  legacy-format entries ......... 15 x share of entries on the legacy format
  root key not in use ........... 10 (legacy mode; key store problems also 10)
  recovery kit not current ...... 10 (root-key mode only)
  staff without MFA ............. 15 x share of staff and superusers without MFA
  audit chain ................... 15 broken, 5 never verified or older than two days
  open high/critical incidents .. 5 each, at most 10
  lockdown recovery code ........ 5 when not set
  detection rules switched off .. 2 each, at most 6
  overdue checkouts ............. 3 when any
  open post-lockdown rotations .. 1 each, at most 5
  failed key rotation jobs ...... 5 when any
  weak passwords ................ 10 x share of server-readable entries
  expired passwords ............. 5 x share
  stale passwords ............... 5 x share
  compromised passwords ......... 10 x share of breach-checked entries
  reused passwords .............. 10 x share of the entries the last reuse check read

Shares are rounded to whole points (ROUND_HALF_UP), so one weak password
among a thousand deducts nothing; a check with a non-zero count but a zero
deduction is still listed as failed with 0 points.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

PASS, FAIL, UNKNOWN, OUT_OF_SCOPE = 'pass', 'fail', 'unknown', 'out_of_scope'


@dataclass
class Check:
    key: str
    label: str
    state: str
    deduction: int = 0
    explanation: str = ''
    link: str = ''
    drill: str = ''          # password_health list key for a drill-down
    detail: dict = field(default_factory=dict)


def _share(points, part, whole) -> int:
    if not whole:
        return 0
    value = Decimal(points) * Decimal(part) / Decimal(whole)
    return int(value.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _unknown(section) -> bool:
    return not isinstance(section, dict) or bool(section.get('unknown'))


def _url(name, *args):
    from django.urls import NoReverseMatch, reverse
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def checks(summary: dict, health: dict) -> list:
    install = bool(summary.get('install'))
    out = []
    enc = summary.get('encryption')
    if _unknown(enc):
        out.append(Check('encryption', 'Encryption format', UNKNOWN, explanation='The entry counts could not be read.'))
    else:
        total, legacy = enc.get('entries_total', 0), enc.get('entries_legacy', 0)
        if legacy:
            out.append(Check('encryption', 'Encryption format', FAIL, _share(15, legacy, total),
                             f'{legacy} of {total} entries still use the legacy format (application master key).',
                             _url('vault:migration'), 'legacy', {'legacy': legacy, 'total': total}))
        else:
            out.append(Check('encryption', 'Encryption format', PASS,
                             explanation=f'All {total} entries use envelope encryption.' if total
                             else 'No entries yet.'))
    ks = summary.get('keystore')
    if not install:
        out.append(Check('keystore', 'Root key and recovery kit', OUT_OF_SCOPE))
    elif _unknown(ks) or ks.get('mode') == 'unknown':
        out.append(Check('keystore', 'Root key and recovery kit', UNKNOWN,
                         explanation='The key store state could not be read.'))
    else:
        link = _url('vault:key_rotation') or _url('vault:security_dashboard')
        if ks.get('mode') == 'legacy':
            out.append(Check('keystore', 'Root key', FAIL, 10,
                             'The vault root key file is not set up: entries are protected by the application '
                             'master key only (manage.py vault_keys init).', link))
        elif ks.get('problems'):
            out.append(Check('keystore', 'Root key', FAIL, 10, '; '.join(ks['problems'])[:300], link))
        else:
            out.append(Check('keystore', 'Root key', PASS, explanation=f'Active root key {ks.get("active_kid")}.'))
            if ks.get('kit_state') == 'current':
                out.append(Check('recovery_kit', 'Recovery kit', PASS,
                                 explanation='A verified recovery kit covers the current root keys.'))
            else:
                out.append(Check('recovery_kit', 'Recovery kit', FAIL, 10,
                                 'No verified recovery kit covers the current root keys: losing the key file '
                                 'would lose every envelope-encrypted entry (manage.py vault_keys kit verify).',
                                 link))
    mfa = summary.get('mfa')
    if not install:
        out.append(Check('mfa', 'Multi-factor authentication', OUT_OF_SCOPE))
    elif _unknown(mfa):
        out.append(Check('mfa', 'Multi-factor authentication', UNKNOWN, explanation='Could not be read.'))
    elif mfa.get('without_mfa'):
        out.append(Check('mfa', 'Multi-factor authentication', FAIL,
                         _share(15, mfa['without_mfa'], mfa.get('staff') or 0),
                         f'{mfa["without_mfa"]} of {mfa.get("staff")} staff accounts have no authenticator app '
                         'or passkey.', _url('accounts:user_list')))
    else:
        out.append(Check('mfa', 'Multi-factor authentication', PASS,
                         explanation='Every staff account has an authenticator app or passkey.'))
    chain = summary.get('audit_chain')
    if not install:
        out.append(Check('audit_chain', 'Audit chain', OUT_OF_SCOPE))
    elif _unknown(chain) or chain.get('state') == 'not_started':
        out.append(Check('audit_chain', 'Audit chain', UNKNOWN,
                         explanation='The audit chain has no sealed entries yet or could not be read.'))
    elif chain['state'] == 'broken':
        out.append(Check('audit_chain', 'Audit chain', FAIL, 15,
                         f'The audit chain is broken at entry {chain.get("first_broken_seq")}.',
                         _url('audit:integrity')))
    elif chain['state'] in ('stale', 'never_verified'):
        out.append(Check('audit_chain', 'Audit chain', FAIL, 5,
                         'The audit chain was not verified in the last two days.', _url('audit:integrity')))
    else:
        out.append(Check('audit_chain', 'Audit chain', PASS, explanation='Verified in the last two days.'))
    det = summary.get('detection')
    if _unknown(det):
        out.append(Check('incidents', 'Open incidents', UNKNOWN, explanation='Could not be read.'))
    else:
        high = det.get('open_high', 0)
        out.append(Check('incidents', 'Open high and critical incidents', FAIL if high else PASS,
                         min(10, 5 * high), f'{high} open high or critical incident(s).' if high
                         else 'No open high or critical incident.', _url('vault:security_incidents')))
        if install and 'rules_disabled' in det:
            off = det.get('rules_disabled', 0)
            out.append(Check('detection', 'Detection rules', FAIL if off else PASS, min(6, 2 * off),
                             f'{off} detection rule(s) switched off.' if off else 'Every detection rule is on.',
                             _url('vault:security_detection')))
    lock = summary.get('lockdowns')
    if not install:
        out.append(Check('recovery_code', 'Lockdown recovery code', OUT_OF_SCOPE))
    elif _unknown(lock):
        out.append(Check('recovery_code', 'Lockdown recovery code', UNKNOWN, explanation='Could not be read.'))
    else:
        ok = lock.get('recovery_code_configured')
        out.append(Check('recovery_code', 'Lockdown recovery code', PASS if ok else FAIL, 0 if ok else 5,
                         'Set.' if ok else 'Not set: an emergency lockdown cannot be activated.',
                         _url('vault:lockdown_overview')))
        tasks = lock.get('open_rotation_tasks', 0)
        out.append(Check('rotation_tasks', 'Rotation after a lockdown', FAIL if tasks else PASS, min(5, tasks),
                         f'{tasks} credential(s) disclosed before a lockdown are not rotated yet.' if tasks
                         else 'No open rotation task.', _url('vault:lockdown_overview')))
    appr = summary.get('approvals')
    if _unknown(appr):
        out.append(Check('checkouts', 'Overdue checkouts', UNKNOWN, explanation='Could not be read.'))
    else:
        overdue = appr.get('overdue_checkouts', 0)
        out.append(Check('checkouts', 'Overdue checkouts', FAIL if overdue else PASS, 3 if overdue else 0,
                         f'{overdue} checkout(s) past their due time.' if overdue else 'None overdue.',
                         _url('vault:access_overview')))
    rot = summary.get('rotation')
    if install:
        if _unknown(rot):
            out.append(Check('rotation_jobs', 'Key rotation jobs', UNKNOWN, explanation='Could not be read.'))
        else:
            failed = rot.get('failed', 0)
            out.append(Check('rotation_jobs', 'Key rotation jobs', FAIL if failed else PASS, 5 if failed else 0,
                             f'{failed} key rotation job(s) failed.' if failed else 'No failed job.',
                             _url('vault:key_rotation')))
    out.extend(_health_checks(health))
    return out


def _health_checks(health):
    if not isinstance(health, dict) or health.get('unknown'):
        return [Check('password_health', 'Password health', UNKNOWN, explanation='Could not be read.')]
    base = health.get('with_password', 0)
    out = []
    for key, label, points, text in (
            ('weak', 'Weak passwords', 10, 'entries have a weak password (strength below 50 when saved).'),
            ('expired', 'Expired passwords', 5, 'entries are past their expiry date.'),
            ('stale', 'Stale passwords', 5, 'entries were not changed for a year.')):
        n = health.get(key, 0)
        out.append(Check(key, label, FAIL if n else PASS, _share(points, n, base),
                         f'{n} of {base} {text}' if n else f'None of {base} entries.', drill=key if n else ''))
    checked = health.get('breach_checked', 0)
    if not checked:
        out.append(Check('compromised', 'Breached passwords', UNKNOWN,
                         explanation='No entry has been breach-checked yet.'))
    else:
        n = health.get('compromised', 0)
        out.append(Check('compromised', 'Breached passwords', FAIL if n else PASS, _share(10, n, checked),
                         f'{n} of {checked} checked entries were found in a breach.' if n
                         else f'None of {checked} checked entries.', drill='compromised' if n else ''))
    reuse = health.get('reuse') or {}
    if reuse.get('state') != 'known':
        out.append(Check('reused', 'Reused passwords', UNKNOWN,
                         explanation='No reuse check of the last 30 days covers every customer in view '
                                     '(an administrator runs it on this page).'))
    else:
        n, checked = reuse.get('reused', 0), reuse.get('checked', 0)
        out.append(Check('reused', 'Reused passwords', FAIL if n else PASS, _share(10, n, checked),
                         f'{n} of {checked} entries share their password with another entry of the same '
                         'customer.' if n else f'No reuse among {checked} entries.', drill='reused' if n else ''))
    if health.get('host_proof'):
        out.append(Check('host_proof_health', 'High-security entries', UNKNOWN,
                         explanation=f'{health["host_proof"]} high-security entries are encrypted in the browser; '
                                     'the server cannot judge their passwords.', drill='host_proof'))
    return out


def score(summary: dict, health: dict) -> dict:
    items = checks(summary, health)
    counted = [c for c in items if c.state != OUT_OF_SCOPE]
    known = [c for c in counted if c.state != UNKNOWN]
    deducted = sum(c.deduction for c in known if c.state == FAIL)
    return {
        'score': max(0, 100 - deducted),
        'deducted': deducted,
        'checks': items,
        'failed': [c for c in items if c.state == FAIL],
        'unknown': [c for c in items if c.state == UNKNOWN],
        'coverage': (round(100 * len(known) / len(counted)) if counted else 0),
    }
