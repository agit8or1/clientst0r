"""Who may see and change MDM data. Customer isolation lives here.

MSP technicians only (customer users never see managed-device inventory,
whatever their role says), and per customer:
  * VIEW   = `integrations_view`      — devices, compliance, alerts, reports
  * MANAGE = `integrations_configure` — connections, credentials, mappings,
             policies, matching decisions and lifecycle steps

Rows with organization NULL (MSP-wide / unmapped) are visible only to users
whose role reaches every customer.
"""
from django.db.models import Q

from accounts.permission_utils import orgs_with_perm
from core.models import Organization

VIEW = 'integrations_view'
MANAGE = 'integrations_configure'


def _staff(user):
    from psa.visibility import is_msp_staff
    return bool(user and user.is_authenticated and (user.is_superuser or is_msp_staff(user)))


def allowed_orgs(user, perm=VIEW):
    if not _staff(user):
        return Organization.objects.none()
    ids = orgs_with_perm(user, perm)
    if ids is None:
        return Organization.objects.all()
    return Organization.objects.filter(pk__in=ids)


def has_global_reach(user, perm=VIEW):
    return _staff(user) and orgs_with_perm(user, perm) is None


def has_any(user, perm=VIEW):
    return _staff(user) and (orgs_with_perm(user, perm) is None or allowed_orgs(user, perm).exists())


def visible(user, perm=VIEW, field='organization'):
    q = Q(**{f'{field}__in': allowed_orgs(user, perm)})
    if has_global_reach(user, perm):
        q |= Q(**{f'{field}__isnull': True})
    return q


def can_act_on(user, organization_id, perm=MANAGE):
    if not _staff(user):
        return False
    if organization_id is None:
        return has_global_reach(user, perm)
    return allowed_orgs(user, perm).filter(pk=organization_id).exists()
