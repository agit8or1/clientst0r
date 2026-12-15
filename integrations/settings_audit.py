"""Audit-first integration settings (roadmap 117.50).

Creating, changing or deleting an integration connection (PSA, RMM, network
controllers, Microsoft 365, distributors, accounting, payments, warranty,
tax, security vendors, MDM, backup monitoring, Google Workspace) is a
sensitive change: the connection holds credentials and decides what data
flows in and out.

The connection pages run their changing requests as an audited change
(`audit.guard.audited_change`, applied with `audited_settings_view`). Inside
one, the model hooks below write the audit entry through the shared guard
(audit.guard.require_audit):

* a change or a delete: in pre_save / pre_delete, before the UPDATE or
  DELETE statement;
* a new connection: in post_save, in the same transaction, as soon as it has
  an id.

When the entry cannot be written AuditUnavailable is raised, the
transaction is rolled back and the page answers 503: nothing is created,
changed or deleted. Only the NAMES of changed fields are recorded, never
their values (credentials stay out of the audit log). Saves outside an
audited change (a sync writing its status) are not recorded here.
"""
from __future__ import annotations

from django.db.models.signals import post_save, pre_delete, pre_save

from audit.guard import audited_change, current_scope, require_audit

OPERATION = 'integration_settings_change'

CONNECTION_MODELS = (
    ('integrations', 'PSAConnection'), ('integrations', 'RMMConnection'),
    ('integrations', 'UnifiConnection'), ('integrations', 'OmadaConnection'),
    ('integrations', 'GrandstreamConnection'), ('integrations', 'M365Connection'),
    ('integrations', 'DistributorConnection'), ('integrations', 'AccountingConnection'),
    ('integrations', 'PaymentConnection'), ('integrations', 'WarrantyConnection'),
    ('integrations', 'TaxConnection'), ('security_alerts', 'SecurityVendorConnection'),
    ('mdm', 'MdmConnection'), ('backup_monitoring', 'BackupConnection'),
    ('licensing', 'GoogleWorkspaceConnection'),
    # 117.99: e-mail ingestion mailboxes and SIEM webhook endpoints hold
    # credentials / signing secrets and decide what data flows in.
    ('psa', 'EmailIngestionConfig'), ('security_alerts', 'SIEMWebhookEndpoint'),
)

# Bookkeeping a page save may touch that is not a setting.
_IGNORED = {'id', 'created_at', 'updated_at', 'modified_at', 'created_by', 'created_by_id'}
_IGNORED_PREFIXES = ('last_', 'sync_status', 'next_sync')


def audited_settings_view(view_func):
    """Decorator for an integration connection's create / edit / delete page."""
    return audited_change(OPERATION)(view_func)


def _label(instance):
    return f'{instance._meta.app_label}.{instance.__class__.__name__}'


def _repr(instance):
    return str(getattr(instance, 'name', '') or instance)[:255]


def _provider(instance):
    for attr in ('provider_type', 'provider', 'vendor', 'platform'):
        value = getattr(instance, attr, None)
        if isinstance(value, str) and value:
            return value[:60]
    return ''


def _changed_fields(old, new):
    names = []
    for field in new._meta.concrete_fields:
        name = field.attname
        if name in _IGNORED or name.startswith(_IGNORED_PREFIXES):
            continue
        if getattr(old, name, None) != getattr(new, name, None):
            names.append(field.name)
    return names


def _record(instance, event, action, extra=None):
    from accounts.authz_cache import current_request
    request = current_request()
    user = getattr(request, 'user', None) if request is not None else None
    if user is not None and not getattr(user, 'is_authenticated', False):
        user = None
    org = getattr(instance, 'organization', None)
    if org is not None and not hasattr(org, 'pk'):
        org = None
    verb = {'integration.created': 'created', 'integration.updated': 'changed',
            'integration.deleted': 'deleted'}[event]
    data = {'event': event, 'connection_type': _label(instance), 'provider': _provider(instance)}
    data.update(extra or {})
    require_audit(OPERATION, request=request, user=user, action=action, organization=org,
                  object_type=_label(instance), object_id=instance.pk, object_repr=_repr(instance),
                  description=f'Integration connection "{_repr(instance)}" {verb}', extra_data=data)


def _pre_save(sender, instance, raw=False, **kw):
    if raw or current_scope() is None or instance.pk is None or instance._state.adding:
        return
    old = sender._default_manager.filter(pk=instance.pk).first()
    if old is None:
        return
    changed = _changed_fields(old, instance)
    update_fields = kw.get('update_fields')
    if update_fields is not None:
        changed = [f for f in changed if f in set(update_fields)]
    if changed:
        _record(instance, 'integration.updated', 'update', {'changed_fields': changed})


def _post_save(sender, instance, created, raw=False, **kw):
    if raw or not created or current_scope() is None:
        return
    _record(instance, 'integration.created', 'create')


def _pre_delete(sender, instance, **kw):
    if current_scope() is None:
        return
    _record(instance, 'integration.deleted', 'delete')


def connect():
    from django.apps import apps
    for label, name in CONNECTION_MODELS:
        try:
            model = apps.get_model(label, name)
        except LookupError:  # pragma: no cover - app not installed
            continue
        uid = f'integration_settings_audit_{label}_{name}'
        pre_save.connect(_pre_save, sender=model, dispatch_uid=uid + '_pre')
        post_save.connect(_post_save, sender=model, dispatch_uid=uid + '_post')
        pre_delete.connect(_pre_delete, sender=model, dispatch_uid=uid + '_del')
