"""
Authorized serving of uploaded files (everything under MEDIA_ROOT).

Until v3.17.599 /media/ was either a 404 (native installs: Django's static()
helper is a no-op with DEBUG=False and the host nginx has no /media/ location)
or world-readable (Docker: nginx aliased /media/ straight to the volume). Now
every /media/<path> request lands here:

  1. The path is normalised and must resolve inside MEDIA_ROOT.
  2. The owning row is found by matching the stored file name against
     MEDIA_REGISTRY — one entry per FileField / ImageField in the project.
  3. That entry's rule decides whether the requesting user may read it.
     A file no registered row claims is a 404: fail closed.

Only branding that renders on unauthenticated pages is public. Everything
else needs a login; anonymous requests are sent to the login page *before*
any lookup result is revealed, so the redirect is not an existence oracle.
A logged-in user who may not read a file gets the same 404 as a missing file.

Templates keep using `{{ obj.field.url }}` — the URL is unchanged, only the
thing answering it is.
"""
from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from django.apps import apps
from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import FieldDoesNotExist
from django.http import FileResponse, Http404, HttpResponseNotModified
from django.utils.http import content_disposition_header, http_date
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_safe
from django.views.static import was_modified_since


# ---------------------------------------------------------------------------
# Who is the user?
# ---------------------------------------------------------------------------

def is_msp_staff(user) -> bool:
    """MSP staff: superuser or a STAFF-type profile (psa.visibility's rule).
    The Django admin-site flag alone is not MSP staff: such an account gets
    the customer rule and never an internal attachment or internal-only
    documentation file (117.40)."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    from psa.visibility import is_msp_staff as _staff
    return _staff(user)


def _membership_org_ids(user, include_descendants=True) -> set:
    """Customers the user belongs to through an active Membership.

    Cached on the user object, which lives for one request.
    """
    attr = '_media_org_ids_desc' if include_descendants else '_media_org_ids'
    cached = getattr(user, attr, None)
    if cached is not None:
        return cached
    ids = set(user.memberships.filter(
        is_active=True, organization__is_active=True,
    ).values_list('organization_id', flat=True))
    if include_descendants:
        from core.utils import descendant_org_ids
        expanded = set()
        for org_id in ids:
            expanded |= descendant_org_ids(org_id)
        ids = expanded
    setattr(user, attr, ids)
    return ids


def _can_reach_org(user, org_id) -> bool:
    """Staff reach the customers they may select (client scope and access
    groups; 117.4: no longer every customer for any staff member); anyone
    else needs a membership."""
    if user.is_superuser:
        return True
    if is_msp_staff(user):
        from accounts.permission_utils import navigable_org_ids
        reach = navigable_org_ids(user)
        if reach is None:
            return True
        if org_id is not None and org_id in reach:
            return True
    return org_id is not None and org_id in _membership_org_ids(user)


def _has_perm_somewhere(user, perm) -> bool:
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, perm)
    return allowed is None or bool(allowed)


def _has_perm_for_org(user, org_id, perm) -> bool:
    from accounts.permission_utils import has_perm_for_org
    return has_perm_for_org(user, org_id, perm)


# ---------------------------------------------------------------------------
# Per-model rules. Each takes (user, obj) and returns True to allow.
# ---------------------------------------------------------------------------

def _allow_public(user, obj):
    return True


def _staff_only(user, obj):
    return is_msp_staff(user)


def _owner_or_staff(user, obj):
    return obj.user_id == user.pk or is_msp_staff(user)


def _ticket_attachment(user, att):
    """Staff: every ticket (as psa `_scoped_ticket_qs`). Customer users get
    what the portal shows them: a client-visible ticket of a customer they
    belong to, and never an internal attachment or one on an internal note."""
    ticket = att.ticket
    if is_msp_staff(user):
        # tickets_view in the ticket's customer (a global role without it,
        # or a restricted technician, no longer reads every attachment); the
        # ticket list's answer, record scope included (117.4).
        from accounts.permission_utils import can_view_row
        return can_view_row(user, ticket, 'tickets_view')
    if att.is_internal:
        return False
    if att.comment_id and att.comment.is_internal:
        return False
    # The ticket pages' rule (psa.visibility.user_can_view_ticket: tickets_view
    # in that customer, shared tickets only, and only their own unless the
    # role sees the organization's - accounts.scope.portal_sees_org_tickets).
    from psa.visibility import user_can_view_ticket
    if not user_can_view_ticket(user, ticket):
        return False
    return ticket.organization_id in _membership_org_ids(user, include_descendants=False)


def _ticket_expense_receipt(user, expense):
    """Expense receipts are MSP-internal financial records: MSP staff who
    can see the expense's ticket (117.49: any staff member read every
    customer's receipts)."""
    if not is_msp_staff(user):
        return False
    from accounts.permission_utils import can_view_row
    return can_view_row(user, expense.ticket, 'tickets_view')


