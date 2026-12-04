"""Who may see and change a customer's domains (116.8 / 116.9).

* MSP staff only (``psa.visibility.is_msp_staff`` — the rule the client
  workspace uses). Customer users get a 404 for every domains URL.
* Within the staff member's customer reach (``core.tenancy.
  accessible_org_ids`` with the view permission, the workspace's accessor) and
  holding ``monitoring_view`` at that customer. Anything else is a 404, so a
  domain id of another customer does not even reveal that it exists.
* Changes, "accept discovered value", "link existing monitors" and "check now"
  need ``monitoring_edit`` at the customer (403 when the page is visible but
  the change is not allowed).

Discovery only ever runs for domains on the register of a customer the user
may edit: there is no free-form host name lookup.
"""
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404

VIEW_PERM = 'monitoring_view'
EDIT_PERM = 'monitoring_edit'


def _staff(user):
    if not (user and user.is_authenticated and user.is_active):
        return False
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(user))


def can_view(request, org):
    user = request.user
    if not _staff(user):
        return False
    if user.is_superuser:
        return True
    from core.tenancy import accessible_org_ids
    allowed = accessible_org_ids(request, perm=VIEW_PERM)
    if allowed is not None and org.pk not in allowed:
        return False
    from accounts.permission_utils import user_has_org_perm
    return bool(user_has_org_perm(user, org, VIEW_PERM))


def can_edit(request, org):
    if not can_view(request, org):
        return False
    if request.user.is_superuser:
        return True
    from accounts.permission_utils import user_has_org_perm
    return bool(user_has_org_perm(request.user, org, EDIT_PERM))


def org_or_404(request, org_id, *, edit=False):
    from core.models import Organization
    org = get_object_or_404(Organization, pk=org_id)
    if not can_view(request, org):
        raise Http404
    if edit and not can_edit(request, org):
        raise PermissionDenied
    return org


def domain_or_404(request, pk, *, edit=False):
    from customer360.models import CustomerDomain
    domain = get_object_or_404(CustomerDomain.objects.select_related('organization'), pk=pk)
    if not can_view(request, domain.organization):
        raise Http404
    if edit and not can_edit(request, domain.organization):
        raise PermissionDenied
    return domain
