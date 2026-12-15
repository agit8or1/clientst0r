"""
Docs views
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils.text import slugify
from django.http import Http404, JsonResponse
from accounts.permission_utils import can_view_row, filter_by_org_perm
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from core.decorators import require_write, require_admin, require_organization_context
from core.org_handoff import org_handoff
from core.ai_gate import require_ai_enabled_json
from core.tenancy import get_org_object_or_404
from .models import Document, DocumentCategory, SearchQueryLog
from .forms import DocumentForm
from .permissions import (
    apply_publish_rules, body_html_for, can_create_in_org, can_delete, can_edit,
    can_act_on_diagram, can_edit_in_org, can_edit_in_org_capability, can_publish, can_publish_in_org,
    customer_may_see, diagrams_in_reach,
    may_see_full_source, visible_documents,
)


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


import os  # noqa: E402
import mimetypes  # noqa: E402
from core.tenancy import is_cross_tenant_user
from audit.guard import audited_export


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


@login_required
def document_list(request):
    """
    List all documents in current organization (NOT including global KB) with filtering.
    In global view mode, shows all documents across all organizations.
    """
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: show all documents across all organizations
        documents = Document.objects.published().filter(
            is_global=False,  # Exclude global KB articles
            is_template=False  # Exclude templates
        ).select_related('organization').prefetch_related('tags', 'category')
    else:
        # Organization view: this org's docs and its descendants'. Bare
        # `organization=org` stopped at the selected org, so a parent
        # organization could open a subsidiary's document by slug (v3.17.571)
        # but never saw it listed.
        documents = Document.objects.for_organization(org).published().filter(
            is_global=False,  # Exclude global KB articles
            is_template=False  # Exclude templates
        ).select_related('organization').prefetch_related('tags', 'category')

    # Customer users never list internal-only documentation.
    documents = visible_documents(documents, request.user)
    # The rows the user's grants reach, with their record scope (117.4).
    documents = filter_by_org_perm(documents, request.user, 'docs_view')

    # Filter by category
    category_id = request.GET.get('category')
    if category_id:
        documents = documents.filter(category_id=category_id)

    # Filter by tag
    tag_id = request.GET.get('tag')
    if tag_id:
        documents = documents.filter(tags__id=tag_id)

    # Search query. A customer user matches only the text they would read:
    # a word inside an internal-only block must not surface the document.
    query = request.GET.get('q', '').strip()
    if query:
        from .kb_visibility import text_search_q
        from .permissions import is_customer_user
        documents = documents.filter(text_search_q(
            documents, query, customer_copy=is_customer_user(request.user)))

    documents = documents.order_by('-updated_at')
    if query and not category_id and not tag_id and not documents.exists():
        SearchQueryLog.record(query, result_count=0, source='docs',
                              user=request.user, organization=org)
    from .kb_grouping import group_documents_by_category
    documents, _groups = group_documents_by_category(
        documents.select_related('category__parent'))

    # Get all categories and tags for filters
    if in_global_view:
        categories = DocumentCategory.objects.all().order_by('organization__name', 'order', 'name')
        from core.models import Tag
        tags = Tag.objects.all().order_by('organization__name', 'name')
    else:
        categories = DocumentCategory.objects.for_organization(org).order_by(
            'organization__name', 'order', 'name')
        from core.models import Tag
        # Tag is a plain Model with no OrganizationManager, so it scopes by
        # the same id set directly.
        from core.utils import descendant_org_ids
        tags = Tag.objects.filter(
            organization_id__in=descendant_org_ids(org)).order_by('name')

    # Check if user has write permission
    # The rule of @require_write on the create / edit / delete views (117.44:
    # the Django admin-site flag is no write grant).
    from core.decorators import passes_require_write
    has_write_permission = passes_require_write(request)

    # Issue #144: carry the active filters onto the bulk-export links so
    # "Export All" exports exactly what the list is showing.
    from urllib.parse import urlencode
    export_params = {k: v for k, v in (
        ('category', category_id), ('tag', tag_id), ('q', query)) if v}
    export_query = ('?' + urlencode(export_params)) if export_params else ''

    return render(request, 'docs/document_list.html', {
        'can_make_global': _can_make_global(request.user),
        'org_docs': documents,
        'org': org,
        'export_query': export_query,
        'categories': categories,
        'tags': tags,
        'selected_category': category_id,
        'selected_tag': tag_id,
        'query': query,
        'has_write_permission': has_write_permission,
        'in_global_view': in_global_view,
    })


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


@login_required
@org_handoff
def document_detail(request, slug):
    """
    View document details with rendered markdown.
    Supports global view mode for superusers/staff users.
    """
    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: access document from any organization
        try:
            document = _any_org_document(slug)
        except AmbiguousDocument as many:
            return _document_chooser(request, many.matches)
    else:
        # Organization view: filter by current org
        document = get_org_object_or_404(Document, org, slug=slug)
    if not document.is_global and not can_view_row(request.user, document, 'docs_view'):
        raise Http404   # same rule as the list (117.4)
    _require_customer_visible(request, document)
    _require_live_or_editor(request, document)

    # Get versions
    versions = document.versions.select_related('created_by')[:10]  # Last 10 versions
    version_total = document.versions.count()

    # Check if user has write permission
    # The rule of @require_write on the create / edit / delete views (117.44:
    # the Django admin-site flag is no write grant).
    from core.decorators import passes_require_write
    has_write_permission = passes_require_write(request)

    _count_staff_view(document)

    file_preview = None
    if document.content_type == 'file' and document.file:
        from .services.file_preview import build_preview
        file_preview = build_preview(document.file)

    return render(request, 'docs/document_detail.html', {
        'document': document,
        'file_preview': file_preview,
        'rendered_body': body_html_for(request.user, document),
        'versions': versions,
        'version_total': version_total,
        'has_write_permission': has_write_permission,
        'in_global_view': in_global_view,
        'pending_proposals': _pending_proposals(request, document),
        'pending_ai_draft': _pending_ai_draft(request, document),
        **_lifecycle_context(request, document),
    })


def _pending_ai_draft(request, document):
    """117.65: the newest AI review draft waiting on this document, for
    people who may edit it while AI is on; None otherwise."""
    from core.ai_gate import ai_features_enabled
    from .models import DocumentAIDraft
    if document.is_global or not ai_features_enabled():
        return None
    draft = (DocumentAIDraft.objects.filter(document=document, state=DocumentAIDraft.STATE_PENDING)
             .only('pk').first())
    if draft is None or not can_edit(request.user, document):
        return None
    return draft


def _pending_proposals(request, document):
    """116.24: the link to this document's documentation proposals awaiting
    review (Customer 360), for staff who can read them; None otherwise."""
    from django.apps import apps
    if not apps.is_installed('customer360'):
        return None
    from customer360 import doc_proposals
    return doc_proposals.pending_link(request, document)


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


def _prefill_from_query(request, org):
    """Initial title / category / tags from `?title=&category=&tags=`
    (readiness "Create it" links). Category and tags resolve by name or slug
    within `org` only; anything that doesn't match is ignored."""
    from core.prefill import match_name_or_slug, org_tags, text_param
    out = {}
    title = text_param(request, 'title', Document._meta.get_field('title').max_length)
    if title:
        out['title'] = title
    if org is not None:
        cat = text_param(request, 'category')
        if cat and ',' not in cat:
            match = match_name_or_slug(
                DocumentCategory.objects.filter(organization=org), cat).order_by('pk').first()
            if match is not None:
                out['category'] = match
        tags = org_tags(request, org)
        if tags:
            out['tags'] = tags
    return out


@login_required
@org_handoff
@require_write
@_docs_flag('create')
@require_organization_context
def document_create(request):
    """
    Create new document, optionally from a template.
    """
    org = get_request_organization(request)
    may_publish = can_publish(request.user, Document(organization=org))

    # Check if creating from template
    template_id = request.GET.get('template')
    initial_data = {}
    selected_template = None

    if template_id:
        selected_template = _resolve_template(request, org, template_id)
        if selected_template is not None:
            initial_data = {
                'title': '',  # Leave title empty for new document
                'body': selected_template.body,
                'content_type': selected_template.content_type,
                'category': selected_template.category,
                'tags': selected_template.tags.all(),  # Include tags from template
            }
        else:
            messages.warning(request, 'Template not found.')

    if request.method != 'POST':
        initial_data.update(_prefill_from_query(request, org))

    if request.method == 'POST':
        form = DocumentForm(request.POST, request.FILES, organization=org,
                            can_publish=may_publish, can_make_global=_can_make_global(request.user))
        if form.is_valid():
            document = form.save(commit=False)
            document.organization = org
            document.slug = _unique_slug(Document, org, document.title, _RESERVED_DOC_SLUGS, 'document')
            document.created_by = request.user
            document.last_modified_by = request.user
            document.is_template = False  # Ensure created docs are not templates
            _link_source_template(request, org, document)
            note = apply_publish_rules(
                document, request.user,
                requested_publish=form.cleaned_data.get('is_published'),
                was_live=False)

            # Handle file upload
            if document.content_type == 'file' and document.file:
                document.file_size = document.file.size
                # content_type only exists on the freshly uploaded file (UploadedFile),
                # not on the model's FieldFile — read it from request.FILES with a
                # mimetypes fallback so we never touch FieldFile.content_type.
                document.file_type = _uploaded_file_type(request, 'file', document.file.name)
                # Auto-generate title from filename if not provided
                if not document.title or document.title == '':
                    import os
                    document.title = os.path.splitext(document.file.name)[0]
                    document.slug = _unique_slug(Document, org, document.title, _RESERVED_DOC_SLUGS, 'document')

            made_global = _apply_make_global(form, document)
            document.save()
            form.save_m2m()
            if made_global:
                _finish_make_global(document)
            messages.success(request, f"Document '{document.title}' created successfully.")
            if note:
                messages.info(request, note)
            if made_global:
                return redirect('docs:global_kb_detail', slug=document.slug)
            return redirect('docs:document_detail', slug=document.slug)
    else:
        form = DocumentForm(organization=org, initial=initial_data,
                            can_make_global=_can_make_global(request.user),
                            can_publish=may_publish)

    # Get available templates for dropdown
    from django.db.models import Q
    templates = Document.objects.filter(
        Q(organization=org) | Q(organization=None, is_global=True),
        is_template=True
    ).order_by('title')

    return render(request, 'docs/document_form.html', {
        'form': form,
        'action': 'Create',
        'templates': templates,
        'selected_template': selected_template,
    })


@login_required
@org_handoff
@require_write
def document_edit(request, slug):
    """
    Edit document (creates version automatically).
    """
    org = get_request_organization(request)

    # Try to find document - handle cross-org editing for staff users
    try:
        if org:
            # Normal case: user has org context, try that first
            document = Document.objects.get(slug=slug, organization=org)
        else:
            # Global view or no org: get any matching document
            document = _any_org_document(slug)
    except AmbiguousDocument as many:
        return _document_chooser(request, many.matches, 'docs:document_edit')
    except Document.DoesNotExist:
        # If not found in current org, check if user is staff and document exists elsewhere
        if request.user.is_superuser or getattr(request, 'is_staff_user', False):
            try:
                document = _any_org_document(slug)
            except AmbiguousDocument as many:
                return _document_chooser(request, many.matches, 'docs:document_edit')
            # Found in different org - switch context temporarily for this edit
            org = document.organization
            messages.info(request, f"Editing document from organization: {org.name if org else 'Global KB'}")
        else:
            # Regular user can't access documents outside their org
            raise Http404("No Document matches the given query.")

    if not document.is_global and not can_view_row(request.user, document, 'docs_view'):
        raise Http404   # same rule as the list (117.4)
    _require_full_source(request, document)
    if not can_edit(request.user, document):
        raise PermissionDenied("Your role does not include the 'docs_edit' permission for this customer.")
    may_publish = can_publish(request.user, document)
    was_live = document.is_live

    if request.method == 'POST':
        form = DocumentForm(request.POST, request.FILES, instance=document, organization=org,
                            owner_organization=document.organization,
                            can_publish=may_publish,
                            can_make_global=_can_make_global(request.user))
        if form.is_valid():
            document = form.save(commit=False)
            document.last_modified_by = request.user
            note = apply_publish_rules(
                document, request.user,
                requested_publish=form.cleaned_data.get('is_published'),
                was_live=was_live)

            # Handle file upload
            if document.content_type == 'file' and document.file:
                document.file_size = document.file.size
                document.file_type = _uploaded_file_type(request, 'file', document.file.name)

            made_global = _apply_make_global(form, document)
            document.save()
            form.save_m2m()
            if made_global:
                _finish_make_global(document)
            messages.success(request, f"Document '{document.title}' updated successfully.")
            if note:
                messages.info(request, note)
            if made_global:
                messages.info(request, 'It is now a global KB article, shared with every customer.')
                return redirect('docs:global_kb_detail', slug=document.slug)
            return redirect('docs:document_detail', slug=document.slug)
    else:
        form = DocumentForm(instance=document, organization=org,
                            owner_organization=document.organization,
                            can_publish=may_publish,
                            can_make_global=_can_make_global(request.user))

    return render(request, 'docs/document_form.html', {
        'form': form,
        'document': document,
        'action': 'Edit',
    })


