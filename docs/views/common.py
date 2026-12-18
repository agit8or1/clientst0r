"""Access checks, decorators and helpers shared by the documentation views.

docs.views.common: moved verbatim from docs/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils.text import slugify
from core.middleware import get_request_organization
from ..models import Document
from ..permissions import (
    can_create_in_org, can_edit, can_edit_in_org, can_edit_in_org_capability, can_publish, customer_may_see,
    may_see_full_source,
)
import mimetypes  # noqa: E402


def _require_customer_visible(request, document):
    """404 for a customer user on internal-only documentation (and on
    global KB articles reached through their placeholder organization)."""
    if not customer_may_see(request.user, document):
        from django.http import Http404
        raise Http404('No Document matches the given query.')
    return document


def _require_full_source(request, document):
    """403 for a customer user on the raw source of an MSP-written article
    (it can hold internal-only blocks)."""
    _require_customer_visible(request, document)
    if not may_see_full_source(request.user, document):
        raise PermissionDenied('This document is maintained by your provider.')
    return document


def _docs_flag(action, record=False):
    """Check the docs role flag for the selected customer. `@require_write`
    alone passes any *_create flag (vault, assets, files, monitoring), so
    until this release a role without docs_create / docs_edit /
    docs_delete could still create, edit or delete documents, templates and
    diagrams. Global View (no customer selected) is left to the view.

    record=True (117.41): edit / delete as a capability at the customer; the
    view checks the record itself (a member limited to own / assigned records
    acts on exactly those)."""
    def decorator(view_func):
        from functools import wraps

        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            org = get_request_organization(request)
            if org is not None:
                if action == 'create':
                    ok = can_create_in_org(request.user, org)
                elif record:
                    ok = can_edit_in_org_capability(request.user, org, action)
                else:
                    ok = can_edit_in_org(request.user, org, action)
                if not ok:
                    raise PermissionDenied(
                        f"Your role does not include the 'docs_{action}' permission for this customer.")
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


# First path segments that docs/urls.py routes before the `<slug>/` catch-alls:
# a slug equal to one of these could never be opened.
_RESERVED_DOC_SLUGS = {
    'create', 'upload', 'import', 'ai', 'export', 'review-queue', 'approval-queue',
    'lifecycle', 'id', 'templates', 'kb', 'bulk', 'customer-groups', 'categories',
    'diagrams', 'api',
}
_RESERVED_DIAGRAM_SLUGS = {'create', 'templates'}


def _unique_slug(model, org, title, reserved=(), fallback='untitled', exclude_pk=None):
    """A slug for `title` that is free in `org` and cannot collide with a fixed
    URL. Slugs are unique per customer; the forms leave the slug out, so
    without this a second document with the same title was an IntegrityError
    (HTTP 500)."""
    base = slugify(title) or fallback
    max_len = model._meta.get_field('slug').max_length
    base = base[:max_len - 6]
    slug, n = base, 2
    taken = model.objects.filter(organization=org)
    if exclude_pk:
        taken = taken.exclude(pk=exclude_pk)
    while slug in reserved or taken.filter(slug=slug).exists():
        slug, n = f'{base}-{n}', n + 1
    return slug


def _uploaded_file_type(request, field_name, file_name=None):
    """
    Resolve the MIME type of an uploaded file.

    The `content_type` attribute only exists on the in-request UploadedFile
    (request.FILES), never on the model's FieldFile. Reading it off a FieldFile
    raises AttributeError, so always resolve it from request.FILES, falling back
    to a mimetypes guess from the filename (or an empty string).
    """
    uploaded = request.FILES.get(field_name)
    # SR-05: the type comes from the file name; the browser's declared type
    # is only a fallback when the name says nothing.
    name = file_name or getattr(uploaded, 'name', '')
    if name:
        guessed, _ = mimetypes.guess_type(name)
        if guessed:
            return guessed
    if uploaded is not None and getattr(uploaded, 'content_type', None):
        return uploaded.content_type
    return ''


class AmbiguousDocument(Exception):
    """Slugs are unique per customer, not across customers: in Global View a
    bare slug can name several documents (v3.17.657)."""

    def __init__(self, matches):
        super().__init__(f'{len(matches)} documents share this slug')
        self.matches = matches


def _any_org_document(slug):
    """The one document with this slug in any customer, for Global View and
    staff cross-customer lookups. Raises Http404 or AmbiguousDocument."""
    from django.http import Http404
    matches = list(Document.objects.filter(slug=slug)
                   .select_related('organization').order_by('organization__name')[:50])
    if not matches:
        raise Http404('No Document matches the given query.')
    if len(matches) > 1:
        raise AmbiguousDocument(matches)
    return matches[0]


def _document_chooser(request, matches, view_name='docs:document_detail'):
    """Ask which customer's document was meant; each choice switches to that
    customer (core.org_handoff) and opens it."""
    from django.urls import reverse
    from core.org_handoff import with_org
    choices = []
    for doc in matches:
        if doc.organization_id:
            url = with_org(reverse(view_name, kwargs={'slug': doc.slug}), doc.organization_id)
        else:
            url = reverse('docs:global_kb_detail', kwargs={'slug': doc.slug})
        choices.append({'document': doc, 'url': url})
    return render(request, 'docs/document_choose.html', {'choices': choices, 'slug': matches[0].slug})


def _require_live_or_editor(request, document):
    """Drafts and documents pending review are for the people who can edit
    or publish them. The lists already hid them from readers, but before
    v3.17.620 a reader could still open (or export, or read the versions of)
    one by its link. Archived documents stay readable: readers have their
    own Archived list."""
    from django.http import Http404
    if (document.is_published and not document.is_draft) or document.is_template:
        return document
    if can_edit(request.user, document) or can_publish(request.user, document):
        return document
    raise Http404('No Document matches the given query.')


def _count_staff_view(document):
    """One UPDATE, no model save — a view must not create a version snapshot
    or race another reader."""
    from django.db.models import F
    from django.utils import timezone
    Document.objects.filter(pk=document.pk).update(
        staff_view_count=F('staff_view_count') + 1,
        last_viewed_at=timezone.now(),
    )


def _lifecycle_context(request, document):
    """Permission flags + template drift for the detail pages."""
    user = request.user
    may_edit = can_edit(user, document)
    may_publish = can_publish(user, document)
    is_owner = bool(document.owner_id and document.owner_id == user.id)
    template = document.source_template
    return {
        'can_edit_doc': may_edit,
        'can_publish_doc': may_publish,
        'can_submit_for_review': (not document.is_archived and not document.is_draft
                                  and not document.is_live and (may_edit or is_owner)),
        'can_mark_reviewed': is_owner or may_edit,
        'source_template': template,
        'template_behind': document.is_behind_template,
    }


def _template_reach_q(request, org):
    """Templates a request may start from: the selected customer's own, and the
    global ones. MSP staff use every global template; a customer user only those
    whose audience includes their customer (117.49, docs.models.kb_audience_q)."""
    from django.db.models import Q
    from docs.models import kb_audience_q
    from psa.visibility import is_msp_staff
    own = Q(organization=org) if org is not None else Q(pk__in=[])
    if is_msp_staff(request.user):
        return own | Q(is_global=True)
    if org is None:
        return own
    return own | kb_audience_q(org)


def _resolve_template(request, org, template_id, *, any_org=False):
    """A template this request may start from, or None."""
    try:
        template_id = int(template_id)
    except (TypeError, ValueError):
        return None
    qs = Document.objects.filter(is_template=True)
    if not any_org:
        # Org templates of the current customer, and shared ones.
        qs = qs.filter(_template_reach_q(request, org)).distinct()
    return qs.filter(pk=template_id).first()


def _link_source_template(request, org, document, *, any_org=False):
    """Record which template (and which version of it) a new document came
    from. The form carries the id in `source_template_id` (set when a template
    is loaded); `?template=` covers the server-side preload. The document is
    never updated from the template afterwards."""
    template_id = request.POST.get('source_template_id') or request.GET.get('template')
    if not template_id:
        return None
    template = _resolve_template(request, org, template_id, any_org=any_org)
    if template is None:
        return None
    document.source_template = template
    document.source_template_version = template.template_version or 1
    return template


# ============================================================================
# Global KB Views (Staff Only)
# ============================================================================

def require_staff_user(view_func):
    """Decorator to require staff user access."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not getattr(request, 'is_staff_user', False) and not request.user.is_superuser:
            messages.error(request, 'Access denied. Global KB is only accessible to staff users.')
            return redirect('core:dashboard')
        return view_func(request, *args, **kwargs)
    return wrapper


