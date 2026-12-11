"""116.29: requested changes to verified critical records, and who may read
and restore what.

When a customer's change rules ask for approval (CustomerGovernance), a
verified critical record changes only through its approver permission; anyone
else with the record's edit permission requests the change here. The request
is a PendingChange with the exact before / after values and a psa.PSAApproval
(kind ``change``) so it is listed in the existing Approvals queue. A second
person holding the approver permission approves it there or on the customer's
change requests page; approving applies the change (bypassing the rule the
approval just satisfied, and only when the record still has the values the
request was made against).
"""
from __future__ import annotations

from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import access, history
from core.client_ip import get_client_ip

APPROVAL_OBJECT_TYPE = 'customer360.PendingChange'
APPROVAL_KIND = 'change'
SKIP_FIELDS = {'organization', 'created_by', 'updated_by', 'archived_by', 'created_at', 'updated_at'}


# -- permissions per record kind -------------------------------------------------------

def view_perms_for_key(key):
    """The read flags of the section a record belongs to (as on its pages and
    in the API)."""
    if key == 'customer360.technologybudgetline':
        return ('assets_view', 'reports_view_financial')
    from .api import ROUTES
    for _segment, viewset, _basename in ROUTES:
        model = getattr(viewset, 'model', None)
        if model is not None and history.model_key(model) == key:
            return tuple(viewset.view_perms)
    if key in ('customer360.securityexception', 'customer360.securityassessment'):
        return ('assets_view', 'security_alerts_view')
    if key == 'customer360.customsectionrecord':
        return ('assets_view',)
    return ('assets_view',)


def edit_perm_for_key(key):
    from . import record_types
    from .verification import registration_by_key
    for rt in record_types.writable():
        if history.model_key(rt.model) == key:
            return rt.edit_perm
    reg = registration_by_key(key)
    if reg is not None:
        return reg.edit_perm
    return access.DEFAULT_EDIT_PERM


def may_read_key(request, org, key):
    return all(access.can_edit(request, org, p) for p in view_perms_for_key(key))


def readable_keys(request, org, keys):
    return {k for k in keys if may_read_key(request, org, k)}


def model_for_key(key):
    from django.apps import apps
    try:
        app_label, model_name = key.split('.', 1)
        model = apps.get_model(app_label, model_name)
    except (LookupError, ValueError):
        return None
    return model if history.is_tracked(model) else None


def get_record(org, key, pk):
    model = model_for_key(key)
    if model is None:
        return None
    obj = model._default_manager.filter(pk=pk).first()
    if obj is None or history.organization_id_of(obj) != org.pk:
        return None
    return obj


def is_approver(request, org, gov=None):
    gov = gov or history.governance_for(org.pk)
    if request.user.is_superuser:
        return True
    perm = gov.approver_perm if gov else 'org_manage_settings'
    return access.can_edit(request, org, perm)


def may_manage_rules(request, org):
    return request.user.is_superuser or access.can_edit(request, org, 'org_manage_settings')


# -- the request form -----------------------------------------------------------------

def change_form_class(model):
    """A form of the record's own editable values: no customer, authorship,
    many-to-many links or vault references (those change on the record's page)."""
    names = []
    for f in model._meta.concrete_fields:
        if f.primary_key or not f.editable or f.name in SKIP_FIELDS:
            continue
        if f.is_relation and f.related_model._meta.label_lower in ('vault.password', 'core.organization'):
            continue
        names.append(f.name)
    return forms.modelform_factory(model, fields=names)


def scope_form(form, org):
    """Related-record choices limited to this customer."""
    for f in form.fields.values():
        qs = getattr(f, 'queryset', None)
        if qs is None:
            continue
        names = {x.name for x in qs.model._meta.get_fields()}
        if 'organization' in names:
            f.queryset = qs.filter(organization=org)
        elif qs.model._meta.label_lower == 'auth.user':
            from psa.visibility import msp_technicians
            f.queryset = msp_technicians()
    return form


def request_change(request, org, obj, form, reason=''):
    from psa.models import PSAApproval
    from .models import PendingChange
    if not form.has_changed():
        raise ValueError('Nothing was changed.')
    before = history.concrete_values(obj)
    proposed = form.save(commit=False)
    after = history.concrete_values(proposed)
    changes = {k: [before.get(k), v] for k, v in after.items() if k in form.changed_data and before.get(k) != v}
    if not changes:
        raise ValueError('Nothing was changed.')
    label = history.record_label(obj)
    with transaction.atomic():
        pending = PendingChange.objects.create(
            organization=org, record_key=history.model_key(obj), record_id=obj.pk, record_label=label,
            changes=changes, reason=(reason or '').strip()[:4000], requested_by=request.user)
        pending.approval = PSAApproval.objects.create(
            organization=org, kind=APPROVAL_KIND, object_type=APPROVAL_OBJECT_TYPE, object_id=pending.pk,
            object_repr=f'Change request #{pending.pk}: {label}'[:255], requested_by=request.user,
            request_comment=f'Change {", ".join(sorted(changes))} of {label}'[:2000])
        pending.save(update_fields=['approval'])
    _audit(request, 'create', org, pending, f'Change requested for {label} ({", ".join(sorted(changes))}).',
           fields=sorted(changes))
    return pending