@login_required
@require_write
def document_delete(request, slug):
    """
    Delete document. Requires write permission.
    """
    org = get_request_organization(request)
    document = get_org_object_or_404(Document, org, slug=slug)
    _require_customer_visible(request, document)
    if not can_delete(request.user, document):
        raise PermissionDenied("Your role does not include the 'docs_delete' permission for this customer.")

    if request.method == 'POST':
        title = document.title
        document.delete()
        messages.success(request, f"Document '{title}' deleted successfully.")

        # Handle AJAX requests
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': True, 'message': f"Document '{title}' deleted successfully."})

        return redirect('docs:document_list')

    return render(request, 'docs/document_confirm_delete.html', {
        'document': document,
    })


@login_required
@require_write
@_docs_flag('create')
@require_organization_context
@require_http_methods(["POST"])
def document_upload(request):
    """
    Bulk upload multiple files as documents.
    """
    import logging
    logger = logging.getLogger(__name__)
    # SR-18: counts only, never form values or file names.
    logger.info('Document upload from user %s: %d file(s)', request.user.pk,
                len(request.FILES.getlist('files')))

    org = get_request_organization(request)
    files = request.FILES.getlist('files')
    category_id = request.POST.get('category')

    category = None
    if category_id:
        try:
            category = DocumentCategory.objects.get(id=category_id, organization=org)
        except DocumentCategory.DoesNotExist:
            pass

    uploaded_count = 0
    failed = []

    from .upload_check import check as check_upload, stored_type
    for file in files:
        problem = check_upload(file)
        if problem:
            failed.append(f'{file.name}: {problem}')
            continue
        try:
            # Generate title from filename
            title = os.path.splitext(file.name)[0]
            slug = slugify(title)

            # Make slug unique
            base_slug = slug
            counter = 1
            while Document.objects.filter(organization=org, slug=slug).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1

            # Create document
            Document.objects.create(
                organization=org,
                title=title,
                slug=slug,
                content_type='file',
                file=file,
                file_size=file.size,
                file_type=stored_type(file),
                category=category,
                created_by=request.user,
                last_modified_by=request.user,
                # Without docs_publish an upload lands as a draft.
                is_published=can_publish_in_org(request.user, org),
            )
            uploaded_count += 1

        except Exception as e:
            failed.append(f"{file.name}: " + public_error(e, 'upload failed', log=logger))

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({
            'success': True,
            'uploaded': uploaded_count,
            'failed': failed
        })
    else:
        if uploaded_count > 0:
            messages.success(request, f"Successfully uploaded {uploaded_count} file(s).")
        if failed:
            messages.warning(request, f"Failed to upload: {', '.join(failed)}")
        return redirect('docs:document_list')


def _docs_ai_ready():
    """
    Whether AI document features are usable right now.

    Per project convention (CLAUDE.md) AI features are gated by BOTH the
    `psa_ai_enabled` master switch AND a configured LLM provider.

    Returns (ok: bool, message: str). `message` is a user-facing reason when
    not ok, otherwise the provider name.
    """
    from core.ai_gate import AI_DISABLED_MESSAGE, ai_features_enabled
    from .services.llm_providers import is_llm_configured

    if not ai_features_enabled():
        return (False, AI_DISABLED_MESSAGE)
    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return (False, f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.')
    return (True, provider_name)


def _looks_like_html(text):
    """
    Best-effort guess at whether AI-returned content is HTML or Markdown.

    Issue #140: the review prompt ASKS for HTML, but models frequently return
    Markdown anyway (especially when the source document was Markdown-ish, like
    an SOP). If we blindly store it as content_type='html', `render_content`
    passes it through verbatim and the reader sees literal '##' / '**' markup —
    "goes to MD format instead of html". Detecting the real format lets us store
    the matching content_type so the document always renders correctly.

    Heuristic: real HTML from the model opens with a block-level tag. We look
    for an early block-level element rather than any '<...>' so that stray angle
    brackets or inline `<code>` in Markdown don't get misread as HTML.
    """
    import re
    if not text:
        return False
    head = text.lstrip()[:2000]
    return bool(re.search(
        r'<(?:h[1-6]|p|div|section|article|table|ul|ol|pre|blockquote|header|main)[\s>]',
        head,
        re.IGNORECASE,
    ))


@login_required
@require_write
@_docs_flag('create')
@require_organization_context
def document_import(request):
    """
    Import one or more DOCX / PDF / TXT / Markdown files as editable Knowledge
    Base documents, extracting their text so they can be edited and AI-reviewed.

    Issue #140. Unlike `document_upload` (which stores files as opaque blobs),
    this pulls the text out into `Document.body` so the content is searchable,
    editable, and reviewable by AI. Bulk by design — accepts multiple files.
    """
    from .services.document_import import extract_document_text, SUPPORTED_EXTENSIONS

    org = get_request_organization(request)
    ai_ok, ai_message = _docs_ai_ready()

    from .services.ai_documentation_generator import AIDocumentationGenerator

    if request.method == 'POST':
        files = request.FILES.getlist('files')
        category_id = request.POST.get('category')
        run_ai = request.POST.get('run_ai') == 'on'
        standard = request.POST.get('standard', 'general')

        category = None
        if category_id:
            try:
                category = DocumentCategory.objects.get(id=category_id, organization=org)
            except (DocumentCategory.DoesNotExist, ValueError):
                pass

        if not files:
            messages.warning(request, 'No files were selected for import.')
            return redirect('docs:document_import')

        results = []
        for f in files:
            extraction = extract_document_text(f)
            if not extraction['success']:
                results.append({'name': f.name, 'success': False, 'error': extraction['error']})
                continue

            try:
                title = os.path.splitext(f.name)[0]
                base_slug = slugify(title) or 'imported-document'
                slug = base_slug
                counter = 1
                while Document.objects.filter(organization=org, slug=slug).exists():
                    slug = f"{base_slug}-{counter}"
                    counter += 1

                document = Document.objects.create(
                    organization=org,
                    title=title,
                    slug=slug,
                    body=extraction['text'],
                    content_type='markdown',  # extracted plain text; AI review may upgrade to html
                    file=f,
                    file_size=f.size,
                    file_type=_uploaded_file_type(request, 'files', f.name),
                    category=category,
                    created_by=request.user,
                    last_modified_by=request.user,
                    # Without docs_publish an import lands as a draft.
                    is_published=can_publish_in_org(request.user, org),
                )
                results.append({
                    'name': f.name,
                    'success': True,
                    'title': document.title,
                    'slug': document.slug,
                    'document_id': document.id,
                    'kind': extraction['kind'],
                    'truncated': extraction['truncated'],
                })
            except Exception as e:  # noqa: BLE001 — one bad file shouldn't abort the batch.
                results.append({'name': f.name, 'success': False, 'error': str(e)})

        imported = [r for r in results if r['success']]
        if imported:
            messages.success(request, f"Imported {len(imported)} document(s).")
        failed = [r for r in results if not r['success']]
        if failed:
            messages.warning(request, f"{len(failed)} file(s) could not be imported.")

        return render(request, 'docs/document_import.html', {
            'results': results,
            'run_ai': run_ai and ai_ok,
            'standard': standard,
            'ai_ok': ai_ok,
            'ai_message': ai_message,
            'categories': DocumentCategory.objects.filter(organization=org).order_by('name'),
            'standards': AIDocumentationGenerator.REVIEW_STANDARDS,
            'accept': ','.join(SUPPORTED_EXTENSIONS),
        })

    return render(request, 'docs/document_import.html', {
        'ai_ok': ai_ok,
        'ai_message': ai_message,
        'categories': DocumentCategory.objects.filter(organization=org).order_by('name'),
        'standards': AIDocumentationGenerator.REVIEW_STANDARDS,
        'accept': ','.join(SUPPORTED_EXTENSIONS),
    })


@login_required
@require_write
@require_http_methods(["POST"])
def ai_review_import(request):
    """
    Run AI review on a single imported document: reformat it to the chosen
    standard and return the list of gaps found. The improved body is saved
    as a draft to compare and accept (117.65); the document is unchanged.

    Issue #140. Called once per document from the import results page so each
    LLM call is its own short request (never a multi-doc request that would
    blow the gunicorn worker timeout — cf. issue #138).
    """
    import json
    import logging

    # Everything runs inside the try so the import page always gets JSON
    # with a reason. An uncaught error used to come back as Django's HTML
    # 500 page, which the page could only show as "Review failed (HTTP 500)"
    # (issue #140).
    try:
        from .services.ai_documentation_generator import AIDocumentationGenerator

        ai_ok, ai_message = _docs_ai_ready()
        if not ai_ok:
            return JsonResponse({'success': False, 'error': ai_message}, status=400)

        data = json.loads(request.body or '{}')
        document_id = data.get('document_id')
        standard = data.get('standard', 'general')

        org = get_request_organization(request)
        try:
            document = Document.objects.get(id=document_id, organization=org)
        except (Document.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'success': False, 'error': 'Document not found.'}, status=404)
        # Overwriting the body is an edit of that document: docs_edit in its
        # customer (and, for customer users, only documents they may see the
        # source of). Before this any write-ish role could rewrite any
        # document of the selected customer by id.
        if not (customer_may_see(request.user, document)
                and may_see_full_source(request.user, document)
                and can_edit(request.user, document)):
            return JsonResponse({'success': False, 'error': 'Document not found.'}, status=404)

        generator = AIDocumentationGenerator(organization=get_request_organization(request))
        result = generator.review_imported_document(
            document.title, document.body, standard=standard, output_format='html'
        )

        if not result['success']:
            return JsonResponse(result, status=502)

        # The prompt asks for HTML, but models often return Markdown regardless
        # (issue #140). Store the content_type that matches what actually came
        # back so `render_content` renders it correctly instead of showing raw
        # markup. If it's Markdown, `render_content` converts it on display.
        content = result['content']
        content_type = 'html' if _looks_like_html(content) else 'markdown'

        # 117.65: the result is a draft beside the document. The document is
        # not changed until someone compares the draft and accepts it.
        from django.db import transaction
        from django.urls import reverse
        from .models import DocumentAIDraft
        gaps = [str(g)[:500] for g in (result.get('gaps') or [])][:50]
        with transaction.atomic():
            DocumentAIDraft.objects.filter(document=document, state=DocumentAIDraft.STATE_PENDING).update(
                state=DocumentAIDraft.STATE_SUPERSEDED)
            draft = DocumentAIDraft.objects.create(
                document=document, body=content, content_type=content_type, standard=str(standard)[:50],
                gaps=gaps, base_hash=DocumentAIDraft.hash_body(document.body), created_by=request.user)
        _audit_ai_draft(request, draft, 'create', 'AI review draft saved for review (document unchanged)')

        return JsonResponse({
            'success': True,
            'slug': document.slug,
            'content_type': content_type,
            'gaps': gaps,
            'draft_id': draft.pk,
            'review_url': reverse('docs:ai_draft_review', args=[draft.pk]),
        })

    except Exception as e:
        return JsonResponse({'success': False, 'error': public_error(
            e, 'AI review failed', log=logging.getLogger('docs'))}, status=500)


