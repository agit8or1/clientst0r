"""Who may see and change the Security (116.17) and Backup & DR (116.18) records.

Both start from the Customer 360 rule (customer360.access: MSP staff only, the
customer inside the user's reach) and add their own existing role flags,
evaluated at that customer (accounts.permission_utils.has_perm_for_org):

* Security profile — reading needs ``assets_view`` and ``security_alerts_view``
  (a role that is kept away from security information does not see the
  customer's control gaps either); changing needs ``assets_edit`` as well.
  There is no dedicated "security profile" flag; adding one would need an
  accounts migration, so the existing flags are combined.
* Backup & DR — the backup module's own flags: ``view_backup_status`` to read,
  ``manage_backup_integrations`` to change plans and record restore tests
  (the same flag backup_monitoring requires to record a restore test).

Anything a user may not read answers 404 (customer users, other customers,
missing flags), so records of another customer are not even confirmed to exist.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.http import Http404

from . import access
from core.client_ip import get_client_ip

SECURITY_VIEW_PERMS = ('assets_view', 'security_alerts_view')
SECURITY_EDIT_PERM = 'assets_edit'
BACKUP_VIEW_PERM = 'view_backup_status'
BACKUP_EDIT_PERM = 'manage_backup_integrations'


def _holds(request, org, perm):
    memo = access._memo(request)
    key = ('perm', org.pk, perm)
    if key not in memo:
        user = request.user
        if user.is_superuser:
            memo[key] = True
        else:
            from accounts.permission_utils import has_perm_for_org
            memo[key] = bool(has_perm_for_org(user, org, perm))
    return memo[key]


def can_view_security(request, org) -> bool:
    return (org is not None and access.can_view(request, org)
            and all(_holds(request, org, p) for p in SECURITY_VIEW_PERMS))


def can_edit_security(request, org) -> bool:
    return can_view_security(request, org) and _holds(request, org, SECURITY_EDIT_PERM)


def can_view_backup(request, org) -> bool:
    return org is not None and access.can_view(request, org) and _holds(request, org, BACKUP_VIEW_PERM)


def can_edit_backup(request, org) -> bool:
    return can_view_backup(request, org) and _holds(request, org, BACKUP_EDIT_PERM)


def security_org_or_404(request, org_id):
    org = access.get_org_or_404(request, org_id)
    if not can_view_security(request, org):
        raise Http404('No such customer.')
    return org


def backup_org_or_404(request, org_id):
    org = access.get_org_or_404(request, org_id)
    if not can_view_backup(request, org):
        raise Http404('No such customer.')
    return org


def require_security_edit(request, org):
    if not can_edit_security(request, org):
        raise PermissionDenied("Your role may not change this customer's security profile.")


def require_backup_edit(request, org):
    if not can_edit_backup(request, org):
        raise PermissionDenied("Your role may not change this customer's backup and DR records.")


def audit(request, action, org, object_type, obj, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=org, object_type=object_type,
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request) or None,
                 user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
                 extra_data={'event': f'customer360_{object_type}_{action}', **extra})
