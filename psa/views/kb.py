"""Knowledge base browsing and ticket KB links."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import render, redirect, get_object_or_404
from django.db import models
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from core.safe_redirect import safe_post_next, safe_referer
from django.contrib import messages
from django.urls import reverse
from core.decorators import require_write
from core.middleware import get_request_organization
from core.tenancy import is_cross_tenant_user
from ..models import TicketKBLink
from ._common import _client_ip, _require_ticket_perm, _scoped_ticket_qs, _staff_or_403


def _check_kb_perm(user, perm_name):
    """Global KB permission check.

    The global KB belongs to the MSP and is shared by every customer, so
    only MSP staff hold these permissions. Superusers always pass; other
    MSP staff (User Type Staff) need the flag on their global role or a
    membership; the Django admin-site flag alone passes nothing (117.44). Before v3.17.625, customer users passed whenever a
    membership role granted the flag, and customer Owner, Admin and Editor
    roles grant kb_edit_articles and kb_move_articles by default.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    from accounts.permission_utils import user_has_perm
    return user_has_perm(user, perm_name)


def _flatten_categories(cats_by_parent, parent_id=None, depth=0):
    """Walk a parent_id→children dict, yielding (cat, depth) in tree order."""
    for c in cats_by_parent.get(parent_id, []):
        yield c, depth
        yield from _flatten_categories(cats_by_parent, c.id, depth + 1)


@login_required
@require_psa_enabled
def kb_browse(request):
    """KB browser — wraps docs.Document filtered to global KB articles.
    Shows a category tree sidebar; ?category=<slug> filters to that
    category and all its descendants.
    """
    from django.core.exceptions import PermissionDenied
    from docs.models import Document, DocumentCategory
    from psa.visibility import is_msp_staff

    # The global KB is staff-only, as on the Docs side (global_kb_list).
    # Before v3.17.625 any signed-in user could list and search it here,
    # drafts included.
    if not is_msp_staff(request.user):
        raise PermissionDenied('The knowledge base is available to MSP staff only.')
    can_edit_kb = _check_kb_perm(request.user, 'kb_edit_articles')

    # Global categories tree (parent first, then children)
    cats_qs = DocumentCategory.objects.filter(
        organization__isnull=True
    ).order_by('order', 'name')
    cats = list(cats_qs)
    # Build a parent_id → [children] map for cheap recursive rendering
    cats_by_parent = {}
    for c in cats:
        cats_by_parent.setdefault(c.parent_id, []).append(c)
    roots = cats_by_parent.get(None, [])

    # Resolve ?category=<slug> selection
    cat_slug = (request.GET.get('category') or '').strip()
    selected_cat = None
    selected_breadcrumb = []
    descendant_ids = []
    if cat_slug:
        selected_cat = next((c for c in cats if c.slug == cat_slug), None)
        if selected_cat:
            # Walk up the tree to build breadcrumbs
            walk = selected_cat
            while walk:
                selected_breadcrumb.insert(0, walk)
                walk = walk.parent if walk.parent_id else None
            # Walk down to gather all descendant IDs (inclusive)
            stack = [selected_cat.id]
            descendant_ids = [selected_cat.id]
            while stack:
                pid = stack.pop()
                for child in cats_by_parent.get(pid, []):
                    descendant_ids.append(child.id)
                    stack.append(child.id)

    # Articles
    qs = Document.objects.filter(is_global=True, is_archived=False)
    if not can_edit_kb:
        # Drafts and articles pending review are for the people who edit them.
        qs = qs.filter(is_published=True, is_draft=False)
    if descendant_ids:
        qs = qs.filter(category_id__in=descendant_ids)

    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(models.Q(title__icontains=q) | models.Q(body__icontains=q))

    articles = qs.select_related('category', 'created_by').prefetch_related(
        'shared_with', 'shared_with_groups').order_by('-updated_at')[:100]

    # Permission flags — drive button visibility in the template.
    can_move_kb = _check_kb_perm(request.user, 'kb_move_articles')
    # v3.17.711: who sees an article is a publishing decision.
    can_share_kb = can_edit_kb and _check_kb_perm(request.user, 'kb_publish_articles')
    from core.models import Organization
    from docs.models import CustomerGroup
    can_manage_categories = _check_kb_perm(request.user, 'kb_manage_categories')

    # Pre-built flat category list for the "Move to →" dropdown.
    flat_cats = list(_flatten_categories(cats_by_parent))

    return render(request, 'psa/kb_browse.html', {
        'articles': articles,
        'query': q,
        'category_roots': roots,
        'cats_by_parent': cats_by_parent,
        'selected_cat': selected_cat,
        'selected_breadcrumb': selected_breadcrumb,
        'all_categories_count': cats_qs.count(),
        'can_edit_kb': can_edit_kb,
        'can_move_kb': can_move_kb,
        'can_share_kb': can_share_kb,
        'can_bulk_kb': can_move_kb or can_share_kb,
        'share_orgs': Organization.objects.filter(is_active=True).order_by('name') if can_share_kb else [],
        'share_groups': CustomerGroup.objects.order_by('name') if can_share_kb else [],
        'can_manage_categories': can_manage_categories,
        'flat_categories': flat_cats,
    })