def _audit_ai_draft(request, draft, action, description, success=True):
    from audit.models import AuditLog
    doc = draft.document
    AuditLog.log(user=request.user, action=action, organization=doc.organization,
                 object_type='docs.DocumentAIDraft', object_id=draft.pk,
                 object_repr=f'AI review draft #{draft.pk} of {doc.title}'[:255],
                 description=description, success=success, path=request.path,
                 extra_data={'document_id': doc.pk, 'standard': draft.standard, 'state': draft.state})


def _ai_draft_for(request, pk):
    """The draft, if this user may edit its document; 404 otherwise (the
    same checks the review itself used). AI switched off: 404."""
    from core.ai_gate import ai_features_enabled
    from .models import DocumentAIDraft
    if not ai_features_enabled():
        raise Http404
    org = get_request_organization(request)
    draft = (DocumentAIDraft.objects.select_related('document', 'created_by', 'decided_by')
             .filter(pk=pk, document__organization=org).first() if org else None)
    if draft is None:
        raise Http404
    document = draft.document
    if not (customer_may_see(request.user, document) and may_see_full_source(request.user, document)
            and can_edit(request.user, document)):
        raise Http404
    return draft


@login_required
@require_write
def ai_draft_review(request, pk):
    """117.65 OPTIONAL AI: compare an AI review draft with the document."""
    draft = _ai_draft_for(request, pk)
    return render(request, 'docs/ai_draft_review.html', {
        'draft': draft,
        'document': draft.document,
        'current_html': draft.document.render_content(),
        'proposed_html': draft.render_proposed(),
        'changed_since': draft.document_changed(),
    })


@login_required
@require_write
@require_http_methods(["POST"])
def ai_draft_accept(request, pk):
    """Accept the draft: the document takes the proposed body as a normal
    edit (a version is kept; approval-gated documents go back to draft).
    Refused when the draft was decided already or the document changed
    since the review read it."""
    from django.db import transaction
    from django.utils import timezone
    from .models import DocumentAIDraft
    draft = _ai_draft_for(request, pk)
    with transaction.atomic():
        document = Document.objects.select_for_update().get(pk=draft.document_id)
        if draft.state != DocumentAIDraft.STATE_PENDING:
            messages.info(request, 'This draft was already decided.')
            return redirect('docs:ai_draft_review', pk=draft.pk)
        if DocumentAIDraft.hash_body(document.body) != draft.base_hash:
            _audit_ai_draft(request, draft, 'update', 'AI review draft not accepted: document changed since the '
                                                      'review', success=False)
            messages.error(request, 'The document was edited after this review, so the draft was not applied. '
                                    'Run the AI review again, or copy what you need into the editor.')
            return redirect('docs:ai_draft_review', pk=draft.pk)
        claimed = DocumentAIDraft.objects.filter(pk=draft.pk, state=DocumentAIDraft.STATE_PENDING).update(
            state=DocumentAIDraft.STATE_ACCEPTED, decided_by=request.user, decided_at=timezone.now())
        if not claimed:
            messages.info(request, 'This draft was already decided.')
            return redirect('docs:ai_draft_review', pk=draft.pk)
        was_live = document.is_live
        document.body = draft.body
        document.content_type = draft.content_type
        document.last_modified_by = request.user
        note = apply_publish_rules(document, request.user, requested_publish=None, was_live=was_live)
        document.save()
        draft.refresh_from_db()
        _audit_ai_draft(request, draft, 'update', 'AI review draft accepted into the document')
    messages.success(request, 'AI review accepted. The previous text is kept in the version history.'
                     + (f' {note}' if isinstance(note, str) and note else ''))
    return redirect('docs:document_detail', slug=document.slug)


@login_required
@require_write
@require_http_methods(["POST"])
def ai_draft_discard(request, pk):
    """Discard the draft; the document stays as it is."""
    from django.utils import timezone
    from .models import DocumentAIDraft
    draft = _ai_draft_for(request, pk)
    claimed = DocumentAIDraft.objects.filter(pk=draft.pk, state=DocumentAIDraft.STATE_PENDING).update(
        state=DocumentAIDraft.STATE_DISCARDED, decided_by=request.user, decided_at=timezone.now())
    if claimed:
        draft.refresh_from_db()
        _audit_ai_draft(request, draft, 'update', 'AI review draft discarded')
        messages.success(request, 'AI review draft discarded. The document is unchanged.')
    else:
        messages.info(request, 'This draft was already decided.')
    return redirect('docs:document_detail', slug=draft.document.slug)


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


@login_required
@require_staff_user
def global_kb_list(request):
    """
    List all global KB articles (staff only) with filtering.
    """
    from django.db.models import Q

    # Global KB articles (exclude templates - templates have their own list)
    documents = Document.objects.published().filter(
        is_global=True,
        is_template=False  # Exclude templates
    ).select_related('category__parent', 'last_modified_by').prefetch_related('tags')

    # Filter by category
    category_id = request.GET.get('category')
    if category_id:
        documents = documents.filter(category_id=category_id)

    # Filter by tag
    tag_id = request.GET.get('tag')
    if tag_id:
        documents = documents.filter(tags__id=tag_id)

    # Search query
    query = request.GET.get('q', '').strip()
    if query:
        documents = documents.filter(
            Q(title__icontains=query) | Q(body__icontains=query)
        )

    documents = documents.order_by('-updated_at')
    if query and not category_id and not tag_id and not documents.exists():
        SearchQueryLog.record(query, result_count=0, source='global_kb',
                              user=request.user)
    # Grouped under category headings (order, name; Uncategorized last).
    from .kb_grouping import group_documents_by_category
    documents, _groups = group_documents_by_category(documents)

    # Get global categories (organization=None) for filters - sorted alphabetically
    categories = DocumentCategory.objects.filter(organization__isnull=True).order_by('order', 'name')
    from core.models import Tag
    # Global KB doesn't use tags, but keep for template compatibility
    tags = Tag.objects.none()

    return render(request, 'docs/global_kb_list.html', {
        'documents': documents,
        'categories': categories,
        'tags': tags,
        'selected_category': category_id,
        'selected_tag': tag_id,
        'query': query,
        'can_set_portal': can_publish(request.user, Document(is_global=True)),
    })


@login_required
@require_http_methods(['POST'])
@require_kb_perm('kb_edit_articles')
def global_kb_portal_bulk(request):
    """Show selected global KB articles in every customer portal, or make
    them staff only. Portal visibility is a publishing decision, so the user
    needs publish rights on the global KB as well."""
    if not can_publish(request.user, Document(is_global=True)):
        raise PermissionDenied("You can't change portal visibility.")
    action = request.POST.get('action')
    if action not in ('show', 'hide'):
        messages.error(request, 'Choose an action.')
        return redirect('docs:global_kb_list')
    ids = [i for i in request.POST.getlist('ids') if i.isdigit()]
    if not ids:
        messages.warning(request, 'Select at least one article.')
        return redirect('docs:global_kb_list')
    visible = action == 'show'
    docs = list(Document.objects.filter(pk__in=ids, is_global=True, is_template=False))
    changed = Document.objects.filter(pk__in=[d.pk for d in docs]).exclude(
        is_client_visible=visible).update(is_client_visible=visible)
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(
        user=request.user, action='update', organization=None,
        object_type='docs.Document', object_id=None,
        object_repr=f'{len(docs)} global KB article(s)',
        description=('Showed global KB articles in all customer portals' if visible
                     else 'Made global KB articles staff only')[:1000],
        ip_address=get_client_ip(request), path=request.path[:500],
        extra_data={'portal_visible': visible, 'article_ids': [d.pk for d in docs],
                    'changed': changed},
    )
    messages.success(request, f"{changed} article(s) now "
                              f"{'shown in every customer portal' if visible else 'staff only'}.")
    return redirect('docs:global_kb_list')


@login_required
@require_staff_user
def global_kb_detail(request, slug):
    """
    View global KB article (staff only).
    """
    document = get_object_or_404(Document, slug=slug, is_global=True)
    _count_staff_view(document)

    return render(request, 'docs/global_kb_detail.html', {
        'document': document,
        'version_total': document.versions.count(),
        **_lifecycle_context(request, document),
    })


@login_required
@require_kb_perm('kb_edit_articles')
def global_kb_create(request):
    """
    Create global KB article (staff only), optionally from a template.
    """
    # Get first organization as placeholder (global docs still need an org reference)
    from core.models import Organization
    org = Organization.objects.first()

    if not org:
        messages.error(request, 'At least one organization must exist.')
        return redirect('docs:global_kb_list')

    # Check if creating from template
    template_id = request.GET.get('template')
    initial_data = {}
    selected_template = None

    if template_id:
        try:
            selected_template = _staff_docs_in_reach(Document.objects.filter(is_template=True),
                                                     request.user).get(id=template_id)
            initial_data = {
                'title': '',  # Leave title empty for new document
                'body': selected_template.body,
                'content_type': selected_template.content_type,
                'category': selected_template.category,
                'tags': selected_template.tags.all(),  # Include tags from template
            }
        except Document.DoesNotExist:
            messages.warning(request, 'Template not found.')

    # Pre-select category if ?category=<slug> was supplied (e.g. from PSA KB browse).
    pre_cat_slug = (request.GET.get('category') or '').strip()
    if pre_cat_slug and 'category' not in initial_data:
        pre_cat = DocumentCategory.objects.filter(
            slug=pre_cat_slug, organization__isnull=True
        ).first()
        if pre_cat:
            initial_data['category'] = pre_cat

    # Global KB articles are shown in every customer portal unless unticked.
    # (Org-scoped documents keep the model default: staff only.)
    initial_data.setdefault('is_client_visible', True)
    may_publish = can_publish(request.user, Document(organization=org, is_global=True))
    form_kwargs = dict(organization=org, include_global_categories=True,
                       can_publish=may_publish, global_article=True, scope_orgs=_kb_scope_orgs())
    if request.method == 'POST':
        form = DocumentForm(request.POST, **form_kwargs)
        if form.is_valid():
            document = form.save(commit=False)
            document.organization = org
            document.is_global = True  # Mark as global KB
            document.is_template = False  # Ensure created KB articles are not templates
            document.created_by = request.user
            document.last_modified_by = request.user
            _link_source_template(request, org, document, any_org=True)
            scoped = _apply_kb_scope(form, document)
            # Free in the organization the article is filed under (a scoped
            # article moves to that customer); a repeated title used to be a 500.
            document.slug = _unique_slug(Document, document.organization, document.title,
                                         _RESERVED_DOC_SLUGS, 'article')
            note = apply_publish_rules(
                document, request.user,
                requested_publish=form.cleaned_data.get('is_published'),
                was_live=False)
            document.save()
            form.save_m2m()
            if note:
                messages.info(request, note)
            if not scoped:
                _finish_kb_audience(form, document)
            if scoped:
                _finish_kb_scope(document, scoped)
                document.shared_with.clear()
                document.shared_with_groups.clear()
                messages.success(request, f"Article '{document.title}' created for {scoped.name} only.")
                return redirect('docs:document_detail', slug=document.slug)
            messages.success(request, f"Global KB article '{document.title}' created successfully.")
            return redirect('docs:global_kb_detail', slug=document.slug)
    else:
        form = DocumentForm(initial=initial_data, **form_kwargs)

    # Get available templates for dropdown (from any org for global KB)
    templates = _staff_docs_in_reach(Document.objects.filter(is_template=True), request.user).order_by('title')

    return render(request, 'docs/global_kb_form.html', {
        'form': form,
        'action': 'Create',
        'templates': templates,
        'selected_template': selected_template,
    })


