"""
Optional hardware security keys (151.11, WP-07, ARCHITECTURE §5).

Off by default (HardwareKeySettings.mode = disabled): sign-in, passkeys and
authenticator codes work exactly as before. The three modes:

* disabled           nothing is offered or enforced;
* optional           users may register security keys; nothing is required;
* enforced_by_rules  HardwareKeyRequirement rules (per user, role, customer,
                     credential classification or credential) make vault
                     secrets need a step-up made with an approved hardware key.

A credential is an approved hardware key only when it is confirmed, not
revoked, carries no clone warning, is not backup eligible and not backed up
(a synchronised passkey never qualifies), and either

* its AAGUID has an enabled ApprovedAuthenticator entry and its attestation
  chained to one of that entry's roots that is still configured
  (approved_attested), or
* the entry has attestation_required off and a different administrator
  approved this credential individually (approved_manual, shown as weaker).

Being non-synchronised alone never qualifies. All of it is re-checked on
every use (`is_approved_hardware`), so a revocation, a disabled entry or a
removed root applies at the next disclosure.

Lost keys: a vault security administrator requests a HardwareKeyExemption
(at most 24 hours, reason required); a different administrator approves it,
or in single-administrator mode the requester activates it after a waiting
period. While active, the user's ordinary step-up satisfies a hardware-key
requirement. Exemptions do not touch host-proof key material and are not a
way around any other vault control.

Every change is written to the audit log before it is committed
(audit.guard.require_audit; refused when that fails).
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

EXEMPTION_MAX_HOURS = 24
SINGLE_ADMIN_EXEMPTION_DELAY = timedelta(hours=1)
REASON_MIN_LENGTH = 10


class HardwareKeyError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _models():
    from . import models
    return models


# --- mode ------------------------------------------------------------------------------

def get_mode() -> str:
    m = _models()
    row = m.HardwareKeySettings.objects.filter(pk=1).only('mode').first()
    return row.mode if row is not None else m.HardwareKeySettings.MODE_DISABLED


def enrolment_available() -> bool:
    return get_mode() != _models().HardwareKeySettings.MODE_DISABLED


def enforcing() -> bool:
    return get_mode() == _models().HardwareKeySettings.MODE_ENFORCED


def _bump_policy_generation():
    """Vault decisions cache per policy generation; a rule or mode change
    applies on the next request on every worker."""
    try:
        from vault.generation import bump_policy_generation
        bump_policy_generation()
    except Exception:  # noqa: BLE001 - rules are read live; the bump is only a cache hint
        logger.warning('Could not bump the vault policy generation after a hardware key change')


def _audit(request, user, action, description, *, obj=None, object_type='hardware_key', extra=None):
    from audit.guard import require_audit
    require_audit(
        'hardware_key_' + action, request=request, user=user, action=action, object_type=object_type,
        object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255] if obj is not None else '',
        description=description, extra_data=dict(extra or {}, source='hardware_keys'))


def set_mode(mode, *, by, request=None):
    """Change the install mode. Switching to enforced_by_rules is refused
    when the existing rules would leave every administrator without vault
    access (no approved key, no exemption)."""
    m = _models()
    if mode not in dict(m.HardwareKeySettings.MODE_CHOICES):
        raise HardwareKeyError('Unknown mode.')
    if mode == m.HardwareKeySettings.MODE_ENFORCED:
        rules = list(m.HardwareKeyRequirement.objects.all())
        if all_administrators_locked_out(rules):
            raise HardwareKeyError('Every vault security administrator would be locked out of vault secrets: '
                                   'at least one of them needs an approved security key first.')
    with transaction.atomic():
        row = m.HardwareKeySettings.get_solo()
        old = row.mode
        if old == mode:
            return row
        row.mode = mode
        row.updated_by = by
        row.save()
        _audit(request, by, 'update', f'Hardware security key mode changed from {old} to {mode}',
               obj=row, object_type='hardware_key_settings', extra={'old': old, 'new': mode})
        _bump_policy_generation()
    return row


# --- approved authenticators -----------------------------------------------------------

def entry_for(aaguid):
    from .webauthn_attestation import normalise_aaguid
    aaguid = normalise_aaguid(aaguid)
    if not aaguid:
        return None
    return _models().ApprovedAuthenticator.objects.filter(aaguid=aaguid, enabled=True).first()


def trust_roots_for(aaguid) -> list:
    from .webauthn_attestation import TrustRootError, parse_trust_roots
    entry = entry_for(aaguid)
    if entry is None:
        return []
    try:
        return parse_trust_roots(entry.trust_roots_pem)
    except TrustRootError:
        return []


def save_authenticator(*, by, request=None, aaguid, name, trust_roots_pem='', attestation_required=True,
                       notes='', enabled=True, instance=None):
    from .webauthn_attestation import TrustRootError, normalise_aaguid, parse_trust_roots
    m = _models()
    aaguid = normalise_aaguid(aaguid)
    if not aaguid:
        raise HardwareKeyError('Enter the AAGUID as 32 hexadecimal digits (dashes optional).')
    name = ' '.join(str(name or '').split())[:100]
    if not name:
        raise HardwareKeyError('Enter a name.')
    try:
        roots = parse_trust_roots(trust_roots_pem)
    except TrustRootError as exc:
        raise HardwareKeyError(str(exc))
    if attestation_required and not roots:
        raise HardwareKeyError('Attestation is required for this authenticator: paste its root certificate(s).')
    qs = m.ApprovedAuthenticator.objects.filter(aaguid=aaguid)
    if instance is not None:
        qs = qs.exclude(pk=instance.pk)
    if qs.exists():
        raise HardwareKeyError('That AAGUID is already listed.')
    with transaction.atomic():
        entry = instance or m.ApprovedAuthenticator(added_by=by)
        entry.aaguid, entry.name = aaguid, name
        entry.trust_roots_pem = (trust_roots_pem or '').strip()
        entry.attestation_required = bool(attestation_required)
        entry.notes = str(notes or '')[:2000]
        entry.enabled = bool(enabled)
        entry.save()
        _audit(request, by, 'update' if instance is not None else 'create',
               f'Approved authenticator "{name}" saved', obj=entry, object_type='approved_authenticator',
               extra={'aaguid': aaguid, 'roots': len(roots), 'attestation_required': entry.attestation_required,
                      'enabled': entry.enabled})
        _bump_policy_generation()
    return entry


def delete_authenticator(entry, *, by, request=None):
    with transaction.atomic():
        _audit(request, by, 'delete', f'Approved authenticator "{entry.name}" removed', obj=entry,
               object_type='approved_authenticator', extra={'aaguid': entry.aaguid})
        entry.delete()
        _bump_policy_generation()


# --- classification ----------------------------------------------------------------------

def class_at_registration(registration) -> tuple:
    """(hardware_class, attestation_verified, root fingerprint) for a new
    security-key registration (accounts.webauthn_attestation result)."""
    m = _models().PasskeyCredential
    cred, att = registration.credential, registration.attestation
    if att.verified and not cred.backup_eligible and not cred.backup_state:
        return m.HARDWARE_ATTESTED, True, att.root_fingerprint
    return m.HARDWARE_UNVERIFIED, bool(att.verified), att.root_fingerprint if att.verified else ''


def is_approved_hardware(cred) -> bool:
    """Re-checked on every use (ARCHITECTURE §5.2, §5.4)."""
    m = _models().PasskeyCredential
    if cred is None or not cred.confirmed or cred.revoked_at is not None or cred.clone_warning:
        return False
    if cred.backup_eligible or cred.backup_state:
        return False
    entry = entry_for(cred.aaguid)
    if entry is None:
        return False
    if cred.hardware_class == m.HARDWARE_ATTESTED:
        from .webauthn_attestation import root_fingerprints
        return bool(cred.attestation_verified and cred.attestation_chain_fingerprint
                    and cred.attestation_chain_fingerprint in root_fingerprints(entry.trust_roots_pem))
    if cred.hardware_class == m.HARDWARE_MANUAL:
        return bool(not entry.attestation_required and cred.approved_by_id and cred.approved_at
                    and cred.approved_by_id != cred.user_id)
    return False


def current_class(cred) -> str:
    m = _models().PasskeyCredential
    return cred.hardware_class if is_approved_hardware(cred) else m.HARDWARE_UNVERIFIED


def approved_keys(user):
    if user is None or not getattr(user, 'pk', None):
        return []
    creds = _models().PasskeyCredential.objects.filter(
        user_id=user.pk, confirmed=True, revoked_at__isnull=True, clone_warning=False,
        backup_eligible=False, backup_state=False).exclude(hardware_class='unverified')
    return [c for c in creds if is_approved_hardware(c)]


def has_approved_key(user) -> bool:
    return bool(approved_keys(user))


def credential_approved_for(user, credential_pk) -> bool:
    """The step-up credential still belongs to `user` and is still approved."""
    if not credential_pk or user is None:
        return False
    cred = _models().PasskeyCredential.objects.filter(pk=credential_pk, user_id=getattr(user, 'pk', None)).first()
    return is_approved_hardware(cred)


# --- rules -----------------------------------------------------------------------------

def user_role_ids(user) -> set:
    m = _models()
    ids = set()
    profile = m.UserProfile.objects.filter(user_id=user.pk).values_list('global_role_template_id', flat=True).first()
    if profile:
        ids.add(profile)
    memberships = m.Membership.objects.filter(user_id=user.pk, is_active=True)
    ids.update(r for r in memberships.values_list('role_template_id', flat=True) if r)
    ids.update(m.Membership.additional_roles.through.objects
               .filter(membership__in=memberships).values_list('roletemplate_id', flat=True))
    return ids


def _credential_facts(credential):
    """(organization_id, classification, password_pk) of a vault entry; a
    personal vault item (My Vault) has none of them."""
    if credential is None:
        return None, '', None
    from vault.models import Password
    if not isinstance(credential, Password):
        return None, '', None
    return credential.organization_id, getattr(credential, 'classification', '') or '', credential.pk


def matching_rules(user, credential=None, organization_id=None):
    """The rules that apply to this user acting on this credential."""
    m = _models()
    R = m.HardwareKeyRequirement
    org_id, classification, password_pk = _credential_facts(credential)
    if org_id is None and credential is None:
        org_id = organization_id
    q = Q(scope=R.SCOPE_USER, user_id=user.pk)
    roles = user_role_ids(user)
    if roles:
        q |= Q(scope=R.SCOPE_ROLE, role_template_id__in=roles)
    if org_id is not None:
        q |= Q(scope=R.SCOPE_CUSTOMER, organization_id=org_id)
    if classification:
        q |= Q(scope=R.SCOPE_CLASSIFICATION, classification=classification)
    if password_pk is not None:
        q |= Q(scope=R.SCOPE_CREDENTIAL, password_pk=password_pk)
    return R.objects.filter(q)


def required_for(user, credential=None, organization_id=None) -> bool:
    if user is None or not getattr(user, 'pk', None) or not enforcing():
        return False
    return matching_rules(user, credential, organization_id).exists()


def required_for_request(req) -> bool:
    """vault.policy_state adapter: does a rule demand a hardware key here?"""
    return required_for(getattr(req, 'user', None), getattr(req, 'credential', None),
                        getattr(req, 'organization_id', None))


def clean_rule(data, *, by=None):
    """An unsaved HardwareKeyRequirement from posted fields, or HardwareKeyError."""
    m = _models()
    R = m.HardwareKeyRequirement
    scope = data.get('scope', '')
    if scope not in dict(R.SCOPE_CHOICES):
        raise HardwareKeyError('Choose what the rule applies to.')
    rule = R(scope=scope, created_by=by, note=' '.join(str(data.get('note', '')).split())[:255])

    def _int(name):
        try:
            return int(data.get(name) or 0) or None
        except (TypeError, ValueError):
            return None
    if scope == R.SCOPE_USER:
        user = get_user_model().objects.filter(pk=_int('user'), is_active=True).first()
        if user is None:
            raise HardwareKeyError('Choose an active user.')
        rule.user = user
    elif scope == R.SCOPE_ROLE:
        role = m.RoleTemplate.objects.filter(pk=_int('role_template')).first()
        if role is None:
            raise HardwareKeyError('Choose a role.')
        rule.role_template = role
    elif scope == R.SCOPE_CUSTOMER:
        from core.models import Organization
        org = Organization.objects.filter(pk=_int('organization')).first()
        if org is None:
            raise HardwareKeyError('Choose a customer.')
        rule.organization = org
    elif scope == R.SCOPE_CLASSIFICATION:
        from vault.classification import CLASSIFICATIONS
        value = str(data.get('classification', ''))
        if value not in CLASSIFICATIONS:
            raise HardwareKeyError('Choose a classification.')
        rule.classification = value
    else:
        from vault.models import Password
        pk = _int('password_pk')
        if pk is None or not Password.objects.filter(pk=pk).exists():
            raise HardwareKeyError('Enter the id of an existing vault entry.')
        rule.password_pk = pk
    duplicate = R.objects.filter(scope=scope, user=rule.user_id, role_template=rule.role_template_id,
                                 organization=rule.organization_id, classification=rule.classification,
                                 password_pk=rule.password_pk)
    if duplicate.exists():
        raise HardwareKeyError('That rule already exists.')
    return rule


def describe_rule(rule) -> str:
    R = _models().HardwareKeyRequirement
    if rule.scope == R.SCOPE_USER:
        return f'User {rule.user.get_username() if rule.user else "(deleted)"}'
    if rule.scope == R.SCOPE_ROLE:
        return f'Role {rule.role_template.name if rule.role_template else "(deleted)"}'
    if rule.scope == R.SCOPE_CUSTOMER:
        return f'Customer {rule.organization.name if rule.organization else "(deleted)"}'
    if rule.scope == R.SCOPE_CLASSIFICATION:
        from vault.classification import LABELS
        return f'{LABELS.get(rule.classification, rule.classification)} credentials'
    from vault.models import Password
    title = Password.objects.filter(pk=rule.password_pk).values_list('title', flat=True).first()
    return f'Credential #{rule.password_pk} {title or "(deleted)"}'


def _candidates():
    return get_user_model().objects.filter(is_active=True).order_by('username')


def _reveal_orgs(rule):
    """Customers whose credentials a customer / classification / credential rule covers."""
    R = _models().HardwareKeyRequirement
    from vault.models import Password
    if rule.scope == R.SCOPE_CUSTOMER:
        return {rule.organization_id} if rule.organization_id else set()
    if rule.scope == R.SCOPE_CLASSIFICATION:
        return set(Password.objects.filter(classification=rule.classification)
                   .exclude(organization_id__isnull=True).values_list('organization_id', flat=True).distinct())
    org = Password.objects.filter(pk=rule.password_pk).values_list('organization_id', flat=True).first()
    return {org} if org else set()


def subject_to(user, rule, *, roles=None) -> bool:
    """Would `rule` apply to `user` for at least one credential they can open?"""
    R = _models().HardwareKeyRequirement
    if rule.scope == R.SCOPE_USER:
        return rule.user_id == user.pk
    if rule.scope == R.SCOPE_ROLE:
        return rule.role_template_id in (roles if roles is not None else user_role_ids(user))
    from accounts.permission_utils import user_has_org_perm
    return any(user_has_org_perm(user, org, 'vault_view_password') for org in _reveal_orgs(rule))


def locked_out(rules, users=None) -> list:
    """Active users the rules would cover who have no approved key and no
    active exemption: they could not see the covered vault secrets."""
    out = []
    rules = list(rules)
    if not rules:
        return out
    for user in (users if users is not None else _candidates()):
        roles = user_role_ids(user)
        if any(subject_to(user, r, roles=roles) for r in rules):
            if not has_approved_key(user) and active_exemption(user) is None:
                out.append(user)
    return out


def administrators() -> list:
    from vault.policy_state import can_admin_vault_security
    return [u for u in _candidates() if can_admin_vault_security(u, None)]


def all_administrators_locked_out(rules) -> bool:
    admins = administrators()
    if not admins:
        return False
    return len(locked_out(rules, admins)) == len(admins)


def add_rule(rule, *, by, request=None):
    """Save a cleaned rule. Refused when it (with the existing rules) would
    lock every administrator out of vault secrets."""
    R = _models().HardwareKeyRequirement
    if all_administrators_locked_out(list(R.objects.all()) + [rule]):
        raise HardwareKeyError('This rule would lock every vault security administrator out of vault secrets: '
                               'at least one of them needs an approved security key first.')
    with transaction.atomic():
        rule.created_by = by
        rule.save()
        _audit(request, by, 'create', f'Hardware key rule added: {describe_rule(rule)}', obj=rule,
               object_type='hardware_key_rule', extra={'scope': rule.scope})
        _bump_policy_generation()
    return rule


def delete_rule(rule, *, by, request=None):
    with transaction.atomic():
        _audit(request, by, 'delete', f'Hardware key rule removed: {describe_rule(rule)}', obj=rule,
               object_type='hardware_key_rule', extra={'scope': rule.scope})
        rule.delete()
        _bump_policy_generation()


# --- revocation and manual approval -------------------------------------------------------

def _notify(user, subject, body):
    if not getattr(user, 'email', ''):
        return
    try:
        from django.core.mail import send_mail
        send_mail(f'[Clientst0r] {subject}', body, None, [user.email], fail_silently=True)
    except Exception:  # noqa: BLE001 - the audit log is the record
        logger.exception('hardware key notification failed')


def revoke(cred, *, by, reason, request=None):
    """Revoke a key (its owner or a vault security administrator). The row is
    kept for the audit trail; the key no longer signs in, confirms or
    satisfies a hardware requirement."""
    reason = ' '.join(str(reason or '').split())[:255]
    if not reason:
        raise HardwareKeyError('Give a reason for the revocation.')
    if cred.revoked_at is not None:
        raise HardwareKeyError('This key is already revoked.')
    with transaction.atomic():
        cred.revoked_at = timezone.now()
        cred.revoked_by = by
        cred.revocation_reason = reason
        cred.confirmed = False
        cred.save(update_fields=['revoked_at', 'revoked_by', 'revocation_reason', 'confirmed'])
        _audit(request, by, 'delete', f'Security key "{cred.name}" of {cred.user.get_username()} revoked',
               obj=cred, object_type='passkey', extra={'owner': cred.user_id, 'reason': reason,
                                                       'by_owner': by.pk == cred.user_id})
    if by.pk != cred.user_id:
        _notify(cred.user, 'Security key revoked',
                f'Your security key "{cred.name}" was revoked by {by.get_username()}.\n\nReason: {reason}\n\n'
                'If you did not expect this, contact your administrator.')
    return cred


def manual_approve(cred, *, by, request=None):
    """Approve one credential of a model whose entry does not require
    attestation, after checking the key in person. Never one's own key."""
    m = _models().PasskeyCredential
    if cred.user_id == by.pk:
        raise HardwareKeyError('Another administrator must approve your own key.')
    if cred.revoked_at is not None or not cred.confirmed or cred.clone_warning:
        raise HardwareKeyError('This key is revoked or blocked.')
    if cred.backup_eligible or cred.backup_state:
        raise HardwareKeyError('This is a synchronised passkey, not a hardware key.')
    entry = entry_for(cred.aaguid)
    if entry is None:
        raise HardwareKeyError('No enabled approved authenticator matches this key\'s model (AAGUID).')
    if entry.attestation_required:
        raise HardwareKeyError(f'"{entry.name}" requires verified attestation; keys of it cannot be approved by hand.')
    with transaction.atomic():
        cred.hardware_class = m.HARDWARE_MANUAL
        cred.approved_by = by
        cred.approved_at = timezone.now()
        cred.save(update_fields=['hardware_class', 'approved_by', 'approved_at'])
        _audit(request, by, 'update', f'Security key "{cred.name}" of {cred.user.get_username()} approved by hand',
               obj=cred, object_type='passkey', extra={'owner': cred.user_id, 'aaguid': cred.aaguid})
    return cred