def _document(user, doc, *, template_preview=False):
    org_id = doc.organization_id
    if doc.is_global and not doc.is_template:
        # Global KB articles carry a placeholder organization; only
        # every-customer reach (MSP staff) reads them, never a member of
        # the placeholder customer.
        if not (doc.is_published and not getattr(doc, 'is_draft', False)):
            return is_msp_staff(user) and _has_perm_for_org(user, None, 'docs_view')
        return _has_perm_for_org(user, None, 'docs_view')
    if not doc.is_template:
        # Customer users never get internal-only documentation's files.
        from docs.permissions import customer_may_see
        if not customer_may_see(user, doc):
            return False
    if not doc.is_published or getattr(doc, 'is_draft', False):
        # Unpublished / draft content: staff with docs reach only.
        return is_msp_staff(user) and _has_perm_for_org(user, org_id, 'docs_view')
    if org_id is None:
        if template_preview and doc.is_template:
            # Template thumbnails decorate the "new from template" picker that
            # every docs_view holder sees.
            return _has_perm_somewhere(user, 'docs_view')
        # Global KB: only every-customer reach (has_perm_for_org(None)).
        return _has_perm_for_org(user, None, 'docs_view')
    # 117.4: the document list's answer (org-wide grant, or a record the
    # user's own / assigned-records grant reaches).
    from accounts.permission_utils import can_view_row
    return can_view_row(user, doc, 'docs_view')


def _document_file(user, doc):
    return _document(user, doc)


def _document_preview(user, doc):
    return _document(user, doc, template_preview=True)


def _diagram(user, diagram):
    org_id = diagram.organization_id
    if not diagram.is_published:
        return is_msp_staff(user) and _has_perm_for_org(user, org_id, 'docs_view')
    if diagram.is_global:
        # diagram_detail serves global diagrams to every customer user.
        return _has_perm_somewhere(user, 'docs_view')
    # 117.4 / 117.41: the diagram list's answer (record scope included).
    from accounts.permission_utils import can_view_row
    return can_view_row(user, diagram, 'docs_view')


def _location(user, loc):
    if is_msp_staff(user):
        # 117.4: the location pages' rule (the owning or an associated
        # customer within the staff member's reach), not every location for
        # any staff member.
        org_ids = [loc.organization_id] if loc.organization_id else []
        org_ids += list(loc.associated_organizations.values_list('pk', flat=True))
        return any(_can_reach_org(user, oid) for oid in org_ids)
    mine = _membership_org_ids(user)
    if loc.organization_id is not None and loc.organization_id in mine:
        return True
    return loc.associated_organizations.filter(pk__in=mine).exists()


def _organization_logo(user, org):
    return _can_reach_org(user, org.pk)


def _rack(user, rack):
    """Racks live under /monitoring/ (SectionPermissionMiddleware gates it on
    `monitoring_view`); the stored diagram/photos follow the same flag in
    the rack's customer instead of bare membership."""
    return (_can_reach_org(user, rack.organization_id)
            and _has_perm_for_org(user, rack.organization_id, 'monitoring_view'))


def _rack_child(user, obj):
    return _rack(user, obj.rack)


def _vault_attachment_allowed(user, att):
    """151.9 (INVENTORY G-20): a file on a vault entry is treated like the
    entry's secret: the entry must exist in the attachment's customer, the
    user must hold reveal permission there (personal entries: their owner
    only) and no vault lockdown may cover it. Fails closed."""
    try:
        from vault.models import Password
        from vault import policy_state
        from vault.policy import AccessRequest, reach_allowed
        entry = Password.objects.filter(pk=att.entity_id, organization_id=att.organization_id).first()
        if entry is None:
            return False
        access = AccessRequest(user=user, request=None, channel='web', action='reveal_password',
                               credential=entry)
        if not reach_allowed(access):
            return False
        return not policy_state.active_lockdowns_for(user=user, password=entry, channel='web')
    except Exception:  # noqa: BLE001 - cannot verify: refuse
        return False