@login_required
@require_kb_perm('kb_edit_articles')
def global_kb_edit(request, slug):
    """
    Edit global KB article (staff only).
    """
    document = get_object_or_404(Document, slug=slug, is_global=True)
    was_live = document.is_live
    form_kwargs = dict(organization=document.organization, include_global_categories=True,
                       can_publish=can_publish(request.user, document), global_article=True,
                       scope_orgs=_kb_scope_orgs())

    if request.method == 'POST':
        form = DocumentForm(request.POST, instance=document, **form_kwargs)
        if form.is_valid():
            document = form.save(commit=False)
            document.last_modified_by = request.user
            scoped = _apply_kb_scope(form, document)  # stays global unless a customer was picked
            note = apply_publish_rules(
                document, request.user,
                requested_publish=form.cleaned_data.get('is_published'),
                was_live=was_live)
            document.save()
            form.save_m2m()
            if note:
                messages.info(request, note)
            if not scoped:
                _finish_kb_audience(form, document)
            if scoped:
                _finish_kb_scope(document, scoped)
                document.shared_with.clear()
                document.shared_with_groups.clear()
                messages.success(request, f"'{document.title}' is now {scoped.name}'s only; it left the "
                                          'global KB.')
                return redirect('docs:document_detail', slug=document.slug)
            messages.success(request, f"Global KB article '{document.title}' updated successfully.")
            return redirect('docs:global_kb_detail', slug=document.slug)
    else:
        form = DocumentForm(instance=document, **form_kwargs)

    return render(request, 'docs/global_kb_form.html', {
        'form': form,
        'document': document,
        'action': 'Edit',
    })


@login_required
@require_kb_perm('kb_edit_articles')
def global_kb_delete(request, slug):
    """
    Delete global KB article (staff only).
    """
    document = get_object_or_404(Document, slug=slug, is_global=True)

    if request.method == 'POST':
        title = document.title
        document.delete()
        messages.success(request, f"Global KB article '{title}' deleted successfully.")
        return redirect('docs:global_kb_list')

    return render(request, 'docs/global_kb_confirm_delete.html', {
        'document': document,
    })


# ============================================================================
# Template Management Views
# ============================================================================

@login_required
@require_write
def template_list(request):
    """
    List all document templates (organization-specific + global templates).
    """
    from django.db.models import Q

    org = get_request_organization(request)

    # Show org-specific templates AND global templates
    templates = Document.objects.filter(
        Q(organization=org) | Q(organization=None, is_global=True),
        is_template=True
    ).order_by('title')

    return render(request, 'docs/template_list.html', {
        'templates': templates,
    })


