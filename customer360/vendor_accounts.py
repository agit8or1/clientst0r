"""116.5 customer vendor accounts: access rules, renewal alerts, audit.

Access, in order (every view and the section hand-off use these):

* MSP staff only (psa.visibility.is_msp_staff). Customer users get a 404.
* The customer must be inside the user's client scope
  (core.tenancy.accessible_org_ids, the same accessor the customer page and
  module lists use) — otherwise 404, so another customer's records are not
  even confirmed to exist.
* Reading needs `assets_view` at that customer, changing needs `assets_edit`
  (accounts.permission_utils.user_has_org_perm): vendor accounts are part of
  the customer's documented assets and infrastructure.

Credentials are references to vault entries. Only the entry's title is ever
shown, and only to a user who may see the entry (vault.permissions.
visible_passwords); nothing reads the encrypted columns.
"""
from datetime import datetime, time

from django.http import Http404
from django.utils import timezone
from core.client_ip import get_client_ip

VIEW_PERM = 'assets_view'
EDIT_PERM = 'assets_edit'

# vault.Password columns that carry no secret: the only ones read here.
PASSWORD_SAFE_FIELDS = ('id', 'title', 'organization_id', 'is_personal', 'personal_owner_id')


# -- access ----------------------------------------------------------------------

def _is_staff(user):
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(user))


def _has(user, org, perm):
    from accounts.permission_utils import user_has_org_perm
    return bool(user_has_org_perm(user, org, perm))


def in_client_scope(request, org_id, perm=VIEW_PERM):
    from core.tenancy import accessible_org_ids
    allowed = accessible_org_ids(request, perm=perm)
    return allowed is None or org_id in allowed


def can_view(request, org):
    user = request.user
    return (getattr(user, 'is_authenticated', False) and _is_staff(user)
            and in_client_scope(request, org.pk) and _has(user, org, VIEW_PERM))


def can_edit(request, org):
    return can_view(request, org) and _has(request.user, org, EDIT_PERM)


def customer_or_404(request, org_id):
    """The customer `org_id`, or Http404 when this user may not read its
    vendor accounts (customer user, outside the client scope, no permission)."""
    from core.models import Organization
    if not (request.user.is_authenticated and _is_staff(request.user)):
        raise Http404
    org = Organization.objects.filter(pk=org_id).first()
    if org is None or not can_view(request, org):
        raise Http404
    return org


def visible_org_ids(request):
    """Customers whose vendor accounts this user may read: None for all,
    otherwise a set. Used by the shared-catalog page."""
    if not (request.user.is_authenticated and _is_staff(request.user)):
        return set()
    from accounts.permission_utils import orgs_with_perm
    from core.tenancy import accessible_org_ids
    by_perm = orgs_with_perm(request.user, VIEW_PERM)
    by_scope = accessible_org_ids(request, perm=VIEW_PERM)
    if by_perm is None:
        return by_scope
    if by_scope is None:
        return set(by_perm)
    return set(by_perm) & set(by_scope)


# -- credentials -------------------------------------------------------------------

def credential_choices(user, org):
    """Vault entries of `org` this user may see, non-secret columns only."""
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(organization=org, is_personal=False)
    return visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS).order_by('title')


def credential_reference(user, account):
    """What the page may show about `account.credential`:
    None (no reference), {'restricted': True} (exists, not visible to this
    user) or {'title', 'pk'} (visible). Never a username or secret."""
    if not account.credential_id:
        return None
    from vault.models import Password
    from vault.permissions import visible_passwords
    qs = Password.objects.filter(pk=account.credential_id, organization_id=account.organization_id,
                                 is_personal=False)
    row = visible_passwords(user, qs).only(*PASSWORD_SAFE_FIELDS).first()
    if row is None:
        return {'restricted': True}
    return {'restricted': False, 'pk': row.pk, 'title': row.title}


# -- renewal alerts -------------------------------------------------------------------

def renewal_label(account):
    label = f'{account.vendor.name} contract'
    if account.account_number:
        label += f' ({account.account_number})'
    return label[:255]


def detail_path(account):
    from django.urls import reverse
    return reverse('customer360:vendor_account_detail', args=[account.organization_id, account.pk])


def sync_renewal(account):
    """Keep exactly one monitoring.Expiration row for an account that is
    active, not archived and has a contract end date; remove it otherwise.

    The row is what the existing Expirations page, dashboard task panel and
    expiry e-mails (monitoring.expiry_notifications) read, so a vendor
    contract renewal appears there once, under the account's own warning
    window. Changing the end date re-arms the e-mail through the
    notification key (it contains the expiry)."""
    from monitoring.models import Expiration

    current = None
    if account.expiration_id:
        current = Expiration.objects.filter(pk=account.expiration_id).first()

    wanted = bool(account.contract_end and account.is_active and not account.archived)
    if not wanted:
        if current is not None:
            current.delete()
        if account.expiration_id:
            account.expiration = None
            type(account).objects.filter(pk=account.pk).update(expiration=None)
        return None

    expires_at = timezone.make_aware(datetime.combine(account.contract_end, time.min))
    values = {
        'organization_id': account.organization_id,
        'name': renewal_label(account),
        'expiration_type': 'contract',
        'expires_at': expires_at,
        'warning_days': account.renewal_notice_days,
        'auto_renew': account.auto_renew,
        'notes': (f'Vendor contract from Customer 360 ({detail_path(account)}). '
                  'Edit the vendor account to change it.'),
    }
    if current is None:
        current = Expiration.objects.create(**values)
        account.expiration = current
        type(account).objects.filter(pk=account.pk).update(expiration=current)
    else:
        changed = [k for k, v in values.items() if getattr(current, k) != v]
        if changed:
            for k in changed:
                setattr(current, k, values[k])
            current.save(update_fields=changed + ['updated_at'])
    return current


# -- audit --------------------------------------------------------------------------------

def audit(request, action, account, description, extra=None):
    from audit.models import AuditLog
    AuditLog.log(
        user=request.user, action=action, organization=account.organization,
        object_type='customer_vendor_account', object_id=account.pk, object_repr=str(account)[:255],
        description=description, ip_address=get_client_ip(request) or None,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:500], path=request.path[:500],
        extra_data=extra or {},
    )