def _files_attachment(user, att):
    # 117.41: org-wide files_view, or the attachment's record is in the reach of a
    # grant limited to own / assigned records (files.access).
    from files.access import record_files_perm
    if not record_files_perm(user, att.organization_id, att.entity_type, att.entity_id, 'files_view'):
        return False
    if att.entity_type == 'password':
        return (_has_perm_for_org(user, att.organization_id, 'vault_view')
                and _vault_attachment_allowed(user, att))
    if att.entity_type == 'threat_finding':
        # 118.17 finding evidence: the finding's own rule (Threat & Exposure
        # details at the customer; the module switch is part of it).
        from threat_exposure import access as threat_access
        return threat_access.has_perm(user, att.organization_id, 'threat_view_details')
    if att.entity_type == 'restore_test':
        # 74.11 restore test evidence: MSP staff who see backup status at the customer.
        return is_msp_staff(user) and _has_perm_for_org(user, att.organization_id, 'view_backup_status')
    if att.entity_type == 'location':
        # 116.13 site photos: the site sheet's rule (MSP staff, assets_view).
        return is_msp_staff(user) and _has_perm_for_org(user, att.organization_id, 'assets_view')
    if att.entity_type == 'threat_evidence':
        # 118.15 assessment evidence: Threat & Exposure detail readers at the customer only.
        from threat_exposure import access as threat_access
        return threat_access.has_perm(user, att.organization_id, 'threat_view_details')
    if att.entity_type == 'document':
        # An attachment is as private as its document: drafts stay with
        # editors/staff and internal-only documentation stays with staff.
        from docs.models import Document
        doc = Document.objects.filter(pk=att.entity_id).first()
        return doc is not None and doc.organization_id == att.organization_id and _document(user, doc)
    return True


def _generated_report(user, report):
    """Mirrors reports.views.generated_download, which lives under the
    staff-only /reports/ section (accounts.middleware STAFF_ONLY_PREFIXES).

    Before this rule was tightened a customer user holding
    `reports_view_dashboards` in *any* membership could fetch the stored
    file of a report generated for another customer they merely belonged to,
    and customer users at all could read MSP report files the /reports/ pages
    never show them. The flag is now checked in the report's own customer.
    """
    if user.is_superuser:
        return True
    if not is_msp_staff(user):
        return False
    if not _has_perm_for_org(user, report.organization_id, 'reports_view_dashboards'):
        return False
    return report.organization_id in _membership_org_ids(user, include_descendants=False)


def _asset_photo(user, asset):
    """Whoever may view the asset: assets_view for its customer, or for a
    sub-customer when the asset is shared down (Asset.visible_to_org)."""
    if _has_perm_for_org(user, asset.organization_id, 'assets_view'):
        return True
    if not asset.is_shared_with_descendants:
        return False
    from accounts.permission_utils import orgs_with_perm
    from core.utils import descendant_org_ids
    allowed = orgs_with_perm(user, 'assets_view') or set()
    return bool(set(allowed) & (descendant_org_ids(asset.organization_id) - {asset.organization_id}))


def _never(user, obj):
    """Files that are never served over HTTP."""
    return False


def _profile_owner_or_staff(user, profile):
    return profile.user_id == user.pk or is_msp_staff(user)


def _office_revision(user, rev):
    """A stored Office revision: whoever may view the file it belongs to.
    (A file document or attachment points at its current revision's file, so
    this rule also answers for those names.)"""
    from office.targets import target_of
    target = target_of(rev)
    return target is not None and target.can_view(user)


def _office_file(user, f):
    from office.targets import OfficeFileTarget
    return OfficeFileTarget(f).can_view(user)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MediaRule:
    model: str                 # "app_label.ModelName"
    field: str
    authorize: Callable
    prefixes: tuple = ()       # upload_to prefixes, for picking candidates fast
    public: bool = False       # served to anonymous visitors
    filename_attr: str = ''    # attribute holding the original upload name


