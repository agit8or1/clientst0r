"""Read-only vault security summary (roadmap 151.20 dashboard, 151.22 setup guide).

Counts and states only. Nothing here decrypts, reads or returns a secret,
ciphertext, key, fingerprint or any value derived from one: every figure is a
count of rows, a status label, a key id label or a timestamp. Every query is
an aggregate, so the number of queries does not grow with the number of
entries, customers or incidents.

Scope: `summary(user)` returns install-wide figures for a user who holds
``vault_security_view`` (or ``_admin``) install-wide; for MSP staff who hold
it only at some customers it returns those customers' figures and leaves the
install-wide sections (keys, audit chain, hardware keys, rotation jobs,
detection rules, multi-factor coverage) out. Anyone else gets None.
"""
from __future__ import annotations

from typing import Optional

from django.db.models import Count, Q
from django.utils import timezone

UNKNOWN = 'unknown'


def viewer_scope(user):
    """('install', None) for an install-wide viewer, ('customers', {ids}) for MSP
    staff holding vault_security_view/admin at some customers, None otherwise.
    Fails closed: any error while resolving the scope means no access."""
    from .policy_state import can_view_vault_security
    if not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return None
    try:
        if can_view_vault_security(user, None):
            return ('install', None)
        from accounts.permission_utils import is_msp_staff, orgs_with_perm
        if not is_msp_staff(user):
            return None
        ids = set()
        for perm in ('vault_security_view', 'vault_security_admin'):
            found = orgs_with_perm(user, perm)
            if found is None:
                return ('install', None)
            ids |= set(found or ())
    except Exception:  # noqa: BLE001 - fail closed
        return None
    return ('customers', ids) if ids else None


def _counts(qs, field) -> dict:
    return {row[field]: row['n'] for row in qs.values(field).annotate(n=Count('pk')).order_by()}


def _encryption(scope_orgs):
    from vault.crypto import CRYPTO_VERSION_ENVELOPE
    from vault.models import Password, PersonalVault
    pw = Password.objects.all()
    if scope_orgs is not None:
        pw = pw.filter(organization_id__in=scope_orgs, is_personal=False)
    by_version = _counts(pw, 'crypto_version')
    out = {
        'entries_total': sum(by_version.values()),
        'entries_v3': sum(n for v, n in by_version.items() if v >= CRYPTO_VERSION_ENVELOPE),
    }
    out['entries_legacy'] = out['entries_total'] - out['entries_v3']
    if scope_orgs is None:
        pv = _counts(PersonalVault.objects.all(), 'crypto_version')
        out['personal_total'] = sum(pv.values())
        out['personal_v3'] = sum(n for v, n in pv.items() if v >= CRYPTO_VERSION_ENVELOPE)
        out['personal_legacy'] = out['personal_total'] - out['personal_v3']
    return out


def _keystore():
    """Mode, key id labels, recovery-kit state. No paths' contents, no
    fingerprints, no key material."""
    from vault import keystore
    from vault.crypto.keys import envelope_writes_enabled
    try:
        st = keystore.status()
    except Exception:  # noqa: BLE001 - shown as unknown, never as fine
        return {'mode': UNKNOWN, 'problems': ['the key store state could not be read'], 'warnings': [],
                'active_kid': None, 'key_count': 0, 'kit_state': UNKNOWN, 'kit_verified_at': None,
                'envelope_writes': UNKNOWN}
    if st['kit_current']:
        kit_state = 'current'
    elif st['kit_verified_at']:
        kit_state = 'outdated'
    else:
        kit_state = 'never'
    try:
        writes = envelope_writes_enabled()
    except Exception:  # noqa: BLE001
        writes = UNKNOWN
    return {
        'mode': st['mode'], 'problems': list(st['problems']), 'warnings': list(st['warnings']),
        'active_kid': st['active_kid'], 'key_count': len(st['present_kids']),
        'kit_state': kit_state if st['mode'] != 'legacy' else 'not_applicable',
        'kit_verified_at': st['kit_verified_at'], 'envelope_writes': writes,
    }


