"""Canned replies."""
# Moved verbatim from psa/views.py (roadmap 153.70); every name stays importable from psa.views.
from django.contrib.auth.decorators import login_required
from ..feature_flags import require_psa_enabled
from django.shortcuts import render, redirect, get_object_or_404
from ..models import CannedReply
from django.db import models
from core.decorators import require_write
from django.views.decorators.http import require_http_methods
from audit.models import AuditLog
from django.contrib import messages
from django.urls import reverse
from django.http import Http404
from ._common import _client_ip, _member_org_ids


def _canned_reply_reach(request):
    """117.4: customers whose canned replies an MSP staff member reaches -
    the customers they may select (client scope plus access groups), the
    same set the create form offers (psa.feature_flags.
    clients_eligible_for_native_psa). None = every customer (superusers,
    staff with every customer in reach). Global replies (no customer) are
    MSP-wide wording, shared by every technician by design."""
    if request.user.is_superuser:
        return None
    from accounts.permission_utils import navigable_org_ids
    return navigable_org_ids(request.user)


@login_required
@require_psa_enabled
def canned_reply_list(request):
    """List available canned replies. Superusers see every reply; MSP staff
    the global ones and those of the customers they may select (117.4:
    _canned_reply_reach); org-bound users global + their member orgs only."""
    if request.user.is_superuser or getattr(request, 'is_staff_user', False):
        qs = CannedReply.objects.select_related('organization')
        reach = _canned_reply_reach(request)
        if reach is not None:
            qs = qs.filter(models.Q(organization__isnull=True) | models.Q(organization_id__in=reach))
    else:
        org_ids = list(
            request.user.memberships.filter(is_active=True).values_list('organization_id', flat=True)
        ) if hasattr(request.user, 'memberships') else []
        qs = CannedReply.objects.select_related('organization').filter(
            models.Q(organization__isnull=True) | models.Q(organization_id__in=org_ids)
        )
    return render(request, 'psa/canned_reply_list.html', {
        'replies': qs.order_by('organization__name', 'sort_order', 'name'),
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def canned_reply_create(request):
    """Create a canned reply. Org dropdown filtered by user's eligible
    clients (no external PSA, no opt-out). Empty value = global."""
    from psa.feature_flags import clients_eligible_for_native_psa
    eligible_clients = clients_eligible_for_native_psa(request.user)
    can_create_global = request.user.is_superuser or getattr(request, 'is_staff_user', False)

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        body = (request.POST.get('body') or '').strip()
        org_id = request.POST.get('organization') or ''
        if not name or not body:
            messages.error(request, 'Name and body are required.')
            return redirect(reverse('psa:canned_reply_create'))
        org = None
        if org_id:
            try:
                org = eligible_clients.get(pk=org_id)
            except Exception:
                messages.error(request, 'That client is not eligible.')
                return redirect(reverse('psa:canned_reply_create'))
        elif not can_create_global:
            messages.error(request, 'Only staff/superusers can create global canned replies. Pick a client.')
            return redirect(reverse('psa:canned_reply_create'))
        reply = CannedReply.objects.create(
            name=name, body=body, organization=org, created_by=request.user,
            is_active=True,
        )
        AuditLog.log(
            user=request.user, action='create',
            organization=org,
            object_type='psa.CannedReply', object_id=reply.pk,
            object_repr=reply.name,
            description=f'Created canned reply "{name}" ({"global" if not org else org.name})',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, f'Canned reply "{name}" created.')
        return redirect(reverse('psa:canned_reply_list'))

    return render(request, 'psa/canned_reply_form.html', {
        'reply': None,
        'eligible_clients': eligible_clients,
        'can_create_global': can_create_global,
    })


@login_required
@require_write
@require_psa_enabled
@require_http_methods(['GET', 'POST'])
def canned_reply_edit(request, pk):
    from psa.feature_flags import clients_eligible_for_native_psa
    reply = get_object_or_404(CannedReply, pk=pk)
    if getattr(request, 'is_staff_user', False) and not request.user.is_superuser:
        # 117.4: the list's answer - another customer's reply is not found.
        reach = _canned_reply_reach(request)
        if reply.organization_id is not None and reach is not None and reply.organization_id not in reach:
            raise Http404()
    # Visibility check: org-bound users can edit only their org or global
    # replies they created.
    if not (request.user.is_superuser or getattr(request, 'is_staff_user', False)):
        if reply.organization_id is None and reply.created_by_id != request.user.id:
            raise Http404()
        if reply.organization_id is not None and reply.organization_id not in _member_org_ids(request):
            raise Http404()
        if reply.organization_id is not None:
            if not request.user.memberships.filter(
                organization_id=reply.organization_id, is_active=True
            ).exists():
                raise Http404()

    eligible_clients = clients_eligible_for_native_psa(request.user)
    can_create_global = request.user.is_superuser or getattr(request, 'is_staff_user', False)

    if request.method == 'POST':
        if request.POST.get('delete') == '1':
            org = reply.organization
            name = reply.name
            pk_ = reply.pk
            reply.delete()
            AuditLog.log(
                user=request.user, action='delete',
                organization=org,
                object_type='psa.CannedReply', object_id=pk_,
                object_repr=name,
                description=f'Deleted canned reply "{name}"',
                ip_address=_client_ip(request), path=request.path,
            )
            messages.success(request, f'Deleted "{name}".')
            return redirect(reverse('psa:canned_reply_list'))

        reply.name = (request.POST.get('name') or '').strip() or reply.name
        reply.body = (request.POST.get('body') or '').strip() or reply.body
        reply.is_active = request.POST.get('is_active') == 'on'
        org_id = request.POST.get('organization') or ''
        if org_id:
            try:
                reply.organization = eligible_clients.get(pk=org_id)
            except Exception:
                messages.error(request, 'That client is not eligible.')
                return redirect(reverse('psa:canned_reply_edit', kwargs={'pk': reply.pk}))
        elif can_create_global:
            reply.organization = None
        reply.save()
        AuditLog.log(
            user=request.user, action='update',
            organization=reply.organization,
            object_type='psa.CannedReply', object_id=reply.pk,
            object_repr=reply.name,
            description=f'Updated canned reply "{reply.name}"',
            ip_address=_client_ip(request), path=request.path,
        )
        messages.success(request, 'Saved.')
        return redirect(reverse('psa:canned_reply_list'))

    return render(request, 'psa/canned_reply_form.html', {
        'reply': reply,
        'eligible_clients': eligible_clients,
        'can_create_global': can_create_global,
    })