MEDIA_REGISTRY = (
    # PSA
    MediaRule('psa.TicketAttachment', 'file', _ticket_attachment,
              ('psa/',), filename_attr='filename'),
    MediaRule('psa.TicketExpense', 'receipt_file', _ticket_expense_receipt,
              ('psa/expenses/',)),
    # Documents + diagrams
    MediaRule('docs.Document', 'file', _document_file, ('documents/files/',)),
    MediaRule('docs.Document', 'preview_image', _document_preview, ('documents/previews/',)),
    MediaRule('docs.Diagram', 'png_export', _diagram, ('diagrams/png/',)),
    MediaRule('docs.Diagram', 'svg_export', _diagram, ('diagrams/svg/',)),
    MediaRule('docs.Diagram', 'thumbnail', _diagram, ('diagrams/thumbnails/',)),
    # Locations
    MediaRule('locations.Location', 'satellite_image', _location, ('locations/satellite/',)),
    MediaRule('locations.Location', 'street_view_image', _location, ('locations/street/',)),
    MediaRule('locations.Location', 'area_map_image', _location, ('locations/maps/',)),
    MediaRule('locations.Location', 'property_diagram', _location, ('locations/diagrams/',)),
    # Organizations + system branding
    MediaRule('core.Organization', 'logo', _organization_logo, ('organizations/logos/',)),
    # Customer portal branding: shown on the portal sign-in pages, so public.
    MediaRule('core.SystemSetting', 'portal_logo', _allow_public, ('branding/portal/',), public=True),
    MediaRule('core.SystemSetting', 'portal_login_background_image', _allow_public,
              ('branding/portal/backgrounds/',), public=True),
    MediaRule('core.SystemSetting', 'custom_logo', _allow_public, ('branding/',), public=True),
    MediaRule('core.SystemSetting', 'background_image', _allow_public,
              ('branding/backgrounds/',), public=True),
    MediaRule('core.SystemSetting', 'geoip_map_background_image', _staff_only,
              ('branding/geoip/',)),
    # Users
    MediaRule('accounts.UserProfile', 'avatar', _profile_owner_or_staff, ('avatars/',)),
    MediaRule('accounts.UserProfile', 'background_image', _profile_owner_or_staff,
              ('backgrounds/',)),
    MediaRule('resourcing.UserCertification', 'attachment', _owner_or_staff,
              ('certifications/',)),
    # Generic attachments: <org_id>/<entity_type>/<entity_id>/<uuid>.<ext>
    MediaRule('files.Attachment', 'file', _files_attachment,
              ('0', '1', '2', '3', '4', '5', '6', '7', '8', '9'),
              filename_attr='original_filename'),
    # Assets
    MediaRule('assets.Asset', 'photo', _asset_photo, ('assets/photos/',)),
    # Imports, racks, reports
    MediaRule('imports.ImportJob', 'source_file', _staff_only, ('imports/',)),
    # Migration rehearsal staging: source attachments held until apply; never served.
    MediaRule('imports.StagedRecord', 'blob', _never, ('imports/staging/',)),
    # PSA export bundles: may hold credentials; deleted once staged, never served.
    MediaRule('imports.MigrationPlan', 'source_bundle', _never, ('imports/staging/bundles/',)),
    MediaRule('monitoring.Rack', 'closet_diagram', _rack, ('rack_diagrams/',)),
    MediaRule('monitoring.RackDevice', 'photo', _rack_child, ('rack_devices/',)),
    MediaRule('monitoring.RackResource', 'photo', _rack_child, ('rack_resources/',)),
    MediaRule('reports.GeneratedReport', 'file', _generated_report, ('reports/',)),
    # Office documents: binary revisions, templates / diagnostics files, and
    # quarantined saves (downloaded only through office views, never here).
    MediaRule('office.FileRevision', 'file', _office_revision, ('office/revisions/',),
              filename_attr='original_name'),
    MediaRule('office.OfficeFile', 'file', _office_file, ('office/files/',),
              filename_attr='name'),
    MediaRule('office.QuarantinedSave', 'file', _never, ('office/quarantine/',)),
    # CRM assessment evidence (115.4): served only by crm.views_assessment.evidence_download,
    # which checks crm_view and the opportunity's customer scope.
    MediaRule('crm.AssessmentAnswer', 'evidence', _never, ('crm_assessments/',)),
)