def _classifications(scope_orgs):
    from vault.models import Password
    from vault.models_classification import VaultClassificationPolicy
    pw = Password.objects.all()
    if scope_orgs is not None:
        pw = pw.filter(organization_id__in=scope_orgs, is_personal=False)
    agg = pw.aggregate(
        standard=Count('pk', filter=Q(classification='standard')),
        sensitive=Count('pk', filter=Q(classification='sensitive')),
        privileged=Count('pk', filter=Q(classification='privileged')),
        critical=Count('pk', filter=Q(classification='critical')),
        service=Count('pk', filter=Q(usage='service')),
        host_proof=Count('pk', filter=Q(protection='host_proof')),
        approval_flag=Count('pk', filter=Q(requires_reveal_approval=True)),
    )
    rows = VaultClassificationPolicy.objects.all()
    if scope_orgs is not None:
        rows = rows.filter(Q(organization__isnull=True) | Q(organization_id__in=scope_orgs))
    pol = rows.aggregate(global_rows=Count('pk', filter=Q(organization__isnull=True)),
                         customer_rows=Count('pk', filter=Q(organization__isnull=False)))
    agg.update(pol)
    return agg


def _approvals(scope_orgs):
    from vault.models import VaultRevealRequest
    from vault.models_approvals import VaultAccessGrant, VaultCheckout
    now = timezone.now()
    req = VaultRevealRequest.objects.filter(status='pending')
    grants = VaultAccessGrant.objects.filter(revoked_at__isnull=True, starts__lte=now, ends__gt=now)
    co = VaultCheckout.objects.filter(checked_in_at__isnull=True)
    if scope_orgs is not None:
        req = req.filter(password__organization_id__in=scope_orgs)
        grants = grants.filter(organization_id__in=scope_orgs)
        co = co.filter(organization_id__in=scope_orgs)
    co_agg = co.aggregate(active=Count('pk'), overdue=Count('pk', filter=Q(due_at__lt=now)))
    return {'pending_requests': req.count(), 'active_grants': grants.count(),
            'active_checkouts': co_agg['active'], 'overdue_checkouts': co_agg['overdue']}


def _detection(user, install):
    from vault import detection
    from vault.models_security import VaultSecurityIncident as Incident, VaultSuspension
    out = {}
    if install:
        configs = detection.rule_configs()
        out['rules_total'] = len(configs)
        out['rules_enforcing'] = sum(1 for c in configs.values() if c.enabled and c.enforcing)
        out['rules_disabled'] = sum(1 for c in configs.values() if not c.enabled)
        out['rules_monitor'] = out['rules_total'] - out['rules_enforcing'] - out['rules_disabled']
    qs = detection.visible_incidents(user)
    if qs is None:
        out.update(open=0, open_high=0)
    else:
        agg = qs.filter(status__in=(Incident.STATUS_OPEN, Incident.STATUS_ACK)).aggregate(
            open=Count('pk'),
            open_high=Count('pk', filter=Q(status=Incident.STATUS_OPEN, severity__in=('high', 'critical'))))
        out.update(agg)
    if install:
        now = timezone.now()
        out['suspensions'] = VaultSuspension.objects.filter(lifted_at__isnull=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now)).count()
    return out


def _lockdowns(scope_orgs):
    from vault.models_lockdown import VaultRotationTask, get_recovery_code_row
    from vault.models_security import VaultLockdown
    active = VaultLockdown.objects.filter(recovered_at__isnull=True)
    if scope_orgs is not None:
        active = active.filter(scope=VaultLockdown.SCOPE_CUSTOMER, organization_id__in=scope_orgs)
    by_scope = _counts(active, 'scope')
    labels = dict(VaultLockdown.SCOPE_CHOICES)
    out = {'active': sum(by_scope.values()),
           'by_scope': sorted((labels.get(k, k), n) for k, n in by_scope.items())}
    if scope_orgs is None:
        row = get_recovery_code_row()
        out['recovery_code_configured'] = bool(row and row.code_hash)
        out['open_rotation_tasks'] = VaultRotationTask.objects.filter(status=VaultRotationTask.STATUS_OPEN).count()
    return out


