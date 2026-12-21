"""116.29 change history, soft delete and change rules; 116.28 webhook events.

Model signals on every Customer 360 record (``tracked_models``) so every path
that changes one — web pages, REST API, import, bulk edit, portal, approved
changes, restores — is handled the same way:

* history: a RecordChange row with the before and after value of every changed
  field (many-to-many links included), the person and the source;
* soft delete: before a record is deleted its snapshot is kept as a
  DeletedRecord, which an authorized user can restore (``restore``);
* webhooks: ``customer360.record.created`` / ``.updated`` / ``.deleted`` /
  ``.restored`` through the existing webhook framework (core.webhook_events),
  identifiers and changed field names only, never values;
* change rules (CustomerGovernance, all off by default): field protection for
  the financial and security sections, and approval for changes to verified
  critical records. They apply to changes made by a person (the actor below);
  scheduled jobs and integrations are not people and are not blocked.

The actor is the person behind the current request. customer360.access sets it
whenever a Customer 360 permission is checked (every Customer 360 view and API
endpoint does that), import and bulk edit set it explicitly with ``acting``,
and it is cleared when a request starts and ends.
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime
import decimal
import logging
import uuid

from django.core.exceptions import PermissionDenied

logger = logging.getLogger(__name__)

_actor = contextvars.ContextVar('c360_actor', default=None)
_bypass = contextvars.ContextVar('c360_rules_bypass', default=False)
# True between request_started and request_finished: a request's person is
# only the actor while that request is being served.
_in_request = contextvars.ContextVar('c360_in_request', default=False)

# Machine-generated or bookkeeping rows: no history, snapshots or webhooks.
EXCLUDED = {
    'recordverification', 'domainobservation', 'domainfinding', 'hostnameobservation', 'policyinstructionack',
    'restoretestdetail', 'technologycategory', 'recordchange', 'deletedrecord', 'pendingchange', 'importbatch',
    'customergovernance', 'portalsubmission', 'customsection', 'profiletemplate',
    'securitybaselinesuggestion',  # install-wide (116.42), audited in AuditLog
}
# Fields whose changes alone are bookkeeping, not documentation.
IGNORED_FIELDS = {'created_at', 'updated_at', 'created_by', 'updated_by'}
IGNORED_PREFIXES = ('last_',)
IGNORED_SUFFIXES = ('_notified_key', '_notified_at')

# 116.29 field protection: {model key: fields or '__all__'}.
FINANCIAL_FIELDS = {
    'customer360.technologybudgetline': '__all__',
    'customer360.technologyroadmapitem': ('estimated_cost', 'currency', 'recurring_cost', 'recurring_period'),
    'customer360.customervendoraccount': ('billing_responsibility', 'billing_party', 'renewal_terms'),
    'customer360.cloudservice': ('billing_cycle',),
}
SECURITY_FIELDS = {
    'customer360.securitycontrol': '__all__',
    'customer360.securityexception': '__all__',
    'customer360.securityassessment': '__all__',
}
# Records whose verified state makes a change need approval when the customer asks for it.
CRITICAL = {
    'customer360.customerprofile', 'customer360.customerdomain', 'customer360.customervendoraccount',
    'customer360.cloudservice', 'customer360.phonesystem', 'customer360.backupplan',
    'customer360.disasterrecoveryplan', 'customer360.securitycontrol', 'customer360.supportpolicy',
    'customer360.hostingservice', 'customer360.accesscontrolsystem', 'customer360.intrusionalarmsystem',
}

EVENTS = ('customer360.record.created', 'customer360.record.updated', 'customer360.record.deleted',
          'customer360.record.restored')


# -- actor -------------------------------------------------------------------------

class Actor:
    __slots__ = ('user', 'source', 'request')

    def __init__(self, user, source, request=None):
        self.user, self.source, self.request = user, source, request


def set_actor_from_request(request, source=None):
    """Called by customer360.access: the signed-in person is the actor of
    changes made while serving this request."""
    if not _in_request.get():
        return
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return
    current = _actor.get()
    if current is not None and current.request is request and source is None:
        return
    if source is None:
        source = 'api' if getattr(request, 'path', '').startswith('/api/') else 'web'
        if current is not None and current.request is request:
            source = current.source
    _actor.set(Actor(user, source, request))


def current_actor():
    return _actor.get()


@contextlib.contextmanager
def acting(user, source, request=None):
    token = _actor.set(Actor(user, source, request))
    try:
        yield
    finally:
        _actor.reset(token)


@contextlib.contextmanager
def rules_bypassed():
    """Applying an approved change: the approval was the check."""
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


def request_started(**_kwargs):
    _actor.set(None)
    _in_request.set(True)


def clear_actor(**_kwargs):
    _actor.set(None)
    _in_request.set(False)


# -- model registry -----------------------------------------------------------------

def model_key(model_or_obj):
    meta = model_or_obj._meta
    return f'{meta.app_label}.{meta.model_name}'


_TRACKED = None


def tracked_models():
    global _TRACKED
    if _TRACKED is None:
        from django.apps import apps
        _TRACKED = [m for m in apps.get_app_config('customer360').get_models()
                    if m._meta.model_name not in EXCLUDED and not m._meta.abstract]
    return _TRACKED


def is_tracked(model):
    return model in tracked_models()


def organization_id_of(obj):
    name = obj._meta.model_name
    try:
        if name == 'businessapplication':
            return obj.service.organization_id if obj.service_id else None
        if name == 'recoveryobjective':
            return obj.plan.organization_id if obj.plan_id else None
        if name == 'standardentry':
            return obj.standard.organization_id if obj.standard_id else None
    except Exception:  # noqa: BLE001 — a dangling parent while deleting
        return None
    return getattr(obj, 'organization_id', None)


def label_of(model_or_obj):
    from .verification import registration_for
    reg = registration_for(model_or_obj)
    if reg is not None:
        return reg.label
    return str(model_or_obj._meta.verbose_name).capitalize()


def record_label(obj):
    try:
        return f'{label_of(obj)}: {obj}'[:255]
    except Exception:  # noqa: BLE001
        return f'{label_of(obj)} #{obj.pk}'[:255]


# -- values ------------------------------------------------------------------------

MAX_TEXT = 2000


def _json_value(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    text = str(value)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + '…'


def _ignored(name):
    return (name in IGNORED_FIELDS or name.startswith(IGNORED_PREFIXES) or name.endswith(IGNORED_SUFFIXES))


def concrete_values(obj):
    """{field name: JSON-safe value} of the concrete fields (foreign keys as ids)."""
    out = {}
    for f in obj._meta.concrete_fields:
        if f.primary_key:
            continue
        out[f.name] = _json_value(getattr(obj, f.attname))
    return out


def diff(before, after):
    return {k: [before.get(k), v] for k, v in after.items()
            if not _ignored(k) and before.get(k) != v}


# -- change rules ---------------------------------------------------------------------

def governance_for(org_id):
    from .models import CustomerGovernance
    if not org_id:
        return None
    return CustomerGovernance.objects.filter(organization_id=org_id).first()


def _has_perm(user, org_id, perm):
    if user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org
    from core.models import Organization
    org = Organization.objects.filter(pk=org_id).first()
    return bool(org and has_perm_for_org(user, org, perm))


def _protected_fields(key, gov):
    out = []
    if gov.protect_financial and key in FINANCIAL_FIELDS:
        out.append((FINANCIAL_FIELDS[key], gov.financial_perm, 'financial'))
    if gov.protect_security and key in SECURITY_FIELDS:
        out.append((SECURITY_FIELDS[key], gov.security_perm, 'security'))
    return out


def is_verified(obj):
    from .verification import registration_for, verification_for
    if obj.pk is None or registration_for(obj) is None:
        return False
    try:
        return verification_for(obj).status == 'verified'
    except Exception:  # noqa: BLE001
        return False


class ChangeNeedsApproval(PermissionDenied):
    """The record is verified and critical; the change must be requested."""


def check_rules(obj, changed_fields, *, creating=False, deleting=False):
    """Raise PermissionDenied when the actor may not make this change under
    the customer's change rules. No actor (jobs, integrations) or an applied
    approval: nothing to check."""
    actor = _actor.get()
    if actor is None or _bypass.get():
        return
    org_id = organization_id_of(obj)
    gov = governance_for(org_id)
    if gov is None:
        return
    key = model_key(obj)
    for fields, perm, area in _protected_fields(key, gov):
        if fields == '__all__':
            touched = True
        elif deleting:
            touched = any(getattr(obj, f, None) not in (None, '') for f in fields)
        else:
            touched = bool(set(fields) & set(changed_fields))
        if touched and not _has_perm(actor.user, org_id, perm):
            raise PermissionDenied(f'The {area} fields of this customer are protected: your role may not '
                                   f'change them.')
    if (gov.require_change_approval and key in CRITICAL and not creating and is_verified(obj)
            and not _has_perm(actor.user, org_id, gov.approver_perm)):
        raise ChangeNeedsApproval(
            'This record is verified and critical, so changes to it need approval. Use "Request a change" '
            'on its history page.')


# -- signal handlers -------------------------------------------------------------------

def _source():
    actor = _actor.get()
    return actor.source if actor else 'system'


def _user():
    actor = _actor.get()
    user = actor.user if actor else None
    return user if user is not None and getattr(user, 'pk', None) else None


def write_change(obj, action, changes, org_id=None):
    from .models import RecordChange
    org_id = org_id or organization_id_of(obj)
    if not org_id:
        return None
    return RecordChange.objects.create(
        organization_id=org_id, record_key=model_key(obj), record_id=obj.pk, record_label=record_label(obj),
        action=action, changes=changes, user=_user(), source=_source())


def fire_event(obj, action, fields=(), org_id=None):
    from core import webhook_events
    org_id = org_id or organization_id_of(obj)
    if not org_id:
        return
    webhook_events.fire(f'customer360.record.{action}', org_id, {
        'record_type': model_key(obj),
        'record_id': obj.pk,
        'record_label': record_label(obj),
        'organization_id': org_id,
        'fields': sorted(fields),
        'source': _source(),
    })


def on_pre_save(sender, instance, raw=False, **kwargs):
    if raw or not is_tracked(sender):
        return
    before = None
    if instance.pk is not None:
        old = sender._default_manager.filter(pk=instance.pk).first()
        if old is not None:
            before = concrete_values(old)
    instance._c360_before = before
    after = concrete_values(instance)
    changes = diff(before or {}, after) if before is not None else {
        k: [None, v] for k, v in after.items() if not _ignored(k) and v not in (None, '', [], {})}
    instance._c360_changes = changes
    if before is not None and not changes:
        return
    check_rules(instance, set(changes), creating=before is None)


def on_post_save(sender, instance, created, raw=False, **kwargs):
    if raw or not is_tracked(sender):
        return
    changes = getattr(instance, '_c360_changes', None) or {}
    before = getattr(instance, '_c360_before', None)
    is_create = created or before is None
    if not is_create and not changes:
        return
    try:
        restoring = getattr(instance, '_c360_restoring', False)
        action = 'restore' if restoring else ('create' if is_create else 'update')
        write_change(instance, action, changes)
        fire_event(instance, {'create': 'created', 'update': 'updated', 'restore': 'restored'}[action], changes)
    finally:
        instance._c360_changes = None


def on_pre_delete(sender, instance, **kwargs):
    if not is_tracked(sender):
        return
    check_rules(instance, set(), deleting=True)
    org_id = organization_id_of(instance)
    if not org_id:
        return
    from django.core import serializers
    from .models import DeletedRecord
    try:
        snapshot = serializers.serialize('python', [instance])
        snapshot = _json_value(snapshot)
    except Exception:  # noqa: BLE001 — never block a delete on the snapshot
        logger.exception('Customer 360 snapshot of %s #%s failed', model_key(instance), instance.pk)
        snapshot = []
    instance._c360_org_id = org_id
    DeletedRecord.objects.create(
        organization_id=org_id, record_key=model_key(instance), record_id=instance.pk,
        record_label=record_label(instance), snapshot=snapshot, deleted_by=_user(), source=_source())


def on_post_delete(sender, instance, **kwargs):
    if not is_tracked(sender):
        return
    org_id = getattr(instance, '_c360_org_id', None)
    if not org_id:
        return
    write_change(instance, 'delete', {}, org_id=org_id)
    fire_event(instance, 'deleted', org_id=org_id)


def on_m2m_changed(sender, instance, action, reverse, model, pk_set, **kwargs):
    if reverse or not is_tracked(type(instance)):
        return
    field = next((f for f in type(instance)._meta.many_to_many if f.remote_field.through is sender), None)
    if field is None:
        return
    if action in ('pre_add', 'pre_remove', 'pre_clear'):
        current = sorted(getattr(instance, field.name).values_list('pk', flat=True))
        cache = getattr(instance, '_c360_m2m_before', None) or {}
        cache[field.name] = current
        instance._c360_m2m_before = cache
        if action != 'pre_clear' or current:
            check_rules(instance, {field.name})
        return
    if action not in ('post_add', 'post_remove', 'post_clear'):
        return
    before = (getattr(instance, '_c360_m2m_before', None) or {}).pop(field.name, None)
    after = sorted(getattr(instance, field.name).values_list('pk', flat=True))
    if before is None or before == after:
        return
    write_change(instance, 'update', {field.name: [before, after]})
    fire_event(instance, 'updated', [field.name])


def connect():
    from django.core.signals import request_finished, request_started as started_signal
    from django.db.models import signals
    signals.pre_save.connect(on_pre_save, dispatch_uid='c360_history_pre_save')
    signals.post_save.connect(on_post_save, dispatch_uid='c360_history_post_save')
    signals.pre_delete.connect(on_pre_delete, dispatch_uid='c360_history_pre_delete')
    signals.post_delete.connect(on_post_delete, dispatch_uid='c360_history_post_delete')
    signals.m2m_changed.connect(on_m2m_changed, dispatch_uid='c360_history_m2m')
    started_signal.connect(request_started, dispatch_uid='c360_actor_start')
    request_finished.connect(clear_actor, dispatch_uid='c360_actor_end')


# -- restore -------------------------------------------------------------------------

def restore(deleted, user, request=None):
    """Recreate a deleted record from its snapshot (same id when free).
    ValueError when it cannot be restored (already restored, its customer or
    a record it depends on is gone)."""
    from django.core import serializers
    from django.db import IntegrityError, transaction
    from django.utils import timezone
    from .models import DeletedRecord
    if deleted.is_restored:
        raise ValueError('This record has already been restored.')
    if not deleted.snapshot:
        raise ValueError('No snapshot was kept for this record.')
    with acting(user, 'restore', request), transaction.atomic():
        locked = DeletedRecord.objects.select_for_update().get(pk=deleted.pk)
        if locked.is_restored:
            raise ValueError('This record has already been restored.')
        try:
            objs = list(serializers.deserialize('python', deleted.snapshot, ignorenonexistent=True))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f'The snapshot could not be read: {exc}')
        restored = None
        for wrapped in objs:
            model = type(wrapped.object)
            if model._default_manager.filter(pk=wrapped.object.pk).exists():
                raise ValueError('A record with the same id exists again; nothing was restored.')
            wrapped.object._c360_restoring = True
            try:
                with transaction.atomic():
                    # Saved through Model.save (not raw) so history, change rules
                    # and webhooks see the restore like any other change.
                    wrapped.object.save(force_insert=True)
                    for name, ids in (wrapped.m2m_data or {}).items():
                        field = model._meta.get_field(name)
                        target = field.remote_field.model
                        existing = list(target._default_manager.filter(pk__in=ids).values_list('pk', flat=True))
                        getattr(wrapped.object, name).set(existing)
            except IntegrityError:
                raise ValueError('A record it depends on no longer exists; restore that first.')
            restored = wrapped.object
        locked.restored_at = timezone.now()
        locked.restored_by = user
        locked.save(update_fields=['restored_at', 'restored_by'])
    deleted.restored_at, deleted.restored_by = locked.restored_at, user
    return restored