def _model_for(rule):
    try:
        model = apps.get_model(rule.model)
        model._meta.get_field(rule.field)
    except (LookupError, FieldDoesNotExist):
        return None
    return model


def find_owner(name):
    """(rule, obj) for the first registered row whose field stores `name`.

    Rules whose upload prefix matches are tried first; the rest follow so a
    row saved under an older upload_to is still found. None when unclaimed.
    """
    likely = [r for r in MEDIA_REGISTRY if name.startswith(r.prefixes)]
    rest = [r for r in MEDIA_REGISTRY if r not in likely]
    for rule in likely + rest:
        model = _model_for(rule)
        if model is None:
            continue
        manager = getattr(model, '_base_manager', model.objects)
        obj = manager.filter(**{rule.field: name}).first()
        if obj is not None:
            return rule, obj
    return None, None


# ---------------------------------------------------------------------------
# Streaming
# ---------------------------------------------------------------------------

def resolve_under_media_root(name):
    """Absolute Path for a stored name, or Http404 if it escapes MEDIA_ROOT."""
    if not name or not isinstance(name, str) or '\x00' in name:
        raise Http404('File not found')
    try:
        root = os.path.realpath(settings.MEDIA_ROOT)
        full = os.path.realpath(os.path.join(root, name))
    except (ValueError, OSError):
        raise Http404('File not found')
    # Containment after every symlink and '..' is resolved.
    if not full.startswith(root.rstrip(os.sep) + os.sep):
        raise Http404('File not found')
    if not os.path.isfile(full):
        raise Http404('File not found')
    return Path(full)


def stream_file(request, full_path, stored_name, download_name=None, *, public=False):
    """FileResponse with safe type / disposition headers.

    The type comes from the stored name (what is on disk), the disposition
    name from the original upload name when we have one.
    """
    stat = full_path.stat()
    if not was_modified_since(request.META.get('HTTP_IF_MODIFIED_SINCE'), stat.st_mtime):
        return HttpResponseNotModified()

    from files.views import _delivery_type

    download_name = download_name or posixpath.basename(stored_name)
    content_type, inline = _delivery_type(stored_name)
    is_svg = stored_name.lower().endswith('.svg')
    if is_svg:
        # SVG still renders in <img> (diagram exports), but opened directly it
        # downloads, and the CSP sandbox stops any embedded script.
        content_type = 'image/svg+xml'

    response = FileResponse(open(full_path, 'rb'), content_type=content_type)
    response['Content-Disposition'] = content_disposition_header(not inline, download_name)
    response['X-Content-Type-Options'] = 'nosniff'
    response['Last-Modified'] = http_date(stat.st_mtime)
    response['Cache-Control'] = 'public, max-age=3600' if public else 'private, max-age=300'
    if not inline:
        response['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


def _normalise(path):
    """Reject anything but a plain relative path; return it canonicalised."""
    if not path or '\x00' in path or '\\' in path or path.startswith('/'):
        return None
    parts = path.split('/')
    if any(p in ('', '.', '..') for p in parts):
        return None
    return posixpath.normpath(path)


@require_safe
@xframe_options_sameorigin   # document_detail embeds PDFs in an iframe
def serve_media(request, path):
    name = _normalise(path)
    if name is None:
        raise Http404('File not found')

    rule, obj = find_owner(name)
    if rule is not None and rule.public:
        return stream_file(request, resolve_under_media_root(name), name, public=True)

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())

    if rule is None or not request.user.is_active or not rule.authorize(request.user, obj):
        raise Http404('File not found')
    return _serve_authorized(request, name, rule, obj)


def _serve_authorized(request, name, rule, obj):
    """Stream a file whose owner rule has authorized the signed-in user."""
    download_name = getattr(obj, rule.filename_attr, '') if rule.filename_attr else ''
    if rule.model == 'files.Attachment':
        from vault.attachments import is_vault_attachment, serve as serve_vault_attachment
        if is_vault_attachment(obj):
            # 151.9: decided like a reveal and audited per file before it is opened.
            return serve_vault_attachment(request, obj, name, download_name or None)
    full = resolve_under_media_root(name)
    return stream_file(request, full, name, download_name or None)
