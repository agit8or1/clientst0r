"""Audit entries of Cryptographic Security (158)."""
from __future__ import annotations


def record(request, action, obj, description, *, event, organization=None, changes=None):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    data = {'event': event}
    if changes:
        data['changed_fields'] = changes
    return AuditLog.log(
        user=request.user, action=action, organization=organization or getattr(obj, 'organization', None),
        object_type=f'crypto_security.{type(obj).__name__}', object_id=obj.pk, object_repr=str(obj)[:255],
        description=description, extra_data=data, ip_address=get_client_ip(request), path=request.path)


def diff(before, after):
    return {k: {'from': before[k], 'to': after[k]} for k in sorted(before) if before[k] != after[k]}
