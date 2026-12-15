"""Vault -> Vault Security dashboard (roadmap 151.20, WP-14).

One read-only page that summarises the state of the vault's security
controls: legacy versus root-key mode and the recovery kit, the encryption
format mix of stored entries, classifications, pending approvals, grants and
checkouts, detection rules and open incidents, lockdowns, hardware-key mode,
multi-factor coverage, audit chain verification and key rotation jobs.

Counts, states, key id labels and timestamps only (vault.security_summary):
never a secret, ciphertext, key, fingerprint or anything derived from one.
Every change is made on the page each section links to, with that page's own
permission, confirmation, step-up and audit.

Who: ``vault_security_view`` or ``_admin`` install-wide sees everything; MSP
staff holding it at some customers see those customers' figures only.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .security_summary import summary, viewer_scope


@login_required
@never_cache
@require_GET
def security_dashboard(request):
    scope = viewer_scope(request.user)
    if scope is None:
        raise PermissionDenied("You don't have permission to view the Vault Security dashboard.")
    data = summary(request.user, scope)
    return render(request, 'vault/security/dashboard.html', {
        's': data,
        'install': data['install'],
        'is_superuser': request.user.is_superuser,
    })
