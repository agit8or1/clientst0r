"""Legacy unrestricted API keys: review, guided migration and retirement
(roadmap 51.92, api/legacy_keys.py).

Who may use these pages:

* superusers see every unrestricted key and set the install policy (review
  interval, retirement);
* anyone who manages a customer's keys (`api_keys_manage` there, or a legacy
  Owner / Admin membership, as on the API keys page) sees and migrates the
  unrestricted keys of those customers only;
* everyone else gets 403. A key outside the viewer's customers answers 404.

The full secret is never stored, so it is never shown: keys are identified by
their stored prefix only. Every change is written to the audit log first
(who, before, after) and nothing is saved without its entry.
"""
from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Membership, Role
from accounts.permission_utils import orgs_with_perm
from audit.guard import UNAVAILABLE_MESSAGE, AuditUnavailable, require_audit

from . import key_lifecycle, legacy_keys
from . import resources as key_resources
from .key_views import _can_manage_org_keys
from .models import APIKey, APIKeyPolicy

REVIEW_NOTE_MIN = 10


def _manageable_org_ids(user):
    """None for every customer (superusers), else the customer ids whose
    keys this user manages."""
    if user.is_superuser:
        return None
    reach = orgs_with_perm(user, 'api_keys_manage')
    legacy = set(Membership.objects.filter(user=user, is_active=True, role_template__isnull=True,
                                           role__in=(Role.OWNER, Role.ADMIN))
                 .values_list('organization_id', flat=True))
    if reach is None:
        return None
    return set(reach) | legacy


def _visible_legacy_keys(user):
    org_ids = _manageable_org_ids(user)
    if org_ids is not None and not org_ids:
        raise PermissionDenied('You do not manage API keys for any customer.')
    qs = legacy_keys.legacy_keys().select_related('organization', 'user', 'scope_reviewed_by')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    return qs


def _key_or_404(request, pk):
    """The unrestricted key `pk` if the viewer manages its customer."""
    api_key = get_object_or_404(_visible_legacy_keys(request.user), pk=pk)
    # Re-check against the live permission at the key's customer.
    if not _can_manage_org_keys(request.user, api_key.organization):
        raise Http404
    return api_key


def _iso(value):
    return value.isoformat() if value else None


@login_required
def legacy_key_list(request):
    keys = list(_visible_legacy_keys(request.user).prefetch_related('usage'))
    pol = legacy_keys.policy()
    state = legacy_keys.retirement_state(pol)
    show = request.GET.get('show', '')
    rows = []
    for key in keys:
        usage = sorted(key.usage.all(), key=lambda u: u.last_seen_at, reverse=True)
        code, label = legacy_keys.review_status(key, pol)
        overdue = legacy_keys.review_overdue(key, pol)
        if show == 'overdue' and not overdue:
            continue
        if show == 'active' and not (key.is_active and not key.is_expired):
            continue
        clients = legacy_keys.clients([{'last_user_agent': u.last_user_agent, 'last_ip': u.last_ip,
                                        'last_seen_at': u.last_seen_at} for u in usage])[:3]
        resources_seen = sorted({key_resources.RESOURCE_LABELS.get(u.resource, 'Undeclared endpoint')
                                 for u in usage})
        rows.append({'key': key, 'review_code': code, 'review_label': label, 'overdue': overdue,
                     'clients': clients, 'resources_seen': resources_seen,
                     'calls': sum(u.count for u in usage)})
    active = [k for k in keys if k.is_active and not k.is_expired]
    return render(request, 'api/legacy_keys.html', {
        'rows': rows, 'show': show, 'policy': pol, 'state': state,
        'retire_at': legacy_keys.retire_at(pol),
        'total': len(keys), 'active_count': len(active),
        'overdue_count': sum(1 for k in active if legacy_keys.review_overdue(k, pol)),
        'is_superuser': request.user.is_superuser,
        'retire_choices': APIKeyPolicy.RETIRE_CHOICES,
    })


@login_required
def legacy_key_detail(request, pk):
    """Observed usage, the suggested scopes and the approval form."""
    api_key = _key_or_404(request, pk)
    pol = legacy_keys.policy()
    usage = legacy_keys.observed_usage(api_key)
    suggested, undeclared = legacy_keys.suggest_scopes(usage)
    code, label = legacy_keys.review_status(api_key, pol)
    rows = [(value, lbl, help_text, suggested.get(value, key_resources.NONE))
            for value, lbl, help_text in key_resources.RESOURCES]
    return render(request, 'api/legacy_key_detail.html', {
        'api_key': api_key, 'usage': usage, 'clients': legacy_keys.clients(usage),
        'suggested': suggested, 'suggested_summary': key_resources.summary(suggested),
        'undeclared': undeclared, 'resource_rows': rows, 'review_code': code, 'review_label': label,
        'overdue': legacy_keys.review_overdue(api_key, pol), 'policy': pol,
        'state': legacy_keys.retirement_state(pol), 'retire_at': legacy_keys.retire_at(pol),
        'expiry_choices': key_lifecycle.EXPIRY_CHOICES,
        'grace_choices': key_lifecycle.GRACE_CHOICES,
        'can_rotate': (api_key.user_id == request.user.pk or request.user.is_superuser)
                      and api_key.is_active and not api_key.is_expired,
        'history_days': legacy_keys.AUDIT_HISTORY_DAYS,
    })