def _can_make_global(user):
    """Moving an article into the global KB publishes it to every customer,
    so it needs both global KB edit and publish rights."""
    from psa.views import _check_kb_perm
    return (_check_kb_perm(user, 'kb_edit_articles')
            and _check_kb_perm(user, 'kb_publish_articles'))


def _apply_make_global(form, document):
    """Tick "Global KB article" -> the document joins the global KB (see
    _make_doc_global)."""
    if 'make_global' not in form.fields or not form.cleaned_data.get('make_global'):
        return False
    return _make_doc_global(document)


def _make_doc_global(document):
    """The document joins the global KB, owned by the same placeholder
    organization global_kb_create uses (so removing the original customer does
    not delete it), for every customer. Customer-specific categories are
    dropped here and tags by _finish_make_global after saving. The slug must be
    unique among global articles (global_kb_detail looks them up by slug) and
    within the placeholder organization."""
    from django.db.models import Q
    from django.utils.text import slugify
    from core.models import Organization
    home = Organization.objects.order_by('pk').first() or document.organization
    max_len = Document._meta.get_field('slug').max_length
    base = (document.slug or slugify(document.title) or 'article')[:max_len - 6]
    slug, n = base, 2
    clash = Document.objects.exclude(pk=document.pk)
    while clash.filter(Q(is_global=True) | Q(organization=home), slug=slug).exists():
        slug, n = f'{base}-{n}', n + 1
    document.slug = slug
    document.is_global = True
    document.organization = home
    document.audience = 'all'
    if document.category_id and document.category.organization_id is not None:
        document.category = None
    return True


