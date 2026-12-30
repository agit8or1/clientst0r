"""Document list, detail, create, edit, delete, upload, import and AI draft review.

docs.views.documents: moved verbatim from docs/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils.text import slugify
from django.http import Http404, JsonResponse
from accounts.permission_utils import can_view_row, filter_by_org_perm
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from core.decorators import require_write, require_organization_context
from core.org_handoff import org_handoff
from core.tenancy import get_org_object_or_404
from ..models import Document, DocumentCategory, SearchQueryLog
from ..forms import DocumentForm
from ..permissions import (
    apply_publish_rules, body_html_for, can_delete, can_edit, can_publish, can_publish_in_org,
    customer_may_see, may_see_full_source, visible_documents,
)
import os  # noqa: E402
from core.tenancy import is_cross_tenant_user
from .common import (
    AmbiguousDocument, _RESERVED_DOC_SLUGS, _any_org_document, _apply_make_global, _can_make_global,
    _count_staff_view, _docs_flag, _document_chooser, _finish_make_global, _lifecycle_context,
    _link_source_template, _require_customer_visible, _require_full_source, _require_live_or_editor,
    _resolve_template, _unique_slug, _uploaded_file_type,
)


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
        from ..kb_visibility import text_search_q
        from ..permissions import is_customer_user
        documents = documents.filter(text_search_q(
            documents, query, customer_copy=is_customer_user(request.user)))

    documents = documents.order_by('-updated_at')
    if query and not category_id and not tag_id and not documents.exists():
        SearchQueryLog.record(query, result_count=0, source='docs',
                              user=request.user, organization=org)
    # One page of the grouped list (153.13): the page used to render every
    # document twice (cards and table), sorted in the browser.
    from ..kb_grouping import group_document_page
    documents, page_obj = group_document_page(
        documents.select_related('category__parent'), request.GET.get('page'))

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
    page_query = urlencode(export_params) + '&' if export_params else ''

    return render(request, 'docs/document_list.html', {
        'can_make_global': _can_make_global(request.user),
        'org_docs': documents,
        'page_obj': page_obj,
        'doc_total': page_obj.paginator.count,
        'page_query': page_query,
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
        from ..services.file_preview import build_preview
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
        **_attachment_context(request, document),
    })


def _attachment_context(request, document):
    """107.2: the attachments panel (list, upload, remove) and the Share button of a customer document."""
    from ..permissions import can_edit
    from ..share import sharing_blocker
    from .common import _is_staff_request
    from .sharing import _attachment_perm, attachments_for
    if document.is_global or not document.organization_id:
        return {'doc_attachments': [], 'can_attach': False, 'can_remove_attachment': False, 'can_share_doc': False}
    return {
        'doc_attachments': list(attachments_for(request, document)),
        'can_attach': can_edit(request.user, document) and _attachment_perm(request, document, 'files_upload'),
        'can_remove_attachment': _attachment_perm(request, document, 'files_delete'),
        'can_share_doc': (_is_staff_request(request) and can_edit(request.user, document)
                          and not sharing_blocker(document)),
    }


def _pending_ai_draft(request, document):
    """117.65: the newest AI review draft waiting on this document, for
    people who may edit it while AI is on; None otherwise."""
    from core.ai_gate import ai_features_enabled
    from ..models import DocumentAIDraft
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
    logger = logging.getLogger('docs.views')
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

    from ..upload_check import check as check_upload, stored_type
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
    from ..services.llm_providers import is_llm_configured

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
    from ..services.document_import import extract_document_text, SUPPORTED_EXTENSIONS

    org = get_request_organization(request)
    ai_ok, ai_message = _docs_ai_ready()

    from ..services.ai_documentation_generator import AIDocumentationGenerator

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
        from ..services.ai_documentation_generator import AIDocumentationGenerator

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

        generator = AIDocumentationGenerator(organization=get_request_organization(request), user=request.user)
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
        from ..models import DocumentAIDraft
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
    from ..models import DocumentAIDraft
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
    from ..models import DocumentAIDraft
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
    from ..models import DocumentAIDraft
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
