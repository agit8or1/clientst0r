"""
Co-managed IT access in the customer portal (roadmap 77.10).

A co-managed IT user is a customer account (never MSP staff) with a portal
membership at exactly the customer being worked, whose role holds
`portal_comanaged_it` (the built-in "Co-managed IT" add-on role, or a
customer role that ticks it). The permission does nothing on its own: the
MSP switches co-managed access on per customer (portal.CoManagedAccess, off
by default), and adding / editing assets and documentation are two further
switches there.

What a co-managed IT user gets, all bounded by the active portal membership's
organization (queries filter on it; another customer's row is a 404):

  * tickets: the organization's shared tickets, filing and public replies
    (the role's portal_tickets_* flags and the existing portal ticket pages;
    internal notes and internal attachments are never shown or writable);
  * assets: list and detail of the organization's assets, a fixed set of
    inventory fields (no notes, custom fields, purchase cost or supplier
    references); add and edit those fields while asset editing is on;
  * documentation: the organization's documents a customer may see
    (docs.permissions rule: shared with the customer and published, or
    written by the customer's own users), internal-only blocks stripped;
    write new documents and edit the ones the customer's users wrote while
    document editing is on. Never the global KB, templates or MSP-internal
    documents;
  * credentials: nothing extra. The portal Credentials page and its reveal
    go through the vault sharing rule, policy and approvals as for every
    portal user.

Never billing (no billing permission in the role), MSP settings or staff
pages (portal users are kept off the staff surface by
core.portal_surface.PortalUserGuardMiddleware).

Every request a co-managed IT user makes on portal pages is written to the
audit log (`audit_request`, called by portal.views.portal_required); the
co-managed pages write a specific entry (`audit`) instead.
"""
from __future__ import annotations

import logging

from django.db.models import Q
from django.http import Http404

logger = logging.getLogger(__name__)

COMANAGED_FLAG = 'portal_comanaged_it'
ROLE_SEED_KEY = 'customer_comanaged_it'
AUDIT_CHANNEL = 'portal_comanaged'

# Asset fields a co-managed IT user sees and, while editing is on, changes.
ASSET_VIEW_FIELDS = (
    'name', 'asset_type', 'asset_tag', 'serial_number', 'manufacturer', 'model', 'hostname', 'ip_address',
    'mac_address', 'os_name', 'os_version', 'cpu', 'ram_gb', 'storage', 'firmware_version', 'purchase_date',
    'warranty_expiry', 'vendor_end_of_life', 'vendor_end_of_support',
)
ASSET_EDIT_FIELDS = (
    'name', 'asset_type', 'asset_tag', 'serial_number', 'manufacturer', 'model', 'hostname', 'ip_address',
    'mac_address', 'os_name', 'os_version', 'cpu', 'ram_gb', 'storage', 'firmware_version', 'purchase_date',
    'warranty_expiry',
)

_UNSET = object()


def settings_for(organization):
    """The customer's CoManagedAccess row, or None (never switched on)."""
    from .models import CoManagedAccess
    if organization is None:
        return None
    return CoManagedAccess.objects.filter(organization=organization).first()


def holds_comanaged_role(membership) -> bool:
    from psa.visibility import membership_flag
    return membership_flag(membership, COMANAGED_FLAG, False)


def comanaged_access(request):
    """The active customer's CoManagedAccess when the request's portal user
    is co-managed IT there (switch on, role holds the permission, not MSP
    staff); else None. Memoized on the request."""
    cached = getattr(request, '_comanaged_access', _UNSET)
    if cached is not _UNSET:
        return cached
    result = None
    m = getattr(request, 'portal_membership', None)
    if m is not None and m.is_active and holds_comanaged_role(m):
        from psa.visibility import is_msp_staff
        if not is_msp_staff(request.user):
            s = settings_for(m.organization)
            result = s if (s is not None and s.enabled) else None
    request._comanaged_access = result
    return result


def comanaged_required(view_func):
    """portal_required, then 404 unless the user is co-managed IT at the
    active customer (a page that is not there for them, not a refusal that
    tells them it exists)."""
    from functools import wraps

    from .views import portal_required

    @wraps(view_func)
    @portal_required
    def wrapped(request, *args, **kwargs):
        access = comanaged_access(request)
        if access is None:
            raise Http404('Co-managed access is not enabled for your account')
        request.comanaged = access
        return view_func(request, *args, **kwargs)

    return wrapped


# --- querysets (customer isolation: always the active membership's organization) ---

def assets_for(organization, membership=None):
    """The organization's assets; with `membership`, only those at the
    member's locations when they are limited to some (portal.locations)."""
    from assets.models import Asset
    qs = Asset.objects.filter(organization=organization)
    if membership is not None:
        from .locations import restrict_assets
        qs = restrict_assets(qs, membership)
    return qs


def _customer_authored_q():
    from django.contrib.auth.models import User

    from psa.visibility import msp_staff_q
    staff_ids = User.objects.filter(msp_staff_q()).values('pk')
    return Q(created_by__isnull=False) & ~Q(created_by__in=staff_ids)


def documents_for(organization, membership=None):
    """The organization's documents a co-managed IT user may read: shared
    with the customer and published, or written by a customer-side user.
    Never global KB articles, templates, archived or uploaded-file rows. A
    member limited to some locations gets none (77.3: documents have no
    location)."""
    from docs.models import Document
    shared = Q(is_client_visible=True, is_published=True, is_draft=False)
    qs = (Document.objects.filter(organization=organization, is_global=False, is_template=False,
                                    is_archived=False)
            .exclude(content_type='file')
            .filter(shared | _customer_authored_q()))
    if membership is not None:
        from .locations import restrict_documents
        qs = restrict_documents(qs, membership)
    return qs


def can_edit_document(access, document) -> bool:
    """Edit only documents the customer's own users wrote (their raw source
    holds nothing internal to the MSP), and only while editing is on."""
    from docs.permissions import customer_authored
    return bool(access and access.allow_doc_edit and not document.is_global
                and customer_authored(document))


# --- audit ---------------------------------------------------------------------------

def audit(request, action, obj=None, description='', extra=None, success=True):
    """One audit entry for a co-managed IT action. Never raises."""
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    request._comanaged_audited = True
    m = getattr(request, 'portal_membership', None)
    data = {'channel': AUDIT_CHANNEL}
    data.update(extra or {})
    try:
        AuditLog.log(
            user=request.user, action=action, organization=getattr(m, 'organization', None),
            object_type=obj._meta.label if obj is not None else 'portal.page',
            object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255] if obj is not None else '',
            description=description[:1000], ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:500], path=request.path[:500],
            extra_data=data, success=success)
    except Exception:  # pragma: no cover - auditing never breaks the page
        logger.exception('co-managed audit write failed: %s', description)


def audit_request(request, response):
    """Called by portal_required after every portal view: a co-managed IT
    user's request that the view did not audit itself gets a generic entry
    (read for GET / HEAD, update otherwise)."""
    if getattr(request, '_comanaged_audited', False):
        return
    if getattr(request, 'portal_membership', None) is None or comanaged_access(request) is None:
        return
    match = getattr(request, 'resolver_match', None)
    view = getattr(match, 'view_name', '') or request.path
    action = 'read' if request.method in ('GET', 'HEAD') else 'update'
    audit(request, action, description=f'Co-managed IT {request.method} {view}',
          extra={'view': view, 'status': getattr(response, 'status_code', None)})