def _kb_scope_orgs():
    from core.models import Organization
    return Organization.objects.filter(is_active=True).order_by('name')


def _apply_kb_scope(form, document):
    """Global KB editor: a customer picked under Scope moves the article out of
    the global KB into that customer's documentation. Returns the customer, or
    None when it stays global. The slug must be unique in that customer;
    categories of another customer do not follow."""
    choice = form.cleaned_data.get('scope') if 'scope' in form.fields else None
    if not choice or choice in ('global', 'selected'):
        document.is_global = True
        if choice:
            document.audience = 'selected' if choice == 'selected' else 'all'
        return None
    from core.models import Organization
    org = Organization.objects.filter(pk=choice).first()
    if org is None:
        document.is_global = True
        return None
    max_len = Document._meta.get_field('slug').max_length
    base = (document.slug or slugify(document.title) or 'article')[:max_len - 6]
    slug, n = base, 2
    while Document.objects.exclude(pk=document.pk).filter(organization=org, slug=slug).exists():
        slug, n = f'{base}-{n}', n + 1
    document.slug = slug
    document.is_global = False
    document.organization = org
    if document.category_id and document.category.organization_id not in (None, org.pk):
        document.category = None
    return org


def _finish_kb_audience(form, document):
    """After save: the Selected customers / groups of a global article."""
    if 'scope' not in form.fields or not form.cleaned_data.get('scope'):
        return
    if document.audience == 'selected':
        document.shared_with.set(form.cleaned_data.get('share_orgs') or [])
        document.shared_with_groups.set(form.cleaned_data.get('share_groups') or [])
    else:
        document.shared_with.clear()
        document.shared_with_groups.clear()


