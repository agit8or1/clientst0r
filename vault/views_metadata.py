"""Vault -> Metadata protection (roadmap 151.17).

Shows which metadata of standard vault entries is stored in clear or encrypted
(counts only, vault.metadata_report) and lets an install-wide
``vault_security_admin`` with a confirmed identity choose what new writes
encrypt: notes (then not searchable) and usernames / connection details (then
exact-match search through a blind index). Existing entries are converted only
from the server console with ``manage.py vault_protect_metadata`` (dry run first).
"""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters

from audit.guard import AuditUnavailable, audited_change, require_audit

from . import metadata
from .metadata_report import build_report
from .models_metadata import VaultMetadataPolicy
from .policy_state import can_admin_vault_security, can_view_vault_security
from .views_keys import _fresh_auth

FIELD_LABELS = {
    'username': 'Username',
    'database_host': 'Database host',
    'database_name': 'Database name',
    'ssh_host': 'SSH host',
    'email_server': 'Email server',
    'domain': 'Windows / AD domain',
}


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
@audited_change('vault_metadata_policy_change')
def metadata_policy(request):
    if not can_view_vault_security(request.user, None):
        raise PermissionDenied("You don't have permission to view vault metadata protection.")
    can_admin = can_admin_vault_security(request.user, None)
    if request.method == 'POST':
        return _save_metadata_policy(request, can_admin)
    from .views_lockdown import STEP_UP_SECONDS
    policy = VaultMetadataPolicy.objects.filter(pk=1).first()
    enc = metadata.encrypted_fields()
    return render(request, 'vault/security/metadata.html', {
        'can_admin': can_admin,
        'policy': policy,
        'notes_encrypted': metadata.NOTES_FIELD in enc,
        'fields': [{'name': f, 'label': FIELD_LABELS[f], 'encrypted': f in enc} for f in metadata.INDEXED_FIELDS],
        'report': build_report(),
        'step_up_seconds': STEP_UP_SECONDS,
    })


def _save_metadata_policy(request, can_admin):
    """POST of metadata_policy: install-wide administrator, fresh identity confirmation, audited change."""
    if not can_admin:
        raise PermissionDenied('Only an install-wide vault security administrator can change this.')
    err = _fresh_auth(request)
    if err:
        messages.error(request, err)
        return redirect(reverse('vault:metadata_policy'))
    notes = request.POST.get('notes_encrypted') == 'on'
    fields = sorted(f for f in request.POST.getlist('encrypted_fields') if f in metadata.INDEXED_FIELDS)
    try:
        with transaction.atomic():
            row, _ = VaultMetadataPolicy.objects.select_for_update().get_or_create(pk=1)
            before = {'notes_encrypted': row.notes_encrypted, 'encrypted_fields': sorted(row.encrypted_fields or [])}
            row.notes_encrypted, row.encrypted_fields, row.updated_by = notes, fields, request.user
            row.save()
            from .generation import bump_policy_generation
            bump_policy_generation()
            require_audit('vault_metadata_policy', request=request, user=request.user, action='update',
                          object_type='vault_metadata', object_id=row.pk, object_repr='Vault metadata policy',
                          description=('Vault metadata protection changed: notes '
                                       + ('encrypted' if notes else 'in clear') + '; encrypted with blind index: '
                                       + (', '.join(fields) or 'none')),
                          extra_data={'channel': 'web', 'event_class': 'vault', 'before': before,
                                      'after': {'notes_encrypted': notes, 'encrypted_fields': fields}})
    except AuditUnavailable:
        messages.error(request, 'This could not be recorded in the audit log, so nothing was changed.')
        return redirect(reverse('vault:metadata_policy'))
    metadata.clear_cache()
    messages.success(request, 'Saved. New and edited entries follow it from now on; convert existing entries '
                              'from the server console with manage.py vault_protect_metadata.')
    return redirect(reverse('vault:metadata_policy'))
