"""Policy pages of Cryptographic Security (158)."""
from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from tech_access.protected import confirm_identity

from . import access, audit, policies, sources, switches
from .models import SourceCheck, StandardVersion

MANAGE, IMPORT, APPROVE = 'crypto_manage_policies', 'crypto_manage_standards', 'crypto_approve_standards'


class _PolicyFile(forms.Form):
    file = forms.FileField(label='Policy file (JSON)', widget=forms.FileInput(attrs={'class': 'form-control'}))


def _may(request, perm):
    if not access.can_manage_install(request.user, perm):
        raise PermissionDenied('This needs a permission you do not hold for every customer.')


def _error(request, exc):
    messages.error(request, exc.messages[0] if isinstance(exc, ValidationError) else str(exc))


def _import(request):
    _may(request, IMPORT)
    form = _PolicyFile(request.POST, request.FILES)
    if not form.is_valid():
        raise ValidationError('Choose a file.')
    with transaction.atomic():
        row = policies.offer(form.cleaned_data['file'].read(policies.MAX_BYTES + 1), request.user)
        audit.record(request, 'create', row, 'Policy imported for review', event='crypto_policy_imported')
    return redirect('crypto_security:policy_detail', pk=row.pk)


def _choose(request):
    with transaction.atomic():
        row = policies.choose(request.POST.get('profile', ''), request.user)
        audit.record(request, 'update', row, f'Default policy set to {row.profile_key}', event='crypto_policy_chosen')
    messages.success(request, 'Saved. The next assessment uses it.')
    return redirect('crypto_security:policies')


def _seen(request):
    _may(request, IMPORT)
    pk = request.POST.get('source', '')
    with transaction.atomic():
        row = get_object_or_404(SourceCheck, pk=pk if pk.isdigit() else 0)
        sources.seen(row, request.user)
        audit.record(request, 'update', row, 'Changed official source read', event='crypto_source_read')
    return redirect('crypto_security:policies')


ACTIONS = {'import': _import, 'seen': _seen}


@access.require_install_perm(MANAGE)
def policy_list(request):
    policies.sync()
    if request.method == 'POST':
        try:
            return ACTIONS.get(request.POST.get('action'), _choose)(request)
        except ValidationError as exc:
            _error(request, exc)
            return redirect('crypto_security:policies')
    rows = [{'version': row, 'profile': policies.load(row)} for row in StandardVersion.objects.select_related('decided_by')]
    for row in rows:
        row['stale'] = row['version'].status == StandardVersion.ACTIVE and policies.stale(row['profile'])
    return render(request, 'crypto_security/policies.html', {
        'rows': rows, 'form': _PolicyFile(), 'usable': policies.usable(), 'default': policies.key_for(),
        'sources': sources.rows(), 'checks_on': switches.feature_enabled('standards_updates_enabled'),
        'can_import': access.can_manage_install(request.user, IMPORT)})


@access.require_install_perm(MANAGE)
def policy_detail(request, pk):
    row = get_object_or_404(StandardVersion.objects.select_related('decided_by', 'created_by'), pk=pk)
    if request.method == 'POST':
        return _review(request, row)
    waiting = row.status in (StandardVersion.PROPOSED, StandardVersion.SUPERSEDED)
    return render(request, 'crypto_security/policy_detail.html', {
        'row': row, 'profile': policies.load(row), 'impact': policies.impact(row) if waiting else None,
        'can_approve': access.can_manage_install(request.user, APPROVE)})


def _review(request, row):
    """Approve, reject or bring back a version, with the password."""
    _may(request, APPROVE)
    back = redirect('crypto_security:policy_detail', pk=row.pk)
    action, note = request.POST.get('action'), request.POST.get('note', '').strip()
    error = '' if action == 'reject' else confirm_identity(request)
    if error:
        messages.error(request, error)
        return back
    try:
        with transaction.atomic():
            row = (policies.roll_back(row, request.user, note) if action == 'restore' else
                   policies.decide(row, request.user, action == 'approve', note))
            audit.record(request, 'update', row, f'Policy version {row.status}', event=f'crypto_policy_{row.status}')
    except (ValidationError, PermissionDenied) as exc:
        _error(request, exc)
    return back


@access.require_org_perm(MANAGE)
def customer_policy(request, org_id):
    org = request.crypto_org
    if request.method == 'POST':
        try:
            with transaction.atomic():
                row = policies.choose(request.POST.get('profile', ''), request.user, org)
                audit.record(request, 'update', row, f'Customer policy set to {row.profile_key}',
                             event='crypto_policy_chosen', organization=org)
        except ValidationError as exc:
            _error(request, exc)
        else:
            messages.success(request, 'Saved. The next assessment uses it.')
            return redirect('crypto_security:customer', org_id=org_id)
    return render(request, 'crypto_security/customer_policy.html', {
        'org': org, 'usable': policies.usable(), 'current': policies.key_for(org), 'profile': policies.profile_for(org)})
