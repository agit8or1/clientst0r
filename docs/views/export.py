"""Document export (single, bulk, global KB) and bulk audience / customer group actions.

docs.views.export: moved verbatim from docs/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from core.tenancy import get_org_object_or_404
from ..models import Document
from ..permissions import can_edit, may_see_full_source, visible_documents
from core.tenancy import is_cross_tenant_user
from audit.guard import audited_export
from .common import (
    AmbiguousDocument, _any_org_document, _can_make_global, _document_chooser, _finish_make_global,
    _make_doc_global, _require_customer_visible, _require_live_or_editor, require_staff_user,
)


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
    from ..services.document_export import export_document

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
        from ..services.document_export import customer_copy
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
    from ..services.document_export import customer_copy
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
    from ..services.document_export import export_document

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
    from ..services.document_export import EXPORT_FORMATS, export_archive

    if fmt not in EXPORT_FORMATS:
        raise Http404(f'Unknown export format: {fmt}')

    org = get_request_organization(request)
    in_global_view = not org and is_cross_tenant_user(request)

    documents = Document.objects.published().filter(
        is_global=False, is_template=False,
    )
    customer = _wants_customer_copy(request)
    from ..permissions import is_customer_user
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
        from ..kb_visibility import text_search_q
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
    from ..models import CustomerGroup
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
    from ..models import CustomerGroup
    _require_group_admin(request)
    groups = CustomerGroup.objects.prefetch_related('organizations').order_by('name')
    from django.db.models import Count
    groups = groups.annotate(article_count=Count('kb_articles', distinct=True))
    return render(request, 'docs/customer_group_list.html', {'groups': groups})


@login_required
@require_staff_user
def customer_group_edit(request, pk=None):
    from core.models import Organization
    from ..models import CustomerGroup
    from ..forms import CustomerGroupForm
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
    from ..models import CustomerGroup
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
