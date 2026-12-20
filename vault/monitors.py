"""
Change monitors for suspicious-access detection (roadmap 151.13,
ARCHITECTURE.md section 6.1 "also monitored").

Three event rules of vault.detection, each one incident and one notification
per change (deduplicated by a reference), recorded only after the change
commits (transaction.on_commit), so a change that rolls back reports nothing
and the change's own request pays nothing but a list append:

  privilege_change  a role, membership, additional role, global role or
                    account change that leaves someone holding a vault
                    permission that reveals or administers secrets.
                    Fed by accounts.role_audit.record (every path: views, API,
                    LDAP / Azure sign-in, imports, admin, shell).
  policy_change     a saved or deleted classification policy, access rule,
                    detection rule, detection or vault security setting,
                    hardware-key setting, requirement or approved
                    authenticator (model signals; only rows whose monitored
                    fields actually changed). Switching the policy_change rule
                    off is itself reported.
  key_change        a root key reference added or its status changed, a key
                    rotation / migration job started (not dry runs), envelope
                    or integration-secret writes or legacy reads switched, the
                    lockdown recovery code replaced.

Incidents carry names, ids and field names only: never a value, a key, a
fingerprint or a hash. Audit rows are written by the code that makes each
change, as before; these monitors only notify.
"""
from __future__ import annotations

import logging
import threading

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save

logger = logging.getLogger('vault')

# Vault permissions that reveal secrets or administer vault security.
VAULT_PRIVILEGE_PERMS = (
    'vault_view_password', 'vault_approve_reveal', 'vault_manage_access_rules', 'vault_extension_use',
    'vault_extension_offline_cache', 'vault_export', 'vault_security_view', 'vault_security_admin',
)
MEMBERSHIP_REACH_FIELDS = ('role', 'role_template_id', 'is_active', 'organization_id', 'user_id')

_pending = threading.local()


def _queue(fn):
    """Run `fn` once the current transaction commits (at once outside one).
    Never raises into the change."""
    def run():
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - a monitor never breaks the change
            logger.error('Vault change monitor failed (%s)', type(exc).__name__)
    try:
        transaction.on_commit(run, robust=True)
    except Exception:  # noqa: BLE001
        run()


def _actor():
    try:
        from accounts.authz_cache import current_request
        request = current_request()
        user = getattr(request, 'user', None) if request is not None else None
        if user is not None and getattr(user, 'is_authenticated', False):
            return user.pk, user.username
    except Exception:  # noqa: BLE001
        pass
    return None, ''


def _by(actor_name):
    return f' by {actor_name}' if actor_name else ' (no signed-in user: console, sign-in sync or a job)'


# --- privilege changes ---------------------------------------------------------------

def _user_vault_perms(user_id, organization_id):
    from django.contrib.auth import get_user_model

    from accounts.permission_utils import user_has_org_perm
    user = get_user_model().objects.filter(pk=user_id).first()
    if user is None or not user.is_active:
        return user, []
    return user, [p for p in VAULT_PRIVILEGE_PERMS if user_has_org_perm(user, organization_id, p)]


def on_role_audit(event, *, target_type='', target_id=None, target_repr='', organization=None, before=None,
                  after=None, extra=None):
    """Called by accounts.role_audit.record for every role / access event."""
    before, after, extra = before or {}, after or {}, extra or {}
    actor_id, actor_name = _actor()
    org_id = getattr(organization, 'pk', organization)
    if event == 'role.updated':
        _on_role_updated(before, after, extra, actor_id, actor_name, org_id, target_id, target_repr)
    elif event in ('membership.created', 'membership.updated', 'membership.roles_changed'):
        _on_membership_event(event, after, extra, actor_id, actor_name, target_id)
    elif event == 'account.status_changed' and after.get('is_superuser') is True:
        _on_superuser(actor_id, actor_name, target_id, target_repr)
    elif event == 'profile.access_changed' and after.get('global_role_template_id'):
        _on_global_role(after, actor_id, actor_name, target_id, target_repr)


def _on_role_updated(before, after, extra, actor_id, actor_name, org_id, target_id, target_repr):
    granted = [p for p in VAULT_PRIVILEGE_PERMS if after.get(p) is True and before.get(p) is not True]
    if not granted:
        return
    members = extra.get('affected_memberships')

    def report_role():
        from . import detection
        detection.change_event(
            'privilege_change', actor_id=actor_id, organization_id=org_id,
            reference=f'role:{target_id}:{",".join(granted)}:{_minute()}',
            summary=f'Role "{target_repr}" now grants {", ".join(granted)}'
                    f'{f" ({members} membership(s))" if members is not None else ""}{_by(actor_name)}.')
    _queue(report_role)