# --- exemptions ----------------------------------------------------------------------------

def active_exemption(user):
    if user is None or not getattr(user, 'pk', None):
        return None
    return (_models().HardwareKeyExemption.objects
            .filter(user_id=user.pk, approved_at__isnull=False, ended_at__isnull=True, until__gt=timezone.now())
            .first())


def exempt(user) -> bool:
    return active_exemption(user) is not None


def _single_admin_mode() -> bool:
    try:
        from vault.models_security import VaultSecuritySettings
        return bool(VaultSecuritySettings.get_solo().single_admin_mode)
    except Exception:  # noqa: BLE001 - unknown: two administrators required
        return False


def request_exemption(user, *, by, reason, hours, request=None):
    reason = ' '.join(str(reason or '').split())[:500]
    if len(reason) < REASON_MIN_LENGTH:
        raise HardwareKeyError(f'Give a reason of at least {REASON_MIN_LENGTH} characters.')
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        raise HardwareKeyError('Choose a duration.')
    if not 1 <= hours <= EXEMPTION_MAX_HOURS:
        raise HardwareKeyError(f'An exemption lasts 1 to {EXEMPTION_MAX_HOURS} hours.')
    m = _models()
    with transaction.atomic():
        ex = m.HardwareKeyExemption.objects.create(user=user, reason=reason, hours=hours, requested_by=by)
        _audit(request, by, 'create', f'Hardware key exemption requested for {user.get_username()} ({hours} h)',
               obj=ex, object_type='hardware_key_exemption', extra={'user': user.pk, 'hours': hours,
                                                                    'reason': reason})
    return ex