@login_required
@require_POST
def legacy_key_migrate(request, pk):
    """Approve resource scopes for an unrestricted key (guided migration)."""
    api_key = _key_or_404(request, pk)
    if request.POST.get('approve') != '1':
        messages.error(request, 'Tick "I reviewed these resources" to approve the change.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    try:
        scopes = key_resources.parse(request.POST)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    usage = legacy_keys.observed_usage(api_key)
    suggested, undeclared = legacy_keys.suggest_scopes(usage)
    before = api_key.resource_scopes
    try:
        with transaction.atomic():
            locked = APIKey.objects.select_for_update().get(pk=api_key.pk)
            if locked.resource_scopes is not None:
                messages.info(request, 'This key was already limited to resources.')
                return redirect('api:legacy_key_list')
            require_audit('api_key_scope_migrate', request=request, user=request.user, action='update',
                          organization=api_key.organization, object_type='APIKey', object_id=api_key.pk,
                          object_repr=str(api_key)[:200],
                          description=f'API key {api_key.key_prefix}… limited to resources '
                                      f'(was unrestricted)',
                          extra_data={'before': before, 'after': scopes, 'suggested': suggested,
                                      'matched_suggestion': scopes == suggested,
                                      'undeclared_routes_seen': undeclared[:20],
                                      'key_owner': api_key.user.username})
            locked.resource_scopes = scopes
            locked.save(update_fields=['resource_scopes', 'updated_at'])
    except AuditUnavailable:
        messages.error(request, UNAVAILABLE_MESSAGE + ' Nothing was changed.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    messages.success(request, f'API key "{api_key.name}" is now limited to the resources you approved.')
    return redirect('api:legacy_key_list')


@login_required
@require_POST
def legacy_key_review(request, pk):
    """Confirm an unrestricted key should stay unrestricted for now."""
    api_key = _key_or_404(request, pk)
    note = (request.POST.get('note') or '').strip()[:500]
    if len(note) < REVIEW_NOTE_MIN:
        messages.error(request, 'Say why this key needs every resource '
                                f'(at least {REVIEW_NOTE_MIN} characters).')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    from django.utils import timezone
    now = timezone.now()
    before = {'reviewed_at': _iso(api_key.scope_reviewed_at),
              'reviewed_by': api_key.scope_reviewed_by.username if api_key.scope_reviewed_by else None,
              'note': api_key.scope_review_note}
    try:
        with transaction.atomic():
            require_audit('api_key_scope_review', request=request, user=request.user, action='update',
                          organization=api_key.organization, object_type='APIKey', object_id=api_key.pk,
                          object_repr=str(api_key)[:200],
                          description=f'API key {api_key.key_prefix}… reviewed: stays unrestricted',
                          extra_data={'before': before,
                                      'after': {'reviewed_at': now.isoformat(),
                                                'reviewed_by': request.user.username, 'note': note}})
            api_key.scope_reviewed_at, api_key.scope_reviewed_by = now, request.user
            api_key.scope_review_note = note
            api_key.save(update_fields=['scope_reviewed_at', 'scope_reviewed_by', 'scope_review_note',
                                        'updated_at'])
    except AuditUnavailable:
        messages.error(request, UNAVAILABLE_MESSAGE + ' Nothing was changed.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    messages.success(request, f'Review recorded. The next one is due in {legacy_keys.policy().review_days} days.')
    return redirect('api:legacy_key_list')


@login_required
@require_POST
def legacy_key_expiry(request, pk):
    """Set (or clear) the expiry of an unrestricted key."""
    api_key = _key_or_404(request, pk)
    try:
        expires_at = key_lifecycle.parse_expiry(request.POST.get('expiry'), request.POST.get('expiry_date'),
                                                api_key.expires_at)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    if expires_at == api_key.expires_at:
        messages.info(request, 'The expiry did not change.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    before = api_key.expires_at
    try:
        with transaction.atomic():
            require_audit('api_key_expiry', request=request, user=request.user, action='update',
                          organization=api_key.organization, object_type='APIKey', object_id=api_key.pk,
                          object_repr=str(api_key)[:200],
                          description=f'API key {api_key.key_prefix}… expiry changed',
                          extra_data={'before': _iso(before), 'after': _iso(expires_at)})
            api_key.expires_at = expires_at
            api_key.save(update_fields=['expires_at', 'updated_at'])
    except AuditUnavailable:
        messages.error(request, UNAVAILABLE_MESSAGE + ' Nothing was changed.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    messages.success(request, 'Expiry saved.' if expires_at else 'Expiry removed.')
    return redirect('api:legacy_key_detail', pk=api_key.pk)


@login_required
@require_POST
def legacy_key_rotate(request, pk):
    """Replace an unrestricted key with a new secret (shown once). As on the
    key page, only its owner or a superuser: the secret acts as the owner."""
    api_key = _key_or_404(request, pk)
    if api_key.user_id != request.user.pk and not request.user.is_superuser:
        messages.error(request, 'Only the owner of this API key or a superuser can rotate it.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    if not api_key.is_active or api_key.is_expired:
        messages.error(request, 'This key is inactive or expired; create a new key instead.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    grace = request.POST.get('grace', '24')
    if grace not in dict(key_lifecycle.GRACE_CHOICES):
        grace = '24'
    try:
        new_key, plaintext = key_lifecycle.rotate(api_key, request.user, int(grace), request=request)
    except AuditUnavailable:
        messages.error(request, UNAVAILABLE_MESSAGE + ' The key was not rotated.')
        return redirect('api:legacy_key_detail', pk=api_key.pk)
    response = render(request, 'api/apikey_created.html', {
        'api_key': new_key, 'plaintext_key': plaintext, 'rotated_from': api_key})
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@require_POST
def legacy_key_policy(request):
    """Install policy: review interval and retirement (superusers only)."""
    if not request.user.is_superuser:
        raise PermissionDenied('Only superusers change the API key policy.')
    pol = APIKeyPolicy.get()
    errors = []
    raw_days = (request.POST.get('review_days') or '').strip()
    if not raw_days.isdigit() or not (legacy_keys.REVIEW_DAYS_MIN <= int(raw_days) <= legacy_keys.REVIEW_DAYS_MAX):
        errors.append(f'Review every: a whole number of days from {legacy_keys.REVIEW_DAYS_MIN} '
                      f'to {legacy_keys.REVIEW_DAYS_MAX}.')
    mode = request.POST.get('retirement_mode', APIKeyPolicy.RETIRE_OFF)
    if mode not in dict(APIKeyPolicy.RETIRE_CHOICES):
        errors.append('Choose a retirement mode.')
    retire_on = None
    if mode == APIKeyPolicy.RETIRE_SCHEDULED:
        from django.utils import timezone
        try:
            retire_on = datetime.strptime((request.POST.get('retire_on') or '').strip(), '%Y-%m-%d').date()  # noqa: DTZ007 - a calendar date, no instant (117.137)
        except ValueError:
            errors.append('Enter the retirement date as YYYY-MM-DD.')
        else:
            if retire_on <= timezone.localdate() and retire_on != pol.retire_on:
                errors.append('The retirement date must be in the future, so callers get a warning period.')
    active = legacy_keys.legacy_keys().filter(is_active=True).count()
    if not errors and mode == APIKeyPolicy.RETIRE_SCHEDULED and active and request.POST.get('confirm') != '1':
        errors.append(f'{active} active unrestricted key(s) will be refused from that date. '
                      'Tick the confirmation to schedule it.')
    if errors:
        for msg in errors:
            messages.error(request, msg)
        return redirect('api:legacy_key_list')
    before = {'review_days': pol.review_days, 'retirement_mode': pol.retirement_mode,
              'retire_on': _iso(pol.retire_on)}
    after = {'review_days': int(raw_days), 'retirement_mode': mode, 'retire_on': _iso(retire_on)}
    if before == after:
        messages.info(request, 'Nothing changed.')
        return redirect('api:legacy_key_list')
    try:
        with transaction.atomic():
            require_audit('api_key_policy', request=request, user=request.user, action='update',
                          object_type='APIKeyPolicy', object_id=1, object_repr='API key policy',
                          description='Policy for unrestricted API keys changed',
                          extra_data={'before': before, 'after': after, 'active_unrestricted_keys': active})
            pol.review_days, pol.retirement_mode, pol.retire_on = int(raw_days), mode, retire_on
            pol.updated_by = request.user
            pol.save()
    except AuditUnavailable:
        messages.error(request, UNAVAILABLE_MESSAGE + ' Nothing was changed.')
        return redirect('api:legacy_key_list')
    messages.success(request, 'API key policy saved.')
    return redirect('api:legacy_key_list')