def _on_membership_event(event, after, extra, actor_id, actor_name, target_id):
    if event == 'membership.updated' and not any(k in after for k in MEMBERSHIP_REACH_FIELDS):
        return
    if event == 'membership.updated' and after.get('is_active') is False:
        return
    if event == 'membership.roles_changed' and extra.get('change') != 'add':
        return

    def report_membership():
        from accounts.models import Membership

        from . import detection
        m = Membership.objects.filter(pk=target_id, is_active=True).first()
        if m is None:
            return
        user, perms = _user_vault_perms(m.user_id, m.organization_id)
        if not perms:
            return
        detection.change_event(
            'privilege_change', actor_id=actor_id, organization_id=m.organization_id,
            reference=f'membership:{m.pk}:{event}:{_minute()}',
            summary=f'{user.username} holds {", ".join(perms)} at customer #{m.organization_id} after '
                    f'{event.replace(".", " ").replace("_", " ")}{_by(actor_name)}.')
    _queue(report_membership)


def _on_superuser(actor_id, actor_name, target_id, target_repr):
    def report_superuser():
        from . import detection
        detection.change_event(
            'privilege_change', actor_id=actor_id, reference=f'superuser:{target_id}:{_minute()}',
            summary=f'{target_repr} became a superuser (every vault permission){_by(actor_name)}.')
    _queue(report_superuser)


def _on_global_role(after, actor_id, actor_name, target_id, target_repr):
    role_id = after.get('global_role_template_id')

    def report_global():
        from accounts.models import RoleTemplate

        from . import detection
        rt = RoleTemplate.objects.filter(pk=role_id).first()
        if rt is None:
            return
        values = rt.permission_values()
        perms = [p for p in VAULT_PRIVILEGE_PERMS if values.get(p)]
        if not perms:
            return
        detection.change_event(
            'privilege_change', actor_id=actor_id, reference=f'global_role:{target_id}:{role_id}:{_minute()}',
            summary=f'{target_repr} was given the global role "{rt.name}" ({", ".join(perms)})'
                    f'{_by(actor_name)}.')
    _queue(report_global)


def _minute():
    from django.utils import timezone
    return int(timezone.now().timestamp()) // 60


# --- policy and key changes (model signals) -----------------------------------------------

def _policy_models():
    from accounts.models import ApprovedAuthenticator, HardwareKeyRequirement, HardwareKeySettings

    from .models import VaultAccessRule
    from .models_classification import VaultClassificationPolicy
    from .models_detection import VaultDetectionRule, VaultDetectionSettings
    from .models_security import VaultSecuritySettings
    return {
        VaultClassificationPolicy: 'classification policy',
        VaultAccessRule: 'access rule',
        VaultDetectionRule: 'detection rule',
        VaultDetectionSettings: 'detection settings',
        VaultSecuritySettings: 'vault security settings',
        HardwareKeySettings: 'hardware-key settings',
        HardwareKeyRequirement: 'hardware-key requirement',
        ApprovedAuthenticator: 'approved authenticator',
    }


def _key_models():
    from .models_keystore import VaultCryptoState, VaultRootKeyRef
    from .models_lockdown import VaultLockdownRecoveryCode
    from .models_rotation import VaultKeyRotationJob
    return {
        VaultRootKeyRef: ('root key', ('status',)),
        VaultCryptoState: ('vault crypto state', ('envelope_writes', 'field_writes', 'legacy_reads_off')),
        VaultLockdownRecoveryCode: ('lockdown recovery code', ('code_hash',)),
        VaultKeyRotationJob: ('key rotation job', None),  # creation only
    }


IGNORED_FIELDS = frozenset({'id', 'updated_at', 'updated_by', 'created_at', 'last_digest_at', 'last_used_at',
                            'last_seen', 'hits'})


SINGLETON_SETTINGS = frozenset({'VaultDetectionSettings', 'VaultSecuritySettings', 'HardwareKeySettings'})


def _defaults(model):
    from django.db.models import NOT_PROVIDED
    out = {}
    for f in model._meta.concrete_fields:
        if f.attname in IGNORED_FIELDS or f.name in IGNORED_FIELDS:
            continue
        if f.default is not NOT_PROVIDED:
            out[f.attname] = f.get_default()
        elif f.null:
            out[f.attname] = None
    return out


def _field_values(instance, fields=None):
    names = fields or [f.attname for f in instance._meta.concrete_fields if f.attname not in IGNORED_FIELDS
                       and f.name not in IGNORED_FIELDS]
    return {name: getattr(instance, name, None) for name in names}


def _pre_save(sender, instance, raw=False, **kw):
    if raw:
        return
    fields = _MONITORED.get(sender)
    if fields is None:
        return
    old = sender._default_manager.filter(pk=instance.pk).first() if instance.pk else None
    instance._vault_monitor_before = _field_values(old, fields or None) if old is not None else None


def _organization_id(instance):
    for attr in ('organization_id',):
        value = getattr(instance, attr, None)
        if value:
            return value
    return None