def approval_refusal(ex, approver) -> str:
    """'' when `approver` may activate `ex` now, else why not."""
    if ex.approved_at is not None or ex.ended_at is not None:
        return 'This exemption was already decided.'
    if approver.pk in (ex.user_id, ex.requested_by_id):
        if approver.pk == ex.user_id and approver.pk != ex.requested_by_id:
            return 'You cannot approve an exemption for yourself.'
        if not _single_admin_mode():
            return 'A different administrator must approve this exemption.'
        ready = ex.requested_at + SINGLE_ADMIN_EXEMPTION_DELAY
        if timezone.now() < ready:
            return ('Single-administrator mode: you can activate your own request after '
                    f'{timezone.localtime(ready):%Y-%m-%d %H:%M}.')
    return ''


def approve_exemption(ex, *, by, request=None):
    why = approval_refusal(ex, by)
    if why:
        raise HardwareKeyError(why)
    now = timezone.now()
    with transaction.atomic():
        ex.approved_by = by
        ex.approved_at = now
        ex.until = now + timedelta(hours=min(ex.hours, EXEMPTION_MAX_HOURS))
        ex.save(update_fields=['approved_by', 'approved_at', 'until'])
        _audit(request, by, 'update', f'Hardware key exemption for {ex.user.get_username()} approved until '
                                      f'{ex.until:%Y-%m-%d %H:%M} UTC',
               obj=ex, object_type='hardware_key_exemption', extra={'user': ex.user_id})
        _bump_policy_generation()
    _notify(ex.user, 'Security key exemption active',
            f'For {ex.hours} hour(s) your password and second factor confirm vault access where a security key '
            'is required. Register a replacement key before it ends.')
    return ex


def end_exemption(ex, *, by, request=None):
    if ex.ended_at is not None:
        raise HardwareKeyError('This exemption has already ended.')
    with transaction.atomic():
        ex.ended_at = timezone.now()
        ex.ended_by = by
        ex.save(update_fields=['ended_at', 'ended_by'])
        _audit(request, by, 'update', f'Hardware key exemption for {ex.user.get_username()} ended',
               obj=ex, object_type='hardware_key_exemption', extra={'user': ex.user_id})
        _bump_policy_generation()
    return ex
