"""Service catalog and its governance (proposed changes)."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import render, get_object_or_404, redirect
from ..models import ServiceCatalogItem, Queue, TicketPriority, TicketType
from django.db import models
from django.http import Http404
from django.views.decorators.http import require_http_methods
from core.safe_redirect import redirect_to_current_path
from django.utils import timezone
from audit.models import AuditLog
from django.contrib import messages
from django.urls import reverse
from core.decorators import require_write
from ._common import _client_ip


# Service catalog ---------------------------------------------------------

@login_required
@require_psa_enabled
def service_catalog(request):
    """Browse-the-catalog grid. Click a tile → /psa/new/?from_catalog=<slug>."""
    is_admin = request.user.is_superuser or getattr(request, 'is_staff_user', False)
    qs = ServiceCatalogItem.objects.select_related(
        'default_priority', 'default_queue', 'default_type',
    ).order_by('sort_order', 'name')
    if not is_admin:
        qs = qs.filter(is_active=True)
    reach = _catalog_reach(request) if is_admin else None
    if reach is not None:
        # 117.4: customers' own copies only for customers in reach.
        qs = qs.filter(models.Q(organization__isnull=True) | models.Q(organization_id__in=reach))
    qs = qs.exclude(lifecycle=ServiceCatalogItem.LIFECYCLE_ARCHIVED)
    view_mode = request.GET.get('view', 'tile')
    if view_mode not in ('tile', 'list'):
        view_mode = 'tile'
    return render(request, 'psa/service_catalog.html', {
        'items': qs,
        'is_catalog_admin': is_admin,
        'view_mode': view_mode,
    })


def _catalog_admin_or_404(request):
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        raise Http404()


def _catalog_reach(request):
    """117.4: the catalog itself (MSP-wide request types) is install-wide MSP
    configuration every technician shares by design; a customer's own copy,
    and a customer's approvers, are that customer's. MSP staff reach those of
    the customers they may select (accounts.permission_utils.
    navigable_org_ids; None = every customer)."""
    if request.user.is_superuser:
        return None
    from accounts.permission_utils import navigable_org_ids
    return navigable_org_ids(request.user)


def _catalog_item_or_404(request, pk):
    """A catalog item the catalog list shows this user (117.4)."""
    item = get_object_or_404(ServiceCatalogItem, pk=pk)
    reach = _catalog_reach(request)
    if item.organization_id is not None and reach is not None and item.organization_id not in reach:
        raise Http404()
    return item


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def service_catalog_form(request, pk=None):
    """Create or edit a ServiceCatalogItem. Staff/superuser only.

    Phase 6.3 governance: when editing an item flagged
    `requires_approval=True`, route the editor through the propose-change
    form unless they also have `catalog_approve_change` (in which case
    they can publish straight away).
    """
    _catalog_admin_or_404(request)
    item = _catalog_item_or_404(request, pk) if pk else None

    if item is not None and item.requires_approval:
        from accounts.permission_utils import user_has_perm
        if not user_has_perm(request.user, 'catalog_approve_change'):
            return redirect('psa:catalog_propose_change', pk=item.pk)

    queues = Queue.objects.filter(is_active=True).order_by('name')
    priorities = TicketPriority.objects.all().order_by('sort_order', 'code')
    types = TicketType.objects.filter(is_active=True).order_by('name')

    if request.method == 'POST':
        if request.POST.get('delete') == '1' and item is not None:
            name = item.name
            pk_ = item.pk
            item.delete()
            AuditLog.log(
                user=request.user, action='delete',
                object_type='psa.ServiceCatalogItem', object_id=pk_,
                object_repr=name,
                description=f'Deleted service catalog item "{name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Deleted "{name}".')
            return redirect('psa:service_catalog')

        from django.utils.text import slugify
        import json as _json

        name = (request.POST.get('name') or '').strip()
        description = (request.POST.get('description') or '').strip()
        subject_tpl = (request.POST.get('default_subject') or '').strip()
        body_tpl = (request.POST.get('default_body') or '').strip()
        icon = (request.POST.get('icon') or '').strip()[:80]
        is_active = request.POST.get('is_active') == 'on'
        sort_order = int(request.POST.get('sort_order') or 0)
        fields_raw = (request.POST.get('fields_json') or '[]').strip()

        if not name:
            messages.error(request, 'Name is required.')
            return redirect_to_current_path(request)
        from ..request_forms import name_taken
        if name_taken(name, getattr(item, 'organization', None),
                      exclude_pk=getattr(item, 'pk', None)):
            messages.error(request, f'Another catalog item is already called "{name}".')
            return redirect_to_current_path(request)

        # Guided service requests: the editor posts the form builder's
        # schema + portal/routing settings. Older posts (no marker) keep
        # the legacy fields_json path below.
        from .. import catalog_editor
        guided, guided_error = catalog_editor.parse_guided_post(request.POST, item, _catalog_reach(request))
        if guided_error:
            messages.error(request, guided_error)
            return redirect_to_current_path(request)

        if guided:
            fields = guided['fields_json']
        else:
            try:
                fields = _json.loads(fields_raw) if fields_raw else []
            except Exception as e:
                messages.error(request, f'Fields JSON is not valid: {e}')
                return redirect_to_current_path(request)
            if not isinstance(fields, list) or any(
                not isinstance(f, dict) or 'key' not in f or 'label' not in f for f in fields
            ):
                messages.error(request, 'Fields JSON must be a list of objects with at least "key" and "label".')
                return redirect_to_current_path(request)
            for f in fields:
                allowed_types = {'text', 'email', 'date', 'number', 'textarea', 'select', 'checkbox'}
                if f.get('type', 'text') not in allowed_types:
                    messages.error(request, f'Invalid field type: {f.get("type")!r}. Allowed: {sorted(allowed_types)}')
                    return redirect_to_current_path(request)

        try:
            queue = queues.filter(pk=request.POST.get('default_queue') or 0).first()
            priority = priorities.filter(pk=request.POST.get('default_priority') or 0).first()
            ttype = types.filter(pk=request.POST.get('default_type') or 0).first()
        except Exception:
            queue = priority = ttype = None

        if item is None:
            slug = slugify(name)
            # ensure unique
            base = slug
            n = 1
            while ServiceCatalogItem.objects.filter(slug=slug).exists():
                n += 1
                slug = f'{base}-{n}'
            item = ServiceCatalogItem(slug=slug)
        item.name = name
        item.description = description
        item.default_subject = subject_tpl
        item.default_body = body_tpl
        item.icon = icon
        item.is_active = is_active
        item.sort_order = sort_order
        item.fields_json = fields
        item.default_queue = queue
        item.default_priority = priority
        item.default_type = ttype
        if guided:
            catalog_editor.apply_values(item, guided)
        else:
            from ..service_requests import schema_from_legacy
            item.form_schema = schema_from_legacy(fields)
        # Governance toggle (Phase 6.3 — v3.17.165)
        item.requires_approval = request.POST.get('requires_approval') == 'on'
        # Direct save by an admin counts as a publish.
        item.last_published_at = timezone.now()
        item.last_published_by = request.user
        item.save()
        if guided:
            catalog_editor.apply_m2m(item, guided)

        AuditLog.log(
            user=request.user, action='update' if pk else 'create',
            object_type='psa.ServiceCatalogItem', object_id=item.pk,
            object_repr=item.name,
            description=f'{"Updated" if pk else "Created"} service catalog item "{item.name}"',
            ip_address=_client_ip(request), path=request.path,
            extra_data={'field_count': len(fields)},
        )
        messages.success(request, f'Saved "{item.name}".')
        return redirect('psa:service_catalog')

    import json as _json
    from .. import catalog_editor
    return render(request, 'psa/service_catalog_form.html', {
        'item': item,
        'queues': queues,
        'priorities': priorities,
        'types': types,
        'fields_json_pretty': _json.dumps(item.fields_json if item else [], indent=2),
        **catalog_editor.editor_context(item, _catalog_reach(request)),
    })


@login_required
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def service_catalog_approvers(request, pk):
    """Named approvers for one request type, per customer. Staff only.

    For each customer the item is offered to, staff pick which of that
    customer's people approve the request in the portal (any one of them).
    No names = the customer's org admins approve, as before. Only active
    customer members of that customer can be named; people who have since
    left are listed as ignored and dropped on the next save.
    """
    from .. import catalog_editor
    from ..models import ServiceRequestApprover
    from ..service_requests import eligible_approver_memberships, named_approver_rows

    _catalog_admin_or_404(request)
    item = _catalog_item_or_404(request, pk)
    reach = _catalog_reach(request)
    # 117.4: approvers only at customers in the technician's reach.
    orgs = [o for o in catalog_editor.organization_choices(reach) if item.is_available_to(o)]
    org_by_id = {o.pk: o for o in orgs}

    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    if request.method == 'POST':
        if item.requires_approval:
            from accounts.permission_utils import user_has_perm
            if not user_has_perm(request.user, 'catalog_approve_change'):
                messages.error(request, 'This item has change governance on; only people '
                                        'who can approve catalog changes can set its approvers.')
                return redirect('psa:service_catalog_approvers', pk=item.pk)
        org = org_by_id.get(_int(request.POST.get('organization_id')))
        if org is None:
            messages.error(request, 'Pick a customer this item is offered to.')
            return redirect('psa:service_catalog_approvers', pk=item.pk)
        eligible = set(eligible_approver_memberships(org).values_list('user_id', flat=True))
        posted = {_int(v) for v in request.POST.getlist('approver_user_ids')}
        if None in posted or not posted <= eligible:
            messages.error(request, f'Approvers must be active people at {org.name}. '
                                    f'Nothing was changed.')
            return redirect(f"{reverse('psa:service_catalog_approvers', args=[item.pk])}?org={org.pk}")
        before = set(ServiceRequestApprover.objects.filter(
            catalog_item=item, organization=org).values_list('user_id', flat=True))
        ServiceRequestApprover.objects.filter(
            catalog_item=item, organization=org).exclude(user_id__in=posted).delete()
        for uid in sorted(posted - before):
            ServiceRequestApprover.objects.create(
                catalog_item=item, organization=org, user_id=uid, added_by=request.user)
        added, removed = sorted(posted - before), sorted(before - posted)
        if added or removed:
            AuditLog.log(
                user=request.user, action='update', organization=org,
                object_type='psa.ServiceCatalogItem', object_id=item.pk,
                object_repr=item.name,
                description=(f'Named approvers for "{item.name}" at {org.name}: '
                             f'{len(posted)} now (added {len(added)}, removed {len(removed)})'),
                ip_address=_client_ip(request), path=request.path,
                extra_data={'approver_user_ids': sorted(posted),
                            'added_user_ids': added, 'removed_user_ids': removed},
            )
        if posted:
            messages.success(request, f'Saved {len(posted)} approver(s) for {org.name}.')
        else:
            messages.success(request, f'{org.name} now uses its org admins as approvers.')
        return redirect(f"{reverse('psa:service_catalog_approvers', args=[item.pk])}?org={org.pk}")

    summary = []
    for o in orgs:
        current, departed = named_approver_rows(item, o)
        summary.append({'org': o, 'current': current, 'departed': departed})
    selected = org_by_id.get(_int(request.GET.get('org')))
    members, departed, chosen_ids = [], [], set()
    if selected is not None:
        members = list(eligible_approver_memberships(selected))
        current, departed = named_approver_rows(item, selected)
        chosen_ids = {u.pk for u in current}
    return render(request, 'psa/service_catalog_approvers.html', {
        'item': item,
        'summary': summary,
        'selected': selected,
        'members': members,
        'departed': departed,
        'chosen_ids': chosen_ids,
    })


# ---------------------------------------------------------------------------
# Service Catalog governance — propose / approve / reject ServiceCatalogChange
# ---------------------------------------------------------------------------


# The set of ServiceCatalogItem fields a propose-change form is allowed to
# modify. JSON-serializable so we can store before/after snapshots.
_CATALOG_GOVERNED_FIELDS = (
    'name', 'description', 'default_subject', 'default_body',
    'icon', 'is_active', 'sort_order',
)


def _catalog_snapshot(item):
    """Snapshot the governed fields of a ServiceCatalogItem to a dict.
    Includes the guided-request fields (form schema, portal settings,
    routing, availability) so proposals can change them too."""
    from .. import catalog_editor
    snap = {f: getattr(item, f) for f in _CATALOG_GOVERNED_FIELDS}
    snap.update(catalog_editor.snapshot(item))
    return snap


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def catalog_propose_change(request, pk):
    """Propose a change to a ServiceCatalogItem.

    On GET: render a form pre-filled with the live item.
    On POST: create a ServiceCatalogChange row in `pending` state with
    before_snapshot=live values + after_snapshot=submitted values.
    """
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ServiceCatalogChange
    # The catalog is MSP-wide configuration (its editor is staff-only); a
    # customer role's catalog_* flags never reach it.
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_propose_change'):
        raise PermissionDenied("You don't have the 'catalog_propose_change' permission.")
    item = _catalog_item_or_404(request, pk)

    if request.method == 'POST':
        before = _catalog_snapshot(item)
        after = dict(before)
        after['name'] = (request.POST.get('name') or item.name).strip()[:120]
        after['description'] = (request.POST.get('description') or '').strip()
        after['default_subject'] = (request.POST.get('default_subject') or '').strip()[:300]
        after['default_body'] = (request.POST.get('default_body') or '').strip()
        after['icon'] = (request.POST.get('icon') or '').strip()[:80]
        after['is_active'] = request.POST.get('is_active') == 'on'
        try:
            after['sort_order'] = int(request.POST.get('sort_order') or 0)
        except ValueError:
            after['sort_order'] = item.sort_order
        from .. import catalog_editor
        guided, guided_error = catalog_editor.parse_guided_post(request.POST, item, _catalog_reach(request))
        if guided_error:
            messages.error(request, guided_error)
            return redirect_to_current_path(request)
        after.update(guided)
        reason = (request.POST.get('reason') or '').strip()

        # Discard fields with no diff to keep the snapshot tight.
        after_diff = {k: v for k, v in after.items() if before.get(k) != v}
        if not after_diff:
            messages.info(request, 'No changes detected — nothing to propose.')
            return redirect('psa:service_catalog')

        change = ServiceCatalogChange.objects.create(
            catalog_item=item,
            proposed_by=request.user,
            before_snapshot={k: before[k] for k in after_diff.keys()},
            after_snapshot=after_diff,
            reason=reason,
        )
        AuditLog.log(
            user=request.user, action='create',
            object_type='psa.ServiceCatalogChange', object_id=change.pk,
            object_repr=str(change),
            description=f'Proposed change to catalog item "{item.name}" '
                        f'(fields: {", ".join(after_diff.keys())})',
            ip_address=_client_ip(request), path=request.path,
        )
        # Lightweight notification: email the proposer their proposal is in
        # the pending queue. (More robust notification flows live in
        # psa/notifications.py.)
        try:
            from psa.notifications import _send_email
            _send_email(
                request.user,
                f'Catalog change proposal pending: {item.name}',
                f'Your proposed change to "{item.name}" is awaiting approval.',
            )
        except Exception:
            # notifications are best-effort; never block the response.
            pass
        messages.success(
            request,
            f'Proposal submitted for "{item.name}" — pending approval.',
        )
        return redirect('psa:catalog_change_list')

    from .. import catalog_editor
    return render(request, 'psa/catalog_propose_change.html', {
        'item': item,
        'queues': Queue.objects.filter(is_active=True).order_by('name'),
        'priorities': TicketPriority.objects.all().order_by('sort_order', 'code'),
        'types': TicketType.objects.filter(is_active=True).order_by('name'),
        **catalog_editor.editor_context(item, _catalog_reach(request)),
    })


def _catalog_changes_in_reach(request, qs):
    """Proposals for MSP-wide items, and for the customer copies the catalog
    list shows this user (_catalog_item_or_404's rule, 117.4)."""
    reach = _catalog_reach(request)
    if reach is None:
        return qs
    from django.db.models import Q
    return qs.filter(Q(catalog_item__organization__isnull=True) | Q(catalog_item__organization_id__in=reach))


@login_required
@require_psa_enabled
def catalog_change_list(request):
    """Queue of pending ServiceCatalogChange proposals (and recent decisions)."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ServiceCatalogChange
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_propose_change') \
            and not user_has_perm(request.user, 'catalog_approve_change'):
        raise PermissionDenied("You need catalog_propose_change or catalog_approve_change.")
    status = (request.GET.get('status') or 'pending').strip()
    qs = _catalog_changes_in_reach(request, ServiceCatalogChange.objects.select_related(
        'catalog_item', 'proposed_by', 'decided_by',
    ))
    valid = {s for s, _ in ServiceCatalogChange.STATUS_CHOICES}
    if status in valid:
        qs = qs.filter(status=status)
    return render(request, 'psa/catalog_change_list.html', {
        'changes': qs[:300],
        'status_filter': status,
        'status_choices': ServiceCatalogChange.STATUS_CHOICES,
        'can_approve': user_has_perm(request.user, 'catalog_approve_change'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def catalog_change_decide(request, pk):
    """Approve or reject a pending ServiceCatalogChange."""
    from accounts.permission_utils import user_has_perm
    from django.core.exceptions import PermissionDenied
    from ..models import ServiceCatalogChange
    # A customer Owner/Admin role grants catalog_approve_change, and this
    # publishes into the catalog every customer sees: MSP staff only.
    _catalog_admin_or_404(request)
    if not user_has_perm(request.user, 'catalog_approve_change'):
        raise PermissionDenied("You don't have the 'catalog_approve_change' permission.")
    change = get_object_or_404(
        _catalog_changes_in_reach(request, ServiceCatalogChange.objects.select_related(
            'catalog_item', 'proposed_by')),
        pk=pk,
    )
    if request.method == 'POST':
        if change.status != 'pending':
            messages.error(request, f'Already decided ({change.get_status_display()}).')
            return redirect('psa:catalog_change_list')
        action = (request.POST.get('action') or '').strip().lower()
        note = (request.POST.get('note') or '').strip()
        if (action == 'approve' and change.proposed_by_id == request.user.pk
                and not request.user.is_superuser):
            messages.error(request, 'You proposed this change, so someone else has to approve it.')
            return redirect('psa:catalog_change_list')
        if action == 'approve':
            change.decision_note = note
            change.apply(decided_by=request.user)
            AuditLog.log(
                user=request.user, action='update',
                object_type='psa.ServiceCatalogChange', object_id=change.pk,
                object_repr=str(change),
                description=f'Approved + applied catalog change to "{change.catalog_item.name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Approved + applied change to "{change.catalog_item.name}".')
        elif action == 'reject':
            change.status = 'rejected'
            change.decided_by = request.user
            change.decided_at = timezone.now()
            change.decision_note = note
            change.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note'])
            AuditLog.log(
                user=request.user, action='update',
                object_type='psa.ServiceCatalogChange', object_id=change.pk,
                object_repr=str(change),
                description=f'Rejected catalog change to "{change.catalog_item.name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Rejected change to "{change.catalog_item.name}".')
        else:
            messages.error(request, 'Pick approve or reject.')
            return redirect('psa:catalog_change_decide', pk=change.pk)
        return redirect('psa:catalog_change_list')

    # GET: render diff view.
    diff_rows = []
    for field in (change.after_snapshot or {}):
        diff_rows.append({
            'field': field,
            'before': (change.before_snapshot or {}).get(field, ''),
            'after': (change.after_snapshot or {}).get(field, ''),
        })
    return render(request, 'psa/catalog_change_decide.html', {
        'change': change,
        'diff_rows': diff_rows,
    })