@login_required
@require_write
@_docs_flag('create')
def template_create(request):
    """
    Create new document template.
    """
    org = get_request_organization(request)

    if request.method == 'POST':
        form = DocumentForm(request.POST, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.organization = org
            template.slug = _unique_slug(Document, org, template.title, _RESERVED_DOC_SLUGS, 'template')
            template.created_by = request.user
            template.last_modified_by = request.user
            template.is_template = True  # Force as template
            template.is_published = True
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' created successfully.")
            return redirect('docs:template_list')
    else:
        initial_data = {'is_template': True}
        form = DocumentForm(organization=org, initial=initial_data)

    return render(request, 'docs/template_form.html', {
        'form': form,
        'action': 'Create',
    })


def _editable_templates(request):
    """Templates this user may edit or delete. Shared (global) templates
    belong to the MSP, so only MSP staff may change them; customer users
    manage their own customer's templates."""
    from django.db.models import Q
    org = get_request_organization(request)
    qs = Document.objects.filter(is_template=True)
    # MSP staff: superusers and User Type Staff, not the Django admin-site
    # flag (117.40).
    from psa.visibility import is_msp_staff
    if (request.user.is_superuser or getattr(request, 'is_staff_user', False)
            or is_msp_staff(request.user)):
        return qs.filter(Q(organization=org) | Q(organization=None, is_global=True))
    if org is None:
        return qs.none()
    return qs.filter(organization=org)


@login_required
@require_write
@_docs_flag('edit')
def template_edit(request, pk):
    """
    Edit document template.
    """
    org = get_request_organization(request)
    template = get_object_or_404(_editable_templates(request), pk=pk)

    if request.method == 'POST':
        form = DocumentForm(request.POST, instance=template, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.is_template = True  # Ensure it stays a template
            template.last_modified_by = request.user
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' updated successfully.")
            return redirect('docs:template_list')
    else:
        form = DocumentForm(instance=template, organization=org)

    return render(request, 'docs/template_form.html', {
        'form': form,
        'template': template,
        'action': 'Edit',
    })


@login_required
@require_write
@_docs_flag('delete')
def template_delete(request, pk):
    """
    Delete document template.
    """
    template = get_object_or_404(_editable_templates(request), pk=pk)

    if request.method == 'POST':
        title = template.title
        template.delete()
        messages.success(request, f"Template '{title}' deleted successfully.")
        return redirect('docs:template_list')

    return render(request, 'docs/template_confirm_delete.html', {
        'template': template,
    })

# ===== Diagram Views =====

@login_required
def diagram_list(request):
    """
    List all diagrams in current organization with filtering.
    In global view mode, shows all diagrams across all organizations.
    """
    from django.db.models import Q
    from .models import Diagram

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: show ALL diagrams across all organizations
        diagrams = Diagram.objects.filter(
            is_published=True,
            is_template=False
        ).select_related('organization').prefetch_related('tags')
    else:
        # Get org-specific and global diagrams (exclude templates); the
        # customer's diagrams within the docs_view grant's record scope (117.4).
        diagrams = Diagram.objects.filter(
            Q(pk__in=diagrams_in_reach(Diagram.objects.all(), request.user, org).values('pk'))
            | Q(is_global=True),
            is_published=True,
            is_template=False  # Exclude templates
        ).prefetch_related('tags')

    # Filter by diagram type
    diagram_type = request.GET.get('type')
    if diagram_type:
        diagrams = diagrams.filter(diagram_type=diagram_type)

    # Filter by tag
    tag_id = request.GET.get('tag')
    if tag_id:
        diagrams = diagrams.filter(tags__id=tag_id)

    # Search query
    query = request.GET.get('q', '').strip()
    if query:
        diagrams = diagrams.filter(
            Q(title__icontains=query) | Q(description__icontains=query)
        )

    diagrams = diagrams.order_by('-last_edited_at')

    # Get tags for filters
    from core.models import Tag
    if in_global_view:
        # In global view, show all tags
        tags = Tag.objects.all().order_by('name')
    else:
        tags = Tag.objects.filter(organization=org).order_by('name')

    # Get diagram type choices
    from .models import Diagram as DiagramModel
    diagram_types = DiagramModel.DIAGRAM_TYPES

    return render(request, 'docs/diagram_list.html', {
        'diagrams': diagrams,
        'current_organization': org,
        'tags': tags,
        'diagram_types': diagram_types,
        'selected_type': diagram_type,
        'selected_tag': tag_id,
        'query': query,
        'in_global_view': in_global_view,
    })


@login_required
def diagram_detail(request, slug):
    """
    View diagram details with PNG/SVG export.
    Supports global view mode for superusers/staff users.
    """
    from django.db.models import Q
    from .models import Diagram

    org = get_request_organization(request)

    in_global_view = not org and is_cross_tenant_user(request)

    if in_global_view:
        # Global view: can access any diagram
        diagram = get_object_or_404(Diagram, slug=slug)
    else:
        diagram = get_object_or_404(
            Diagram.objects.filter(Q(organization=org) | Q(is_global=True)),
            slug=slug
        )
        # Unpublished diagrams are hidden from the list; by slug they stay
        # with MSP staff and people who may edit them (the stored PNG/SVG
        # already followed that rule in core.media_views).
        # 117.4: the list's answer (the docs_view grant's record scope).
        if not diagram.is_global and not can_view_row(request.user, diagram, 'docs_view'):
            raise Http404('No Diagram matches the given query.')
        if not diagram.is_published:
            from psa.visibility import is_msp_staff
            if not (is_msp_staff(request.user)
                    or can_act_on_diagram(request.user, diagram, 'edit')):
                raise Http404('No Diagram matches the given query.')

    # Get versions
    versions = diagram.versions.all()[:10]  # Last 10 versions

    # Edit and Delete work only on the selected customer's own diagram, for a
    # role holding docs_edit / docs_delete there; show the buttons only then.
    own = org is not None and diagram.organization_id == org.pk
    return render(request, 'docs/diagram_detail.html', {
        'diagram': diagram,
        'versions': versions,
        'current_organization': org,
        'in_global_view': in_global_view,
        'can_edit_diagram': own and can_act_on_diagram(request.user, diagram, 'edit'),
        'can_delete_diagram': own and can_act_on_diagram(request.user, diagram, 'delete'),
    })


@login_required
@require_write
@_docs_flag('create')
def diagram_create(request):
    """
    Create new diagram, optionally from a template - redirects to editor.
    """
    from django.db.models import Q
    from .models import Diagram

    org = get_request_organization(request)

    # Check if creating from template
    template_id = request.GET.get('template')
    initial_data = {}
    selected_template = None
    template_xml = ''

    if template_id:
        try:
            # Allow both org-specific templates and global templates
            selected_template = Diagram.objects.get(
                Q(organization=org) | Q(organization=None, is_global=True),
                id=template_id,
                is_template=True
            )
            template_xml = selected_template.diagram_xml
            initial_data = {
                'diagram_type': selected_template.diagram_type,
                'description': selected_template.description,
            }
        except Diagram.DoesNotExist:
            messages.warning(request, 'Template not found.')

    if request.method == 'POST':
        from .forms import DiagramForm
        form = DiagramForm(request.POST, organization=org)
        if form.is_valid():
            diagram = form.save(commit=False)
            diagram.organization = org
            diagram.slug = _unique_slug(Diagram, org, diagram.title, _RESERVED_DIAGRAM_SLUGS, 'diagram')
            diagram.created_by = request.user
            diagram.last_modified_by = request.user
            # If from template, use template's XML; otherwise empty
            diagram.diagram_xml = template_xml if template_xml else ''
            diagram.is_template = False  # Ensure created diagrams are not templates
            diagram.save()
            form.save_m2m()
            messages.success(request, f"Diagram '{diagram.title}' created. You can now edit it.")
            return redirect('docs:diagram_edit', slug=diagram.slug)
    else:
        from .forms import DiagramForm
        form = DiagramForm(organization=org, initial=initial_data)

    return render(request, 'docs/diagram_form.html', {
        'form': form,
        'action': 'Create',
        'current_organization': org,
        'selected_template': selected_template,
    })


@login_required
@require_write
@_docs_flag('edit', record=True)
def diagram_edit(request, slug):
    """
    Edit diagram with draw.io editor.
    """
    from .models import Diagram
    
    org = get_request_organization(request)
    diagram = get_object_or_404(Diagram, slug=slug, organization=org)
    if not can_act_on_diagram(request.user, diagram, 'edit'):
        raise PermissionDenied("Your role does not include 'docs_edit' for this diagram.")

    return render(request, 'docs/diagram_editor.html', {
        'diagram': diagram,
        'current_organization': org,
    })


@login_required
@require_write
@_docs_flag('edit', record=True)
def diagram_save(request, pk):
    """
    AJAX endpoint to save diagram XML, PNG export, and metadata.
    """
    from django.http import JsonResponse
    from .models import Diagram, DiagramVersion
    from django.core.files.base import ContentFile
    import json
    import base64
    import logging

    logger = logging.getLogger('docs')

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=400)

    org = get_request_organization(request)
    diagram = get_object_or_404(Diagram, pk=pk, organization=org)
    if not can_act_on_diagram(request.user, diagram, 'edit'):
        return JsonResponse({'error': 'Not allowed'}, status=403)

    try:
        data = json.loads(request.body)
        diagram_xml = data.get('diagram_xml', '')
        png_export_b64 = data.get('png_export', '')

        if not diagram_xml:
            return JsonResponse({'error': 'No diagram data provided'}, status=400)

        # Create version snapshot before saving
        DiagramVersion.objects.create(
            diagram=diagram,
            version_number=diagram.version_number,
            diagram_xml=diagram.diagram_xml if diagram.diagram_xml else '',
            created_by=request.user,
            change_notes=data.get('change_notes', 'Auto-saved')
        )

        # Update diagram XML
        diagram.diagram_xml = diagram_xml
        diagram.last_modified_by = request.user
        diagram.version_number += 1

        # Process PNG export if provided
        if png_export_b64:
            try:
                logger.info(f'Processing PNG export for diagram {diagram.id}')
                # PNG data comes as base64 data URL: data:image/png;base64,iVBORw0KG...
                if png_export_b64.startswith('data:image/png;base64,'):
                    png_export_b64 = png_export_b64.split(',')[1]

                # Decode base64 to bytes
                png_bytes = base64.b64decode(png_export_b64)

                # Save PNG export
                filename = f"{diagram.slug}_v{diagram.version_number}.png"
                diagram.png_export.save(filename, ContentFile(png_bytes), save=False)
                logger.info(f'Saved PNG export: {filename} ({len(png_bytes)} bytes)')
            except Exception as e:
                logger.error(f'Error saving PNG export for diagram {diagram.id}: {e}')
                # Don't fail the whole save if PNG export fails

        diagram.save()

        return JsonResponse({
            'success': True,
            'version': diagram.version_number,
            'has_preview': bool(diagram.png_export)
        })

    except Exception as e:
        return JsonResponse({'error': public_error(e, f'Error saving diagram {pk}', log=logger)}, status=500)


@login_required
@require_write
@_docs_flag('delete', record=True)
def diagram_delete(request, slug):
    """
    Delete diagram.
    """
    from .models import Diagram
    
    org = get_request_organization(request)
    diagram = get_object_or_404(Diagram, slug=slug, organization=org)
    if not can_act_on_diagram(request.user, diagram, 'delete'):
        raise PermissionDenied("Your role does not include 'docs_delete' for this diagram.")

    if request.method == 'POST':
        title = diagram.title
        diagram.delete()
        messages.success(request, f"Diagram '{title}' deleted successfully.")
        return redirect('docs:diagram_list')

    # Get usage count (how many processes link to this diagram)
    from processes.models import Process
    linked_processes = Process.objects.filter(linked_diagram=diagram).count()

    return render(request, 'docs/diagram_confirm_delete.html', {
        'diagram': diagram,
        'linked_processes': linked_processes,
        'current_organization': org,
    })


# Diagram Template Views

@login_required
def diagram_template_list(request):
    """
    List all diagram templates (organization-specific + global templates).
    """
    from django.db.models import Q
    from .models import Diagram

    org = get_request_organization(request)

    # Show org-specific templates AND global templates
    templates = Diagram.objects.filter(
        Q(organization=org) | Q(organization=None, is_global=True),
        is_template=True
    ).order_by('title')

    return render(request, 'docs/diagram_template_list.html', {
        'templates': templates,
    })


@login_required
@require_write
@_docs_flag('create')
def diagram_template_create(request):
    """
    Create new diagram template.
    """
    from .models import Diagram
    from .forms import DiagramForm

    org = get_request_organization(request)

    if request.method == 'POST':
        form = DiagramForm(request.POST, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.organization = org
            template.slug = _unique_slug(Diagram, org, template.title, _RESERVED_DIAGRAM_SLUGS, 'diagram')
            template.created_by = request.user
            template.last_modified_by = request.user
            template.is_template = True  # Force as template
            template.is_published = True
            template.version = 1
            template.diagram_xml = ''  # Start with empty diagram
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' created successfully.")
            # Redirect to editor to create the template diagram
            return redirect('docs:diagram_edit', slug=template.slug)
    else:
        initial_data = {'is_template': True}
        form = DiagramForm(organization=org, initial=initial_data)

    return render(request, 'docs/diagram_template_form.html', {
        'form': form,
        'action': 'Create',
    })


@login_required
@require_write
@_docs_flag('edit')
def diagram_template_edit(request, pk):
    """
    Edit diagram template metadata (not the diagram itself).
    """
    from .models import Diagram
    from .forms import DiagramForm

    org = get_request_organization(request)
    template = get_object_or_404(Diagram, pk=pk, organization=org, is_template=True)

    if request.method == 'POST':
        form = DiagramForm(request.POST, instance=template, organization=org)
        if form.is_valid():
            template = form.save(commit=False)
            template.is_template = True  # Ensure it stays a template
            template.last_modified_by = request.user
            template.save()
            form.save_m2m()
            messages.success(request, f"Template '{template.title}' updated successfully.")
            return redirect('docs:diagram_template_list')
    else:
        form = DiagramForm(instance=template, organization=org)

    return render(request, 'docs/diagram_template_form.html', {
        'form': form,
        'template': template,
        'action': 'Edit',
    })


@login_required
@require_write
@_docs_flag('delete')
def diagram_template_delete(request, pk):
    """
    Delete diagram template.
    """
    from .models import Diagram

    org = get_request_organization(request)
    template = get_object_or_404(Diagram, pk=pk, organization=org, is_template=True)

    if request.method == 'POST':
        title = template.title
        template.delete()
        messages.success(request, f"Template '{title}' deleted successfully.")
        return redirect('docs:diagram_template_list')

    return render(request, 'docs/diagram_template_confirm_delete.html', {
        'template': template,
    })


# ============================================================================
# Document Category Management
# ============================================================================

def _resolve_category_scope(request):
    """Resolve whether this request operates on global or org-scoped categories.

    Returns ``(target_org, is_global)``. ``target_org`` is ``None`` for global
    scope. Superusers in global view (no current org) implicitly land in
    global scope; ``?global=1`` lets them switch from any org context.
    """
    org = get_request_organization(request)
    explicit_global = request.GET.get('global') == '1'
    if explicit_global or (org is None and request.user.is_superuser):
        return None, True
    return org, False


@login_required
@require_admin
def category_list(request):
    """
    List document categories — either for the current organization or for
    the global KB (when ``?global=1`` or a superuser is in global view).
    """
    from .models import DocumentCategory

    target_org, is_global = _resolve_category_scope(request)
    if is_global:
        categories = DocumentCategory.objects.filter(
            organization__isnull=True
        ).order_by('order', 'name')
    else:
        categories = DocumentCategory.objects.filter(
            organization=target_org
        ).order_by('order', 'name')

    return render(request, 'docs/category_list.html', {
        'categories': categories,
        'is_global': is_global,
        'request_org': target_org,
    })


@login_required
@require_admin
def category_create(request):
    """
    Create new document category — global or org-scoped depending on context.
    """
    from .models import DocumentCategory
    from .forms import DocumentCategoryForm

    target_org, is_global = _resolve_category_scope(request)
    if is_global:
        from psa.views import _check_kb_perm
        if not (request.user.is_superuser or _check_kb_perm(request.user, 'kb_manage_categories')):
            raise PermissionDenied

    if request.method == 'POST':
        form = DocumentCategoryForm(request.POST, organization=target_org)
        if form.is_valid():
            category = form.save(commit=False)
            category.organization = target_org  # may be None for global
            category.slug = _unique_slug(DocumentCategory, target_org, category.name, fallback='category')
            category.save()
            messages.success(request, f"Category '{category.name}' created successfully.")
            response = redirect('docs:category_list')
            if is_global:
                response['Location'] += '?global=1'
            return response
    else:
        form = DocumentCategoryForm(organization=target_org)

    return render(request, 'docs/category_form.html', {
        'form': form,
        'action': 'Create',
        'is_global': is_global,
    })


@login_required
@require_admin
def category_edit(request, pk):
    """
    Edit existing document category — superusers may also edit global ones.
    """
    from .models import DocumentCategory
    from .forms import DocumentCategoryForm

    target_org, is_global = _resolve_category_scope(request)
    if is_global:
        from psa.views import _check_kb_perm
        if not (request.user.is_superuser or _check_kb_perm(request.user, 'kb_manage_categories')):
            raise PermissionDenied
        category = get_object_or_404(DocumentCategory, pk=pk, organization__isnull=True)
    else:
        category = get_object_or_404(DocumentCategory, pk=pk, organization=target_org)

    if request.method == 'POST':
        form = DocumentCategoryForm(request.POST, instance=category, organization=target_org)
        if form.is_valid():
            form.save()
            messages.success(request, f"Category '{category.name}' updated successfully.")
            response = redirect('docs:category_list')
            if is_global:
                response['Location'] += '?global=1'
            return response
    else:
        form = DocumentCategoryForm(instance=category, organization=target_org)

    return render(request, 'docs/category_form.html', {
        'form': form,
        'category': category,
        'action': 'Edit',
        'is_global': is_global,
    })


@login_required
@require_admin
def category_delete(request, pk):
    """
    Delete document category — superusers may also delete global ones.
    """
    from .models import DocumentCategory

    target_org, is_global = _resolve_category_scope(request)
    if is_global:
        from psa.views import _check_kb_perm
        if not (request.user.is_superuser or _check_kb_perm(request.user, 'kb_manage_categories')):
            raise PermissionDenied
        category = get_object_or_404(DocumentCategory, pk=pk, organization__isnull=True)
    else:
        category = get_object_or_404(DocumentCategory, pk=pk, organization=target_org)

    # Check if category is in use
    doc_count = category.documents.count()

    if request.method == 'POST':
        name = category.name
        category.delete()
        messages.success(request, f"Category '{name}' deleted successfully.")
        url = redirect('docs:category_list')
        if is_global:
            url['Location'] += '?global=1'
        return url

    return render(request, 'docs/category_confirm_delete.html', {
        'category': category,
        'doc_count': doc_count,
        'is_global': is_global,
    })


# AI Documentation Features

@login_required
def ai_assistant(request):
    """
    AI Documentation Assistant - Generate documentation from prompts with templates.
    """
    from .services.ai_documentation_generator import DOCUMENTATION_TEMPLATES
    # Both the master switch and a configured provider, same as every other
    # AI surface — this page used to ask only about the provider.
    ai_ok, ai_message = _docs_ai_ready()
    if not ai_ok:
        messages.error(request, ai_message)
        return redirect('docs:document_list')
    provider_name = ai_message
    has_ai = True

    return render(request, 'docs/ai_assistant.html', {
        'templates': DOCUMENTATION_TEMPLATES,
        'has_ai': has_ai,
        'provider_name': provider_name,
    })


@login_required
@require_ai_enabled_json
@require_http_methods(['POST'])
def ai_generate(request):
    """
    Generate documentation using AI.

    The master switch is enforced by the decorator: before v3.17.569 this
    endpoint checked only that a provider was configured, so turning AI off
    in Settings left it generating (and spending) as before.
    """
    from .services.ai_documentation_generator import AIDocumentationGenerator
    from .services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.'
        }, status=400)

    try:
        data = json.loads(request.body)
        prompt = data.get('prompt', '')
        template_type = data.get('template_type')
        context = data.get('context')
        output_format = data.get('output_format', 'markdown')  # 'markdown' or 'html'

        if not prompt:
            return JsonResponse({
                'success': False,
                'error': 'Prompt is required'
            }, status=400)

        generator = AIDocumentationGenerator(organization=get_request_organization(request))
        result = generator.generate_documentation(prompt, template_type, context, output_format)

        return JsonResponse(result)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


@login_required
@require_ai_enabled_json
@require_http_methods(['POST'])
def ai_enhance(request):
    """
    Enhance existing documentation using AI.
    """
    from .services.ai_documentation_generator import AIDocumentationGenerator
    from .services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.'
        }, status=400)

    try:
        data = json.loads(request.body)
        title = data.get('title', '')
        content = data.get('content', '')
        enhancement_type = data.get('enhancement_type', 'grammar')
        output_format = data.get('output_format', 'markdown')  # 'markdown' or 'html'
        custom_prompt = data.get('custom_prompt', '').strip()

        if not content:
            return JsonResponse({
                'success': False,
                'error': 'Content is required'
            }, status=400)

        if enhancement_type == 'custom' and not custom_prompt:
            return JsonResponse({
                'success': False,
                'error': 'Please enter a custom prompt.'
            }, status=400)

        generator = AIDocumentationGenerator(organization=get_request_organization(request))
        result = generator.enhance_documentation(title, content, enhancement_type, output_format, custom_prompt)

        return JsonResponse(result)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