def _policy_saved(sender, instance, created, raw=False, **kw):
    if raw:
        return
    label = _POLICY.get(sender)
    before = getattr(instance, '_vault_monitor_before', None)
    after = _field_values(instance)
    changed, what = _policy_changes(sender, created, before, after)
    if not changed:
        return
    force = False
    if _monitor_switched_off(sender, instance, before):
        force = True  # switching the monitor off is reported even though it is now off
    _report_policy(label, instance, what, changed, force)


def _policy_changes(sender, created, before, after):
    """(sorted changed field names, 'created' | 'changed') of one policy row save."""
    if created or before is None:
        if sender.__name__ in SINGLETON_SETTINGS:
            # get_solo() creates the row on first read: only values that differ
            # from the defaults are a change.
            defaults = _defaults(sender)
            changed = sorted(k for k in after if k in defaults and defaults[k] != after[k])
        else:
            changed = sorted(after)
        return changed, 'created'
    return sorted(k for k in after if before.get(k) != after.get(k)), 'changed'


def _monitor_switched_off(sender, instance, before):
    """The policy-change detection rule itself was just switched off."""
    return (sender.__name__ == 'VaultDetectionRule' and getattr(instance, 'key', '') == 'policy_change'
            and before is not None and before.get('enabled') and not instance.enabled)


def _policy_deleted(sender, instance, **kw):
    _report_policy(_POLICY.get(sender), instance, 'deleted', [], False)


def _report_policy(label, instance, what, changed, force):
    actor_id, actor_name = _actor()
    name = getattr(instance, 'key', '') or getattr(instance, 'name', '') or f'#{instance.pk}'
    fields = [c.replace('_id', '') for c in changed if c not in ('organization_id',)][:12]
    org_id = _organization_id(instance)
    pk = instance.pk
    field_text = ' (' + ', '.join(fields) + ')' if fields and what == 'changed' else ''

    def report():
        from . import detection
        detection.change_event(
            'policy_change', actor_id=actor_id, organization_id=org_id, force=force,
            reference=f'{label}:{pk}:{what}:{_minute()}',
            summary=f'Vault {label} {name} {what}{field_text}{_by(actor_name)}.')
    _queue(report)


def _rotation_job_detail(instance, created):
    """Report text for a rotation job save, or None when it is no reportable change."""
    if not created or getattr(instance, 'dry_run', False):
        return None
    return f'{instance.kind} job #{instance.pk} started'


def _key_fields_detail(sender, instance, created, label, fields):
    """Report text for a key-state row save, or None when it is no reportable change."""
    before = getattr(instance, '_vault_monitor_before', None)
    after = _field_values(instance, fields)
    if created or before is None:
        if sender.__name__ == 'VaultCryptoState' and not any(after.values()):
            return None  # the row being created with everything off is no change
        return f'{label} {getattr(instance, "kid", "")} added'.replace('  ', ' ')
    return _key_change_detail(sender, instance, label, fields, before, after)


def _key_change_detail(sender, instance, label, fields, before, after):
    changed = [k for k in fields if before.get(k) != after.get(k)]
    if not changed:
        return None
    if sender.__name__ == 'VaultLockdownRecoveryCode':
        return 'lockdown recovery code replaced'
    return (f'{label} {getattr(instance, "kid", "")}: '.replace('  ', ' ')
            + ', '.join(f'{k} {"on" if after[k] is True else "off" if after[k] is False else after[k]}'
                        for k in changed))


def _key_saved(sender, instance, created, raw=False, **kw):
    if raw:
        return
    label, fields = _KEYS[sender]
    actor_id, actor_name = _actor()
    if fields is None:  # rotation jobs: creation of a real (not dry-run) job
        detail = _rotation_job_detail(instance, created)
    else:
        detail = _key_fields_detail(sender, instance, created, label, fields)
    if detail is None:
        return
    pk = instance.pk

    def report():
        from . import detection
        detection.change_event('key_change', actor_id=actor_id, reference=f'{label}:{pk}:{detail}:{_minute()}',
                               summary=f'{detail[:300]}{_by(actor_name)}.')
    _queue(report)


_POLICY = {}
_KEYS = {}
_MONITORED = {}


def connect():
    """Hook the policy and key monitors (vault.apps.ready)."""
    for model, label in _policy_models().items():
        _POLICY[model] = label
        _MONITORED[model] = []  # every concrete field except bookkeeping
        uid = f'vault_monitor_{model._meta.label_lower}'
        pre_save.connect(_pre_save, sender=model, dispatch_uid=f'{uid}_pre')
        post_save.connect(_policy_saved, sender=model, dispatch_uid=f'{uid}_post')
        post_delete.connect(_policy_deleted, sender=model, dispatch_uid=f'{uid}_del')
    for model, (label, fields) in _key_models().items():
        _KEYS[model] = (label, fields)
        uid = f'vault_monitor_{model._meta.label_lower}'
        if fields is not None:
            _MONITORED[model] = list(fields)
            pre_save.connect(_pre_save, sender=model, dispatch_uid=f'{uid}_pre')
        post_save.connect(_key_saved, sender=model, dispatch_uid=f'{uid}_post')
