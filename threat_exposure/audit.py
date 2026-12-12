"""Audit entries of Threat & Exposure (118.2): settings, weights, templates,
overrides, permission-relevant decisions, exceptions, confirmations and AI
score adjustment decisions all go through `record` (audit.models.AuditLog)."""
from __future__ import annotations


def record(user, action, obj, description, *, event='', organization=None, request=None, changes=None,
           extra=None):
    """`action` is an AuditLog action (create / update / delete / export);
    `event` names what happened (e.g. 'threat_weights_changed')."""
    from audit.models import AuditLog
    data = dict(extra or {})
    if event:
        data['event'] = event
    if changes:
        data['changed_fields'] = changes
    kwargs = {}
    if request is not None:
        from core.client_ip import get_client_ip
        kwargs = {'ip_address': get_client_ip(request), 'path': request.path}
    if organization is None:
        organization = getattr(obj, 'organization', None)
    return AuditLog.log(
        user=user, action=action, organization=organization,
        object_type=f'threat_exposure.{type(obj).__name__}', object_id=getattr(obj, 'pk', None),
        object_repr=str(obj)[:255], description=description, extra_data=data, **kwargs)


def diff(before: dict, after: dict) -> dict:
    """{field: {'from': x, 'to': y}} for every changed value."""
    return {k: {'from': before.get(k), 'to': after.get(k)} for k in sorted(set(before) | set(after))
            if before.get(k) != after.get(k)}