@login_required
@require_ai_enabled_json
@require_http_methods(['POST'])
def ai_validate(request):
    """
    Validate documentation quality using AI.
    """
    from .services.ai_documentation_generator import AIDocumentationGenerator
    from .services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.'
        }, status=400)

    try:
        data = json.loads(request.body)
        content = data.get('content', '')

        if not content:
            return JsonResponse({
                'success': False,
                'error': 'Content is required'
            }, status=400)

        generator = AIDocumentationGenerator(organization=get_request_organization(request))
        result = generator.validate_documentation(content)

        return JsonResponse(result)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


@login_required
@require_http_methods(['GET'])
def api_get_template(request, template_id):
    """
    API endpoint to fetch template data for auto-loading.
    Returns template content as JSON.
    """
    org = get_request_organization(request)

    try:
        # Org templates of the selected customer and the global templates this
        # requester may use (117.49: customer users only those shared with them).
        template = Document.objects.filter(_template_reach_q(request, org)).distinct().get(
            id=template_id,
            is_template=True
        )

        return JsonResponse({
            'success': True,
            'title': template.title,
            'body': template.body,
            'content_type': template.content_type,
        })

    except Document.DoesNotExist:
        return JsonResponse({
            'success': False,
            'error': 'Template not found'
        }, status=404)
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


# ---------------------------------------------------------------------------
# Phase 22 v1 (v3.17.245) — KB review queue + mark-reviewed
# ---------------------------------------------------------------------------

@login_required
def kb_review_queue(request):
    """
    List articles whose review is overdue or coming due, scoped to the
    requesting user's owned articles by default. Staff/superuser can
    flip a `?scope=all` toggle to see everyone's overdue articles.
    """
    is_staff = getattr(request, 'is_staff_user', False) or request.user.is_superuser
    scope = request.GET.get('scope') or ('all' if is_staff else 'mine')

    qs = Document.objects.published().filter(
        review_interval_days__gt=0, is_template=False,
    ).select_related('owner', 'organization')

    if scope == 'mine' or not is_staff:
        qs = qs.filter(owner=request.user)
        scope = 'mine'  # force scope label when non-staff
    else:
        qs = _staff_docs_in_reach(qs, request.user)

    overdue = []
    due_soon = []
    for d in qs:
        status = d.review_status
        if status == 'overdue':
            overdue.append(d)
        elif status == 'due_soon':
            due_soon.append(d)

    return render(request, 'docs/kb_review_queue.html', {
        'scope': scope,
        'is_staff': is_staff,
        'overdue': overdue,
        'due_soon': due_soon,
    })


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


@login_required
def kb_mark_reviewed(request, slug):
    """POST: mark this article reviewed (resets the review timer)."""
    if request.method != 'POST':
        return redirect('docs:document_detail', slug=slug)
    article = _document_for_action(request, slug)
    if article.owner_id != request.user.id and not can_edit(request.user, article):
        messages.error(request, 'Only the article owner or an editor can mark it reviewed.')
        return _detail_redirect(article)
    article.mark_reviewed(user=request.user)
    messages.success(request, f'Marked "{article.title}" as reviewed.')
    return _detail_redirect(article)


@login_required
def kb_approval_queue(request):
    """
    Phase 22 v2 (v3.17.250): documents submitted for review (is_draft=True).
    Everyone who can see a document's organization sees it here; the
    approve / reject buttons appear only for users who may publish it
    (docs_publish on its organization, kb_publish_articles for global KB).
    """
    from accounts.permission_utils import filter_by_org_perm
    is_staff = _is_staff_request(request)
    qs = Document.objects.filter(is_draft=True, is_archived=False).select_related(
        'owner', 'organization')
    if not is_staff:
        qs = filter_by_org_perm(qs.filter(is_global=False), request.user, 'docs_view')
    else:
        qs = _staff_docs_in_reach(qs, request.user)
    drafts = list(qs.order_by('-updated_at')[:500])
    for d in drafts:
        d.user_can_publish = can_publish(request.user, d)
    return render(request, 'docs/kb_approval_queue.html', {
        'drafts': drafts,
        'is_staff': is_staff,
    })


@login_required
@require_http_methods(['POST'])
def kb_approve(request, slug):
    """Approve a document under review — it goes live. Needs docs_publish on
    the document's organization (kb_publish_articles for global KB)."""
    article = _document_for_action(request, slug)
    if not can_publish(request.user, article):
        messages.error(request, 'You do not have permission to publish this document.')
        return _detail_redirect(article)
    article.is_draft = False
    article.is_published = True
    article.last_modified_by = request.user
    article.save(update_fields=['is_draft', 'is_published', 'updated_at',
                                 'last_modified_by', 'published_at'])
    _audit_document(request, article, f'Approved and published "{article.title}"')
    messages.success(request, f'Approved & published "{article.title}".')
    return redirect('docs:kb_approval_queue')


@login_required
@require_http_methods(['POST'])
def kb_reject(request, slug):
    """Reject a document under review — it stays unpublished and in the
    queue (unchanged v3.17.250 behaviour), with the optional note appended so
    the author has the feedback inline."""
    article = _document_for_action(request, slug)
    if not can_publish(request.user, article):
        messages.error(request, 'You do not have permission to review this document.')
        return _detail_redirect(article)
    note = (request.POST.get('note') or '').strip()[:1000]
    if note:
        from django.utils import timezone as _tz
        stamp = _tz.now().strftime('%Y-%m-%d %H:%M')
        marker = f'\n\n---\n[Rejected by {request.user.username} @ {stamp}]\n{note}\n'
        article.body = (article.body or '') + marker
    article.is_draft = True
    article.is_published = False
    article.last_modified_by = request.user
    article.save(update_fields=['body', 'is_draft', 'is_published',
                                 'updated_at', 'last_modified_by'])
    _audit_document(request, article, f'Rejected "{article.title}"',
                    extra={'note': note} if note else None)
    messages.success(request, f'Rejected "{article.title}". Author can revise + re-submit.')
    return redirect('docs:kb_approval_queue')


@login_required
@require_http_methods(['POST'])
def kb_submit_for_review(request, slug):
    """The owner or an editor submits a draft for approval (is_draft=True);
    it then shows in the approval queue."""
    article = _document_for_action(request, slug)
    if article.owner_id != request.user.id and not can_edit(request.user, article):
        messages.error(request, 'Only the owner or an editor can submit for review.')
        return _detail_redirect(article)
    article.is_draft = True
    article.is_published = False
    article.save(update_fields=['is_draft', 'is_published', 'updated_at'])
    _audit_document(request, article, f'Submitted "{article.title}" for review')
    messages.success(request, f'"{article.title}" submitted for review.')
    return _detail_redirect(article)


# ---------------------------------------------------------------------------
# Version history: list, view, diff, restore.
# ---------------------------------------------------------------------------

def _diff_lines(old_text, new_text, old_label, new_label):
    """Unified diff as (css_class, text) rows. Plain text only — the template
    autoescapes every row, so document HTML can never execute here."""
    import difflib
    rows = []
    diff = difflib.unified_diff(
        (old_text or '').splitlines(), (new_text or '').splitlines(),
        fromfile=old_label, tofile=new_label, lineterm='', n=3)
    for line in diff:
        if line.startswith('+++') or line.startswith('---'):
            kind = 'meta'
        elif line.startswith('@@'):
            kind = 'hunk'
        elif line.startswith('+'):
            kind = 'add'
        elif line.startswith('-'):
            kind = 'del'
        else:
            kind = 'ctx'
        rows.append((kind, line))
    return rows


def _rendered(title, body, content_type):
    """Sanitized HTML for a snapshot, via the same bleach rules as the live
    document."""
    return Document(title=title, body=body or '', content_type=content_type).render_content()


@login_required
def document_versions(request, pk):
    from django.core.paginator import Paginator
    document = _get_accessible_document(request, pk)
    _require_full_source(request, document)
    page = Paginator(document.versions.select_related('created_by'), 50).get_page(
        request.GET.get('page'))
    return render(request, 'docs/document_versions.html', {
        'document': document,
        'page': page,
        'can_edit_doc': can_edit(request.user, document),
    })


@login_required
def document_version_detail(request, pk, number):
    document = _get_accessible_document(request, pk)
    _require_full_source(request, document)
    version = get_object_or_404(document.versions.select_related('created_by'),
                                version_number=number)
    return render(request, 'docs/document_version_detail.html', {
        'document': document,
        'version': version,
        'rendered_body': _rendered(version.title, version.body, version.content_type),
        'can_edit_doc': can_edit(request.user, document),
    })


@login_required
def document_version_diff(request, pk, number):
    """Diff a version against the current document (default) or against
    another version (`?against=<number>`)."""
    document = _get_accessible_document(request, pk)
    _require_full_source(request, document)
    version = get_object_or_404(document.versions, version_number=number)
    against = (request.GET.get('against') or 'current').strip()
    if against != 'current' and against.isdigit():
        other = get_object_or_404(document.versions, version_number=int(against))
        new_title, new_body, new_label = other.title, other.body, f'v{other.version_number}'
    else:
        against = 'current'
        new_title, new_body, new_label = document.title, document.body, 'current'
    old_label = f'v{version.version_number}'
    return render(request, 'docs/document_version_diff.html', {
        'document': document,
        'version': version,
        'against': against,
        'new_label': new_label,
        'title_changed': version.title != new_title,
        'old_title': version.title,
        'new_title': new_title,
        'rows': _diff_lines(version.body, new_body, old_label, new_label),
        'other_versions': document.versions.exclude(pk=version.pk).values_list(
            'version_number', flat=True)[:200],
        'can_edit_doc': can_edit(request.user, document),
    })


@login_required
@require_http_methods(['POST'])
def document_version_restore(request, pk, number):
    """Restore a version's title/body as the current content. Saving snapshots
    the content being replaced, so the restore is itself undoable. Needs
    docs_edit (kb_edit_articles for global KB); publish rules apply as for
    any edit."""
    document = _get_accessible_document(request, pk)
    _require_full_source(request, document)
    if not can_edit(request.user, document):
        raise PermissionDenied("Your role does not include the 'docs_edit' permission for this customer.")
    version = get_object_or_404(document.versions, version_number=number)
    was_live = document.is_live
    document.title = version.title
    document.body = version.body
    if version.content_type:
        document.content_type = version.content_type
    document.last_modified_by = request.user
    note = apply_publish_rules(document, request.user, requested_publish=None,
                               was_live=was_live)
    document.save()
    _audit_document(request, document,
                    f'Restored "{document.title}" to version {version.version_number}',
                    extra={'restored_version': version.version_number})
    messages.success(request, f'Restored version {version.version_number}. '
                              'The replaced content was kept as a new version.')
    if note:
        messages.info(request, note)
    return _detail_redirect(document)


# ---------------------------------------------------------------------------
# Archive + drafts lists.
# ---------------------------------------------------------------------------

def _state_list_queryset(request):
    """Org documents in scope for the archive/drafts lists, plus global KB
    articles for MSP staff."""
    from django.db.models import Q
    org = get_request_organization(request)
    staff = _is_staff_request(request)
    if org is None:
        if not (staff or request.user.is_superuser):
            return Document.objects.none(), org
        qs = Document.objects.all()
    else:
        qs = Document.objects.filter(
            Q(pk__in=Document.objects.for_organization(org).filter(is_global=False).values('pk'))
            | (Q(is_global=True) if staff else Q(pk__in=[])))
    qs = visible_documents(qs, request.user)
    return qs.filter(is_template=False).select_related('organization', 'owner'), org


@login_required
def document_archived_list(request):
    qs, org = _state_list_queryset(request)
    documents = list(qs.filter(is_archived=True).order_by('-updated_at')[:500])
    for d in documents:
        d.user_can_edit = can_edit(request.user, d)
    return render(request, 'docs/document_state_list.html', {
        'documents': documents,
        'org': org,
        'mode': 'archived',
    })