def _hardware_keys():
    from accounts import hardware_keys
    from accounts.models import ApprovedAuthenticator, PasskeyCredential
    keys = PasskeyCredential.objects.filter(security_key=True).aggregate(
        keys=Count('pk'), users=Count('user_id', distinct=True),
        attested=Count('pk', filter=Q(attestation_verified=True)))
    return {'mode': hardware_keys.get_mode(),
            'approved_models': ApprovedAuthenticator.objects.filter(enabled=True).count(), **keys}


def msp_accounts():
    """Active MSP staff and superusers."""
    from django.contrib.auth import get_user_model

    from accounts.models import UserProfile, UserType
    return get_user_model().objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(pk__in=UserProfile.objects.filter(user_type=UserType.STAFF).values('user_id')))


def without_second_factor(users):
    """The accounts of `users` without a confirmed authenticator app or a passkey."""
    from django_otp.plugins.otp_totp.models import TOTPDevice

    from accounts.models import PasskeyCredential
    return users.exclude(pk__in=TOTPDevice.objects.filter(confirmed=True).values('user_id')) \
        .exclude(pk__in=PasskeyCredential.objects.values('user_id'))


def _mfa():
    """Active MSP staff and superusers without a confirmed authenticator app or
    a passkey (vault reveals of MFA-classified entries need one)."""
    staff = msp_accounts()
    return {'staff': staff.count(), 'without_mfa': without_second_factor(staff).count()}


def _audit_chain():
    from audit.chain import VERIFY_STALE
    from audit.models import AuditChainState
    state = AuditChainState.objects.filter(pk=1).first()
    if state is None or not state.head_seq:
        return {'state': 'not_started', 'verified_at': None, 'head_seq': 0, 'first_broken_seq': None,
                'root_key_required': False}
    if state.verify_ok is False:
        st = 'broken'
    elif state.verified_at is None:
        st = 'never_verified'
    elif timezone.now() - state.verified_at >= VERIFY_STALE:
        st = 'stale'
    else:
        st = 'ok'
    return {'state': st, 'verified_at': state.verified_at, 'head_seq': state.head_seq,
            'first_broken_seq': state.first_broken_seq, 'root_key_required': state.root_key_required}


def _rotation():
    from vault.models_rotation import ACTIVE_STATUSES, VaultKeyRotationJob
    by_status = _counts(VaultKeyRotationJob.objects.all(), 'status')
    last = (VaultKeyRotationJob.objects.filter(status='complete', dry_run=False)
            .order_by('-finished_at').values('pk', 'kind', 'finished_at').first())
    return {'active': sum(n for s, n in by_status.items() if s in ACTIVE_STATUSES),
            'failed': by_status.get('failed', 0), 'complete': by_status.get('complete', 0),
            'last_complete': last}


def _section(fn, *args):
    """Run one section; an error marks it unknown instead of breaking the page
    (and never shows it as fine)."""
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception('vault security summary: %s failed', getattr(fn, '__name__', fn))
        return {UNKNOWN: True}


def summary(user, scope=None) -> Optional[dict]:
    scope = scope or viewer_scope(user)
    if scope is None:
        return None
    install = scope[0] == 'install'
    orgs = None if install else scope[1]
    out = {
        'install': install,
        'customer_count': None if install else len(orgs),
        'encryption': _section(_encryption, orgs),
        'classifications': _section(_classifications, orgs),
        'approvals': _section(_approvals, orgs),
        'detection': _section(_detection, user, install),
        'lockdowns': _section(_lockdowns, orgs),
    }
    if install:
        out.update({
            'keystore': _section(_keystore),
            'hardware_keys': _section(_hardware_keys),
            'mfa': _section(_mfa),
            'audit_chain': _section(_audit_chain),
            'rotation': _section(_rotation),
        })
    return out


def dashboard_link(user, org):
    """The Vault Security dashboard filtered on `org` when `user` may see that
    customer there (151.20 links from Customer 360 and the customer security
    reports), else None. Never raises."""
    try:
        scope = viewer_scope(user)
        org_id = getattr(org, 'pk', org)
        if scope is None or org_id is None or (scope[0] != 'install' and org_id not in scope[1]):
            return None
        from django.urls import reverse
        return reverse('vault:security_dashboard') + f'?customer={int(org_id)}'
    except Exception:  # noqa: BLE001
        return None