def _apply(pending, obj):
    current = history.concrete_values(obj)
    for name, (before, after) in pending.changes.items():
        if current.get(name) != before:
            raise ValueError(f'{name.replace("_", " ").capitalize()} has changed since the request; '
                             f'request the change again.')
    for name, (_before, after) in pending.changes.items():
        f = obj._meta.get_field(name)
        setattr(obj, f.attname, f.to_python(after) if after is not None else None)
    obj.full_clean(exclude=[f.name for f in obj._meta.concrete_fields if f.name not in pending.changes],
                   validate_unique=False)
    obj.save()


def decide(request, pending, approve, note='', *, from_approval=False):
    from .models import PendingChange
    org = pending.organization
    if not pending.is_pending:
        raise ValueError('This change request has already been decided.')
    if not access.can_view(request, org) or not is_approver(request, org):
        raise PermissionDenied('Your role may not approve changes to verified records of this customer.')
    if pending.requested_by_id == request.user.pk and not request.user.is_superuser:
        raise PermissionDenied('You requested this change, so someone else has to approve it.')
    note = (note or '').strip()[:4000]
    error = ''
    with transaction.atomic():
        locked = PendingChange.objects.select_for_update().get(pk=pending.pk)
        if not locked.is_pending:
            raise ValueError('This change request has already been decided.')
        status = PendingChange.STATUS_REJECTED
        if approve:
            obj = get_record(org, pending.record_key, pending.record_id)
            try:
                if obj is None:
                    raise ValueError('The record no longer exists.')
                with history.acting(request.user, 'approval', request), history.rules_bypassed(), \
                        transaction.atomic():
                    _apply(pending, obj)
                status = PendingChange.STATUS_APPLIED
            except (ValueError, Exception) as exc:  # noqa: BLE001 — validation of the stored values
                error = str(getattr(exc, 'messages', None) or exc)
                status = PendingChange.STATUS_FAILED
        pending.status = status
        pending.decided_by = request.user
        pending.decided_at = timezone.now()
        pending.decision_note = (note + (f'\nNot applied: {error}' if error else '')).strip()[:4000]
        pending.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note'])
        approval = pending.approval
        if approval is not None and approval.status == 'pending':
            approval.decide(user=request.user, approved=bool(approve), comment=note)
    verb = {PendingChange.STATUS_APPLIED: 'approved and applied', PendingChange.STATUS_REJECTED: 'rejected',
            PendingChange.STATUS_FAILED: 'approved but not applied'}[status]
    _audit(request, 'update', org, pending, f'Change request #{pending.pk} for {pending.record_label} {verb}.',
           decision=status, via='approvals' if from_approval else 'customer360', error=error)
    return pending


def withdraw(request, pending):
    from .models import PendingChange
    if not pending.is_pending:
        raise ValueError('This change request has already been decided.')
    if pending.requested_by_id != request.user.pk:
        raise PermissionDenied('Only the person who requested it can withdraw it.')
    pending.status = PendingChange.STATUS_WITHDRAWN
    pending.decided_at = timezone.now()
    pending.save(update_fields=['status', 'decided_at'])
    approval = pending.approval
    if approval is not None and approval.status == 'pending':
        approval.status = 'cancelled'
        approval.decided_at = timezone.now()
        approval.decision_comment = 'Withdrawn by the requester.'
        approval.save(update_fields=['status', 'decided_at', 'decision_comment'])
    _audit(request, 'update', pending.organization, pending, f'Change request #{pending.pk} withdrawn.',
           decision='withdrawn')


def decide_from_approval(request, approval, approve, note=''):
    """psa.views.approval_decide hands Customer 360 change requests here."""
    from .models import PendingChange
    pending = (PendingChange.objects.select_related('organization', 'approval')
               .filter(pk=approval.object_id, organization_id=approval.organization_id).first())
    if pending is None:
        raise ValueError('The change request behind this approval no longer exists.')
    return decide(request, pending, approve, note, from_approval=True)


def _audit(request, action, org, obj, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=org, object_type='change_request',
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request), path=request.path[:500],
                 extra_data={'event': f'customer360_change_request_{action}', **extra})