@login_required
def document_drafts_list(request):
    qs, org = _state_list_queryset(request)
    documents = list(qs.drafts().order_by('-updated_at')[:500])
    for d in documents:
        d.user_can_edit = can_edit(request.user, d)
    return render(request, 'docs/document_state_list.html', {
        'documents': documents,
        'org': org,
        'mode': 'drafts',
    })


@login_required
@require_http_methods(['POST'])
def document_unarchive(request, pk):
    document = _get_accessible_document(request, pk)
    if not can_edit(request.user, document):
        raise PermissionDenied("Your role does not include the 'docs_edit' permission for this customer.")
    if document.is_archived:
        document.is_archived = False
        document.last_modified_by = request.user
        document.save(update_fields=['is_archived', 'last_modified_by', 'updated_at'])
        _audit_document(request, document, f'Restored "{document.title}" from the archive')
        messages.success(request, f'"{document.title}" restored from the archive.')
    from core.safe_redirect import safe_post_next
    return redirect(safe_post_next(request, 'docs:document_archived_list'))


# ---------------------------------------------------------------------------
# Template lineage: which documents came from a template, which are behind.
# ---------------------------------------------------------------------------

def _viewable_templates(request):
    from django.db.models import Q
    org = get_request_organization(request)
    qs = Document.objects.filter(is_template=True)
    if _is_staff_request(request) or request.user.is_superuser:
        if org is None:
            return qs
        return qs.filter(Q(organization=org) | Q(is_global=True) | Q(organization=None))
    if org is None:
        return qs.none()
    return qs.filter(Q(organization=org) | Q(is_global=True) | Q(organization=None))


def _derived_documents(request, template):
    """Documents created from `template` that this user may see."""
    from django.db.models import Q
    org = get_request_organization(request)
    qs = template.derived_documents.filter(is_template=False).select_related(
        'organization', 'owner')
    if _is_staff_request(request) or request.user.is_superuser:
        if org is None:
            return qs
        return qs.filter(Q(pk__in=Document.objects.for_organization(org).values('pk'))
                         | Q(is_global=True))
    if org is None:
        return qs.none()
    return qs.filter(pk__in=Document.objects.for_organization(org).filter(
        is_global=False).values('pk'))


@login_required
def template_documents(request, pk):
    """Documents created from this template, flagging the ones whose content
    predates the template's current version. Informational only: nothing
    here changes a client document."""
    template = get_object_or_404(_viewable_templates(request), pk=pk)
    current = template.template_version or 1
    rows = []
    for d in _derived_documents(request, template).order_by('organization__name', 'title'):
        baseline = d.template_baseline_version
        rows.append({
            'doc': d,
            'baseline': baseline,
            'behind': (baseline or 0) < current,
            'can_edit': can_edit(request.user, d),
        })
    return render(request, 'docs/template_documents.html', {
        'template': template,
        'current_version': current,
        'rows': rows,
        'behind_count': sum(1 for r in rows if r['behind']),
    })


@login_required
def template_document_diff(request, pk, doc_pk):
    """What changed in the template since the version this document is based
    on. Shows the template's changes, not the document's."""
    template = get_object_or_404(_viewable_templates(request), pk=pk)
    document = get_object_or_404(_derived_documents(request, template), pk=doc_pk)
    current = template.template_version or 1
    baseline = document.template_baseline_version
    base_content = template.template_body_at(baseline) if baseline else None
    rows = []
    if base_content is not None:
        rows = _diff_lines(base_content[1], template.body,
                           f'template v{baseline}', f'template v{current}')
    return render(request, 'docs/template_document_diff.html', {
        'template': template,
        'document': document,
        'current_version': current,
        'baseline': baseline,
        'base_missing': base_content is None,
        'title_changed': base_content is not None and base_content[0] != template.title,
        'old_title': base_content[0] if base_content else '',
        'rows': rows,
        'can_edit': can_edit(request.user, document),
    })


@login_required
@require_http_methods(['POST'])
def template_document_mark_reviewed(request, pk, doc_pk):
    """Record that this document was checked against the template's current
    version. Does not touch the document's content."""
    template = get_object_or_404(_viewable_templates(request), pk=pk)
    document = get_object_or_404(_derived_documents(request, template), pk=doc_pk)
    if not can_edit(request.user, document):
        raise PermissionDenied("Your role does not include the 'docs_edit' permission for this customer.")
    current = template.template_version or 1
    # .update(): marking reviewed must not create a version snapshot.
    Document.objects.filter(pk=document.pk).update(template_reviewed_version=current)
    _audit_document(request, document,
                    f'Marked "{document.title}" reviewed against template '
                    f'"{template.title}" v{current}')
    messages.success(request, f'"{document.title}" marked as reviewed against v{current}.')
    return redirect('docs:template_documents', pk=template.pk)


# ---------------------------------------------------------------------------
# KB analytics (MSP staff).
# ---------------------------------------------------------------------------

@login_required
def kb_analytics(request):
    """Most viewed, never viewed, past review date, and top zero-result
    searches. MSP staff only."""
    from datetime import timedelta
    from django.db.models import Count, F, Max, Q
    from django.utils import timezone

    if not (_is_staff_request(request) or request.user.is_superuser):
        raise PermissionDenied('KB analytics is available to MSP staff only.')

    org = get_request_organization(request)
    base = Document.objects.published().filter(is_template=False)
    if org is not None:
        base = base.filter(Q(pk__in=Document.objects.for_organization(org).values('pk'),
                             is_global=False) | Q(is_global=True))
    base = base.select_related('organization', 'owner')

    most_viewed = list(base.annotate(
        total_views=F('staff_view_count') + F('portal_view_count'),
    ).filter(total_views__gt=0).order_by('-total_views', 'title')[:20])

    never_qs = base.filter(staff_view_count=0, portal_view_count=0)
    never_viewed_count = never_qs.count()
    never_viewed = list(never_qs.order_by('created_at')[:50])

    # Least viewed: read at least once, fewest opens first (never-viewed has
    # its own list). Portal lists cover customer-visible articles only.
    least_viewed = list(base.annotate(
        total_views=F('staff_view_count') + F('portal_view_count'),
    ).filter(total_views__gt=0).order_by('total_views', 'last_viewed_at', 'title')[:20])
    portal_base = base.filter(is_client_visible=True)
    portal_most = list(portal_base.filter(portal_view_count__gt=0)
                       .order_by('-portal_view_count', 'title')[:10])
    portal_least = list(portal_base.order_by('portal_view_count', 'title')[:10])
    portal_count = portal_base.count()

    # Dead links (kb_link_check scheduler task; internal half re-runnable here).
    from .kb_link_models import KBDeadLink, KBExternalLink
    if request.method == 'POST' and request.POST.get('action') == 'recheck_internal':
        from .services import link_check
        counts = link_check.run(check_external=False)
        messages.success(request, f'Checked {counts["documents"]} articles: {counts["internal_dead"]} '
                                  f'dead internal links. External links are checked by the scheduler.')
        return redirect('docs:kb_analytics')
    dead_qs = KBDeadLink.objects.filter(document__in=base).select_related('document', 'document__organization')
    dead_links = list(dead_qs.order_by('kind', 'document__title')[:200])
    dead_count = dead_qs.count()
    from core.models import ScheduledTask
    last_link_check = (ScheduledTask.objects.filter(task_type='kb_link_check')
                       .values_list('last_run_at', flat=True).first()
                       or KBDeadLink.objects.aggregate(m=Max('last_seen_at'))['m'])
    last_external_check = KBExternalLink.objects.aggregate(m=Max('last_checked_at'))['m']

    now = timezone.now()
    stale = []
    for d in base.filter(review_interval_days__gt=0).only(
            'id', 'title', 'slug', 'is_global', 'organization', 'owner',
            'review_interval_days', 'last_reviewed_at', 'published_at', 'created_at'):
        due = d.next_review_due
        if due is not None and due <= now:
            stale.append((due, d))
    stale.sort(key=lambda pair: pair[0])
    stale_count = len(stale)
    stale = [{'doc': d, 'due': due, 'days_overdue': (now - due).days}
             for due, d in stale[:50]]

    since = now - timedelta(days=SearchQueryLog.RETENTION_DAYS)
    source = request.GET.get('source') or ''
    zq = SearchQueryLog.objects.filter(created_at__gte=since, result_count=0)
    if source in dict(SearchQueryLog.SOURCES):
        zq = zq.filter(source=source)
    else:
        source = ''
    zero_queries = list(zq.values('query').annotate(
        n=Count('id'), last=Max('created_at')).order_by('-n', '-last')[:25])

    return render(request, 'docs/kb_analytics.html', {
        'org': org,
        'most_viewed': most_viewed,
        'never_viewed': never_viewed,
        'never_viewed_count': never_viewed_count,
        'least_viewed': least_viewed,
        'portal_most': portal_most,
        'portal_least': portal_least,
        'portal_count': portal_count,
        'dead_links': dead_links,
        'dead_count': dead_count,
        'last_link_check': last_link_check,
        'last_external_check': last_external_check,
        'stale': stale,
        'stale_count': stale_count,
        'zero_queries': zero_queries,
        'sources': SearchQueryLog.SOURCES,
        'source': source,
        'retention_days': SearchQueryLog.RETENTION_DAYS,
    })


# ---------------------------------------------------------------------------
# Issue #144 — document export (Markdown / print-ready HTML / DOCX / PDF).
# ---------------------------------------------------------------------------

# Most documents render in well under a second; 250 keeps the worst-case
# archive comfortably inside a request while still covering a whole client.
BULK_EXPORT_LIMIT = 250


def _export_response(payload, filename, content_type, *, inline=False):
    """Wrap exported bytes in a download (or inline) HttpResponse."""
    from django.http import HttpResponse

    response = HttpResponse(payload, content_type=content_type)
    disposition = 'inline' if inline else 'attachment'
    response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
    response['Content-Length'] = str(len(payload))
    # Exports carry client-confidential documentation — never let a shared
    # proxy hold on to one.
    response['Cache-Control'] = 'private, no-store'
    return response


def _resolve_document_for_export(request, slug):
    """Same org-scoping rules as `document_detail`, reused by the exporters."""
    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)
    if in_global_view:
        document = _any_org_document(slug)
    else:
        document = get_org_object_or_404(Document, org, slug=slug)
    return _require_live_or_editor(request, document)


@login_required
@audited_export('document_export', object_type='docs.Document')
def document_export(request, slug, fmt):
    """
    Export a single Knowledge Base document.

    Issue #144: the outbound half of the DOCX/PDF import added in #140 —
    "client departing needs documentation and you should treat outbound as
    good as inbound". `?inline=1` renders the print-ready HTML in the browser
    instead of downloading it, which is what the Print button uses.
    """
    from django.http import Http404
    from .services.document_export import export_document

    try:
        document = _resolve_document_for_export(request, slug)
    except AmbiguousDocument as many:
        return _document_chooser(request, many.matches)

    # An uploaded blob (PDF/DOCX/image) has no body to re-render — hand the
    # original file back rather than exporting an empty shell.
    _require_customer_visible(request, document)
    if document.content_type == 'file' and document.file:
        return redirect(document.file.url)

    # Customer users always get the customer copy of an MSP-written article
    # (internal-only blocks removed), whatever `?audience=` says.
    if not may_see_full_source(request.user, document):
        from .services.document_export import customer_copy
        document = customer_copy(document)
    document = _customer_copy_or_404(request, document) if _wants_customer_copy(request) else document
    try:
        payload, filename, content_type = export_document(document, fmt)
    except ValueError:
        raise Http404(f'Unknown export format: {fmt}')

    inline = fmt == 'html' and request.GET.get('inline') == '1'
    return _export_response(payload, filename, content_type, inline=inline)


def _wants_customer_copy(request) -> bool:
    return request.GET.get('audience') == 'customer'


def _customer_copy_or_404(request, document):
    """`?audience=customer`: export what the customer sees — only for
    articles visible in the portal, with internal-only blocks removed."""
    from django.http import Http404
    from .services.document_export import customer_copy
    if not _wants_customer_copy(request):
        return document
    if not document.is_client_visible:
        raise Http404('This article is internal; it has no customer copy.')
    return customer_copy(document)


