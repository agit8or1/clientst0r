"""Keeping and deleting data, and the health page (158)."""
from __future__ import annotations

import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.guard import audited_export
from tech_access.protected import confirm_identity

from . import access, audit, health, retention
from .forms import RetentionForm
from .models import CryptoSecuritySettings, ScopeSwitch

KEEP, DELETE = 'crypto_manage_retention', 'crypto_delete_data'


@access.require_install_perm(KEEP)
def retention_view(request):
    """The periods, and what the next run would delete."""
    conf = CryptoSecuritySettings.get()
    before = {name: getattr(conf, name) for name in RetentionForm.Meta.fields}
    form = RetentionForm(request.POST or None, instance=conf)
    if request.method == 'POST' and form.is_valid():
        # Only starting to delete needs the password; keeping longer doesn't.
        error = confirm_identity(request) if form.cleaned_data['cleanup_enabled'] and form.has_changed() else ''
        if error:
            messages.error(request, error)
            return redirect('crypto_security:retention')
        with transaction.atomic():
            conf = form.save(commit=False).save_only(before)
            audit.record(request, 'update', conf, 'Periods for keeping data changed', event='crypto_retention_changed',
                         changes=audit.diff(before, {name: getattr(conf, name) for name in before}))
        messages.success(request, 'Saved.')
        return redirect('crypto_security:retention')
    return render(request, 'crypto_security/retention.html', {
        'form': form, 'conf': CryptoSecuritySettings.get(), 'rows': retention.preview()})


@access.require_install_perm(access.SETTINGS_PERM)
def health_view(request):
    return render(request, 'crypto_security/health.html', {'parts': health.report()})


@access.require_install_perm(access.SETTINGS_PERM)
@audited_export('crypto_health_export', object_type='crypto_security.CryptoSecuritySettings', own_entry=True)
def health_export(request):
    """The same figures as a file: no names of customers, people or devices."""
    audit.record(request, 'export', CryptoSecuritySettings.get(), 'Health figures downloaded', event='crypto_health_exported')
    body = json.dumps({'made_at': timezone.now(), **health.report()}, cls=DjangoJSONEncoder, indent=2)
    response = HttpResponse(body, content_type='application/json')
    response['Content-Disposition'] = 'attachment; filename="cryptographic-security-health.json"'
    response['Cache-Control'] = 'no-store, private'
    return response


# --- one customer ------------------------------------------------------------------

def _delete(request, org):
    """An error, or '' after deleting."""
    if request.POST.get('name', '').strip() != org.name:
        return 'Type the name of the customer exactly as shown.'
    error = confirm_identity(request)
    if error:
        return error
    try:
        with transaction.atomic():
            gone = retention.remove_customer(org)
            audit.record(request, 'delete', org, 'Every cryptographic record of a customer was deleted', event='crypto_customer_data_deleted',
                         organization=org, changes={'deleted': gone})
    except ValidationError as exc:
        return exc.messages[0]
    return ''


@access.require_org_perm(KEEP)
def customer_data(request, org_id):
    """What is stored about a customer, and deleting all of it."""
    org, may_delete = request.crypto_org, access.has_perm(request.user, request.crypto_org, DELETE)
    if request.method == 'POST':
        if not may_delete:
            raise PermissionDenied('This needs the permission to delete data.')
        error = _delete(request, org)
        if error:
            messages.error(request, error)
            return redirect('crypto_security:customer_data', org_id=org_id)
        messages.success(request, 'Deleted.')
        return redirect('crypto_security:customer', org_id=org_id)
    return render(request, 'crypto_security/customer_data.html', {
        'org': org, 'rows': retention.owned(org), 'may_delete': may_delete,
        'can_export': access.has_perm(request.user, org, 'crypto_export'),
        'switch': ScopeSwitch.objects.filter(organization=org, site_key=0).first()})


@access.require_org_perm(KEEP)
@require_POST
def customer_hold(request, org_id):
    """Legal hold on or off. Ending one needs the password."""
    org, on = request.crypto_org, request.POST.get('action') == 'hold'
    reason, back = request.POST.get('reason', '').strip()[:300], redirect('crypto_security:customer_data', org_id=org_id)
    error = ('' if reason else 'Write down the reason.') if on else confirm_identity(request)
    if error:
        messages.error(request, error)
        return back
    with transaction.atomic():
        row, _new = ScopeSwitch.objects.update_or_create(organization=org, site_key=0, defaults={'on_hold': on, 'hold_reason': reason})
        audit.record(request, 'update', row, f'Hold {"placed" if on else "ended"}: {reason}', event='crypto_hold_changed')
    return back
