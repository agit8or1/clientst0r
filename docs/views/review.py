"""KB review and approval queues, version history, archive and drafts lists, KB analytics.

docs.views.review: moved verbatim from docs/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from ..models import Document, SearchQueryLog
from ..permissions import apply_publish_rules, can_edit, can_publish, visible_documents
from .common import (
    _audit_document, _detail_redirect, _document_for_action, _get_accessible_document, _is_staff_request,
    _require_full_source, _staff_docs_in_reach,
)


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
    """Sanitized HTML for a snapshot, via the same sanitizer rules as the live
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
    from ..kb_link_models import KBDeadLink, KBExternalLink
    if request.method == 'POST' and request.POST.get('action') == 'recheck_internal':
        from ..services import link_check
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