def _finish_kb_scope(document, org):
    """After save_m2m: drop tags that belong to another customer."""
    document.tags.remove(*document.tags.exclude(organization=org))


def _finish_make_global(document):
    """After save_m2m: customer tags do not follow the article into the
    global KB."""
    document.tags.clear()


def require_kb_perm(perm_name):
    """Require a specific KB permission (cross-org). Superusers/staff users pass."""
    def deco(view_func):
        def wrapper(request, *args, **kwargs):
            from psa.views import _check_kb_perm
            if not _check_kb_perm(request.user, perm_name):
                raise PermissionDenied(f"You don't have the '{perm_name}' permission.")
            return view_func(request, *args, **kwargs)
        return wrapper
    return deco


def _is_staff_request(request):
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(request.user) or getattr(request, 'is_staff_user', False))


def _audit_document(request, document, description, *, extra=None):
    """Audit a lifecycle action. Never blocks the action itself."""
    try:
        from audit.models import AuditLog
        from core.client_ip import get_client_ip
        AuditLog.log(
            user=request.user, action='update',
            organization=None if document.is_global else document.organization,
            object_type='docs.Document', object_id=document.pk,
            object_repr=document.title[:255], description=description[:1000],
            ip_address=get_client_ip(request), path=request.path[:500],
            extra_data=extra or {},
        )
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger('docs').exception('Could not write document audit log')


def _detail_redirect(document):
    if document.is_global:
        return redirect('docs:global_kb_detail', slug=document.slug)
    return redirect('docs:document_detail', slug=document.slug)


def _document_for_action(request, slug):
    """Resolve the document a review/approval action names.

    Slugs are unique per organization only, so a bare slug lookup could hit
    MultipleObjectsReturned. The forms send `pk`; without it the current
    organization's document wins. Permission is checked by each action
    against the document's own organization.
    """
    from django.http import Http404
    qs = Document.objects.filter(slug=slug)
    pk = request.POST.get('pk') or request.GET.get('pk')
    if pk and str(pk).isdigit():
        qs = qs.filter(pk=int(pk))
    org = get_request_organization(request)
    if org is not None:
        from core.utils import descendant_org_ids
        scoped = qs.filter(organization_id__in=descendant_org_ids(org), is_global=False)
        if scoped.exists():
            qs = scoped
    document = qs.order_by('pk').first()
    if document is None:
        raise Http404('No Document matches the given query.')
    return document


def _staff_docs_in_reach(qs, user):
    """Global KB rows plus customer rows where `user` holds docs_view
    (client scope and access groups included); every row for full reach."""
    from django.db.models import Q
    from accounts.permission_utils import orgs_with_perm
    allowed = orgs_with_perm(user, 'docs_view')
    if allowed is None:
        return qs
    return qs.filter(Q(is_global=True) | Q(is_global=False, organization_id__in=allowed))


def _get_accessible_document(request, pk):
    """A document by pk, scoped like the detail pages: the current
    organization and its descendants; MSP staff may open any document (the
    edit view already lets them), and only staff see global KB articles."""
    from django.http import Http404
    from core.utils import descendant_org_ids
    document = get_object_or_404(
        Document.objects.select_related('organization', 'owner', 'source_template'), pk=pk)
    staff = _is_staff_request(request)
    if staff:
        # MSP staff: customer documents only where they hold docs_view
        # (client scope and access groups included), as the lists show.
        from accounts.permission_utils import has_perm_for_org
        if not document.is_global and not has_perm_for_org(request.user, document.organization_id, 'docs_view'):
            raise Http404('No Document matches the given query.')
        return _require_live_or_editor(request, document)
    if document.is_global:
        raise Http404('No Document matches the given query.')
    org = get_request_organization(request)
    if org is not None and document.organization_id in descendant_org_ids(org):
        _require_customer_visible(request, document)
        return _require_live_or_editor(request, document)
    raise Http404('No Document matches the given query.')