@login_required
@require_staff_user
@audited_export('document_export', object_type='docs.Document')
def global_kb_export(request, slug, fmt):
    """Export a global KB article (staff only — mirrors `global_kb_detail`)."""
    from django.http import Http404
    from .services.document_export import export_document

    document = get_object_or_404(Document, slug=slug, is_global=True)
    _customer_copy_or_404(request, document)
    try:
        payload, filename, content_type = export_document(document, fmt)
    except ValueError:
        raise Http404(f'Unknown export format: {fmt}')

    inline = fmt == 'html' and request.GET.get('inline') == '1'
    return _export_response(payload, filename, content_type, inline=inline)


@login_required
@audited_export('document_export_bulk', object_type='docs.Document')
def document_export_bulk(request, fmt):
    """
    Export every document matching the current Knowledge Base filters as one
    ZIP archive, with an `index.md` table of contents.

    Issue #144's real use case is a departing client: one archive, all their
    documentation, readable without the app. Honours the same category / tag /
    search filters as `document_list`, so "export what I'm looking at" does
    what it says.
    """
    from django.http import Http404
    from django.utils.text import slugify as _slugify
    from .services.document_export import EXPORT_FORMATS, export_archive

    if fmt not in EXPORT_FORMATS:
        raise Http404(f'Unknown export format: {fmt}')

    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)

    documents = Document.objects.published().filter(
        is_global=False, is_template=False,
    )
    customer = _wants_customer_copy(request)
    from .permissions import is_customer_user
    if is_customer_user(request.user):
        # Customer users: only what they may read, and internal-only blocks
        # removed. (Customer-authored documents carry no internal blocks of
        # the provider's; stripping them is harmless.)
        documents = visible_documents(documents, request.user)
        customer = True
    elif customer:
        # Customer copies: only portal-visible articles, internal blocks removed.
        documents = documents.filter(is_client_visible=True)
    if not in_global_view:
        # Same scope as `document_list`, whose filters this endpoint honours.
        # A departing parent company's archive silently omitted every
        # subsidiary document the list page had just shown them.
        from core.utils import descendant_org_ids
        documents = documents.filter(
            organization_id__in=descendant_org_ids(org))

    category_id = request.GET.get('category')
    if category_id:
        documents = documents.filter(category_id=category_id)
    tag_id = request.GET.get('tag')
    if tag_id:
        documents = documents.filter(tags__id=tag_id)
    query = request.GET.get('q', '').strip()
    if query:
        # A customer copy matches only the text it will contain.
        from .kb_visibility import text_search_q
        documents = documents.filter(text_search_q(documents, query, customer_copy=customer))

    documents = documents.select_related('organization', 'category').prefetch_related(
        'tags').order_by('title').distinct()

    if not documents.exists():
        messages.warning(request, 'Nothing to export — no documents match the current filters.')
        return redirect('docs:document_list')

    # Rendering a PDF per document is the expensive path; cap the batch so a
    # 2,000-article KB can't run the gunicorn worker past its timeout (cf.
    # issue #138). Filters are right there on the list page for slicing it up.
    total = documents.count()
    if total > BULK_EXPORT_LIMIT:
        messages.warning(
            request,
            f'That would export {total} documents — the limit is '
            f'{BULK_EXPORT_LIMIT} per archive. Narrow it with the category, '
            f'tag or search filters and export in batches.')
        return redirect('docs:document_list')

    archive_title = f'{org.name} documentation' if org else 'Knowledge Base documentation'
    payload = export_archive(documents, fmt, archive_title=archive_title, customer=customer)
    stem = _slugify(archive_title) or 'documentation'
    filename = f'{stem}-{fmt}.zip'
    return _export_response(payload, filename, 'application/zip')


# ---------------------------------------------------------------------------
# v3.17.711: KB audience in bulk, and customer groups
# ---------------------------------------------------------------------------

@login_required
@require_staff_user
@require_http_methods(["POST"])
def global_kb_bulk_audience(request):
    """Selected KB articles -> every customer, exactly the picked customers and
    groups, those added to who already has them, or moved out of the global KB
    into one customer's documentation. Needs global KB edit + publish rights."""
    from core.models import Organization
    from core.safe_redirect import safe_post_next
    from django.urls import reverse
    from .models import CustomerGroup
    back = safe_post_next(request, reverse('docs:global_kb_list'))
    if not _can_make_global(request.user):
        raise PermissionDenied("You need global KB edit and publish rights to change who sees articles.")
    action = request.POST.get('audience_action')
    if action not in ('all', 'selected', 'add', 'move'):
        messages.error(request, 'Choose what to do with the selected articles.')
        return redirect(back)
    raw = request.POST.getlist('article_ids') or request.POST.getlist('ids')
    ids = [int(i) for i in raw if str(i).isdigit()]
    docs = list(Document.objects.filter(pk__in=ids, is_global=True, is_template=False))
    if not docs:
        messages.warning(request, 'Select at least one KB article.')
        return redirect(back)
    orgs = list(Organization.objects.filter(
        pk__in=[i for i in request.POST.getlist('share_orgs') if str(i).isdigit()]))
    groups = list(CustomerGroup.objects.filter(
        pk__in=[i for i in request.POST.getlist('share_groups') if str(i).isdigit()]))

    if action in ('selected', 'add') and not (orgs or groups):
        messages.error(request, 'Pick at least one customer or customer group.')
        return redirect(back)
    target = None
    if action == 'move':
        target = Organization.objects.filter(pk=request.POST.get('move_org') or 0).first() \
            if str(request.POST.get('move_org') or '').isdigit() else None
        if target is None:
            messages.error(request, 'Pick the customer to move the articles to.')
            return redirect(back)

    for doc in docs:
        if action == 'all':
            doc.audience = 'all'
            doc.save(update_fields=['audience', 'updated_at'])
            doc.shared_with.clear()
            doc.shared_with_groups.clear()
        elif action == 'selected':
            doc.audience = 'selected'
            doc.save(update_fields=['audience', 'updated_at'])
            doc.shared_with.set(orgs)
            doc.shared_with_groups.set(groups)
        elif action == 'add':
            # An article already for every customer already reaches them.
            if doc.audience == 'selected':
                doc.shared_with.add(*orgs)
                doc.shared_with_groups.add(*groups)
        else:  # move out of the global KB
            max_len = Document._meta.get_field('slug').max_length
            base = (doc.slug or slugify(doc.title) or 'article')[:max_len - 6]
            slug, n = base, 2
            while Document.objects.exclude(pk=doc.pk).filter(organization=target, slug=slug).exists():
                slug, n = f'{base}-{n}', n + 1
            doc.slug, doc.is_global, doc.organization, doc.audience = slug, False, target, 'all'
            if doc.category_id and doc.category.organization_id not in (None, target.pk):
                doc.category = None
            doc.save()
            doc.shared_with.clear()
            doc.shared_with_groups.clear()
            doc.tags.remove(*doc.tags.exclude(organization=target))

    who = (', '.join([o.name for o in orgs] + [f'group {g.name}' for g in groups]))[:400]
    text = {'all': 'now shared with every customer',
            'selected': f'now shared only with {who}',
            'add': f'also shared with {who} (articles already for every customer unchanged)',
            'move': f'moved out of the global KB to {target.name if target else ""}'}[action]
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(
        user=request.user, action='update', organization=None,
        object_type='docs.Document', object_id=None,
        object_repr=f'{len(docs)} KB article(s)',
        description=f'{len(docs)} KB article(s) {text}'[:1000],
        ip_address=get_client_ip(request), path=request.path[:500],
        extra_data={'action': action, 'article_ids': [d.pk for d in docs],
                    'orgs': [o.pk for o in orgs], 'groups': [g.pk for g in groups],
                    'move_to': target.pk if target else None},
    )
    messages.success(request, f'{len(docs)} article(s) {text}.')
    return redirect(back)


def _require_group_admin(request):
    """Customer groups span customers (they decide which customers' portals
    receive shared KB articles, and the form lists every customer): KB edit
    rights over every customer (117.49: a technician limited to some
    customers could list and regroup every customer)."""
    from psa.views import _check_kb_perm
    from accounts.permission_utils import orgs_with_perm
    if not _check_kb_perm(request.user, 'kb_edit_articles'):
        raise PermissionDenied("You need KB edit rights to manage customer groups.")
    if not request.user.is_superuser and orgs_with_perm(request.user, 'kb_edit_articles') is not None:
        raise PermissionDenied("Customer groups need KB edit rights for every customer.")


@login_required
@require_staff_user
def customer_group_list(request):
    from .models import CustomerGroup
    _require_group_admin(request)
    groups = CustomerGroup.objects.prefetch_related('organizations').order_by('name')
    from django.db.models import Count
    groups = groups.annotate(article_count=Count('kb_articles', distinct=True))
    return render(request, 'docs/customer_group_list.html', {'groups': groups})


@login_required
@require_staff_user
def customer_group_edit(request, pk=None):
    from core.models import Organization
    from .models import CustomerGroup
    from .forms import CustomerGroupForm
    _require_group_admin(request)
    group = get_object_or_404(CustomerGroup, pk=pk) if pk else None
    if request.method == 'POST':
        form = CustomerGroupForm(request.POST, instance=group)
        if form.is_valid():
            group = form.save()
            messages.success(request, f"Customer group '{group.name}' saved.")
            return redirect('docs:customer_group_list')
    else:
        form = CustomerGroupForm(instance=group)
    form.fields['organizations'].queryset = Organization.objects.filter(is_active=True).order_by('name')
    return render(request, 'docs/customer_group_form.html', {'form': form, 'group': group})


@login_required
@require_staff_user
@require_http_methods(["POST"])
def customer_group_delete(request, pk):
    from .models import CustomerGroup
    _require_group_admin(request)
    group = get_object_or_404(CustomerGroup, pk=pk)
    name = group.name
    group.delete()
    messages.success(request, f"Customer group '{name}' deleted. Articles shared through it no "
                              "longer reach its customers unless shared with them another way.")
    return redirect('docs:customer_group_list')


@login_required
@require_http_methods(["POST"])
def document_bulk_make_global(request):
    """Documentation list: move the selected customer documents into the
    global KB, for every customer. Same rights as the editor's box."""
    from core.safe_redirect import safe_post_next
    from django.urls import reverse
    back = safe_post_next(request, reverse('docs:document_list'))
    if not _can_make_global(request.user):
        raise PermissionDenied("You need global KB edit and publish rights to make articles global.")
    ids = [int(i) for i in request.POST.getlist('ids') if str(i).isdigit()]
    docs = [d for d in Document.objects.filter(pk__in=ids, is_global=False, is_template=False)
            if can_edit(request.user, d)]
    if not docs:
        messages.warning(request, 'Select at least one document you can edit.')
        return redirect(back)
    from core.bulk_preview import render_preview, wants_preview
    if wants_preview(request):
        # 113.11: the documents that would be shared with every customer.
        return render_preview(
            request, title='Make documents global', action_label='Move into the global KB',
            danger=True,
            rows=[{'label': d.title, 'detail': d.organization.name if d.organization_id else ''}
                  for d in docs],
            skipped=len(ids) - len(docs),
            note='These documents leave their customer and become global KB articles shared with '
                 'every customer. Afterwards you can choose exactly which customers or groups see '
                 'them under Knowledge Base.',
            columns=('Document', 'Customer now'),
            cancel_url=back)
    for doc in docs:
        _make_doc_global(doc)
        doc.last_modified_by = request.user
        doc.save()
        _finish_make_global(doc)
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    AuditLog.log(
        user=request.user, action='update', organization=None,
        object_type='docs.Document', object_id=None, object_repr=f'{len(docs)} document(s)',
        description=f'Moved {len(docs)} document(s) into the global KB'[:1000],
        ip_address=get_client_ip(request), path=request.path[:500],
        extra_data={'article_ids': [d.pk for d in docs]},
    )
    messages.success(request, f'{len(docs)} document(s) moved into the global KB, shared with every '
                              'customer. Find them under Knowledge Base.')
    return redirect(back)