@login_required
@require_psa_enabled
@require_http_methods(['POST'])
def kb_move_articles(request):
    """Bulk-move KB articles between categories.

    POST body:
      article_ids[] -- list of Document IDs (must be is_global=True)
      target_category_id -- DocumentCategory.id, or empty/'' for "uncategorized"

    Permission: kb_move_articles (cross-org check via _check_kb_perm).
    """
    from django.core.exceptions import PermissionDenied
    from docs.models import Document, DocumentCategory

    if not _check_kb_perm(request.user, 'kb_move_articles'):
        raise PermissionDenied("You don't have permission to move KB articles.")

    raw_ids = request.POST.getlist('article_ids') or request.POST.getlist('article_ids[]')
    try:
        article_ids = [int(x) for x in raw_ids if str(x).strip()]
    except (TypeError, ValueError):
        article_ids = []

    if not article_ids:
        messages.error(request, 'Select at least one article to move.')
        return redirect(safe_referer(request, reverse('psa:kb_browse')))

    target_raw = (request.POST.get('target_category_id') or '').strip()
    target_id = None
    target_cat = None
    if target_raw:
        try:
            target_id = int(target_raw)
        except (TypeError, ValueError):
            target_id = None
        if target_id is not None:
            target_cat = DocumentCategory.objects.filter(
                pk=target_id, organization__isnull=True
            ).first()
            if not target_cat:
                messages.error(request, 'Invalid target category.')
                return redirect(safe_referer(request, reverse('psa:kb_browse')))

    # Single-query update across all selected global KB articles.
    qs = Document.objects.filter(pk__in=article_ids, is_global=True)
    n = qs.update(category=target_cat)

    AuditLog.log(
        user=request.user,
        action='update',
        organization=None,
        object_type='docs.Document',
        object_id=None,
        object_repr=f'KB bulk move ({n} article{"s" if n != 1 else ""})',
        description=(
            f'Moved {n} KB article(s) to '
            f'{target_cat.name if target_cat else "Uncategorized"} '
            f'(ids={article_ids})'
        ),
        ip_address=_client_ip(request),
        path=request.path,
    )

    if n:
        target_label = target_cat.name if target_cat else 'Uncategorized'
        messages.success(
            request,
            f'Moved {n} article{"s" if n != 1 else ""} to "{target_label}".'
        )
    else:
        messages.warning(request, 'No matching KB articles to move.')

    # Preserve the user's current category filter on redirect.
    return redirect(safe_post_next(request, reverse('psa:kb_browse')))


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kb_link(request, ticket_number):
    """Link a docs.Document KB article to a ticket."""
    _staff_or_403(request)  # technician operation; customers use the portal
    from docs.models import Document
    org = get_request_organization(request)
    # 117.49: the tickets the user can see (grant and record scope), not
    # every ticket when no customer is selected.
    qs = _scoped_ticket_qs(request)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    ticket = get_object_or_404(qs, ticket_number=ticket_number)
    _require_ticket_perm(request, ticket, 'tickets_edit')

    article_id = request.POST.get('article_id')
    if not article_id:
        messages.error(request, 'Pick an article.')
        return redirect('psa:ticket_detail', ticket_number=ticket_number)

    article = get_object_or_404(Document, pk=article_id, is_global=True)
    link, created = TicketKBLink.objects.get_or_create(
        ticket=ticket, article=article,
        defaults={'linked_by': request.user, 'note': request.POST.get('note', '')[:300]},
    )
    if created:
        messages.success(request, f'Linked KB: {article.title}')
        AuditLog.log(
            user=request.user, action='update',
            organization=ticket.organization,
            object_type='psa.Ticket', object_id=ticket.pk,
            object_repr=ticket.ticket_number,
            description=f'Linked KB article "{article.title}" to {ticket.ticket_number}',
            ip_address=_client_ip(request), path=request.path,
        )
    else:
        messages.info(request, f'Already linked to "{article.title}".')
    return redirect('psa:ticket_detail', ticket_number=ticket_number)


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['POST'])
def ticket_kb_unlink(request, ticket_number, link_pk):
    _staff_or_403(request)  # technician operation; customers use the portal
    org = get_request_organization(request)
    qs = TicketKBLink.objects.select_related('ticket', 'article').filter(
        ticket__in=_scoped_ticket_qs(request))  # 117.49: grant and record scope
    if org is not None:
        qs = qs.filter(ticket__organization=org)
    elif not is_cross_tenant_user(request):  # 117.49: no customer selected and no every-customer reach
        qs = qs.none()
    link = get_object_or_404(qs, pk=link_pk, ticket__ticket_number=ticket_number)
    _require_ticket_perm(request, link.ticket, 'tickets_edit')
    title = link.article.title
    link.delete()
    messages.success(request, f'Unlinked "{title}".')
    return redirect('psa:ticket_detail', ticket_number=ticket_number)
