"""High-security (client-side encrypted) vault pages and JSON endpoints — roadmap 151.16 / 151.17 / 151.19.

Every endpoint is session-only (the browser is the only client that can do the
cryptography), POSTs are CSRF-protected JSON, every answer is ``no-store``, and
every decision about an entry goes through ``vault.policy.decide()`` (in
``vault.hostproof``). Pages carry a tighter Content-Security-Policy
(``HOST_PROOF_CSP``: scripts only from this server or the per-request nonce,
network only to this server, no frames, no plugins, no base or form
retargeting) and load their code from ``static/vault/hp/``.
"""
from __future__ import annotations

import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from audit.guard import AuditUnavailable
from core.middleware import get_request_organization

from . import hostproof as hp
from .disclosure import (
    ApprovalAlreadyUsedError, DisclosureAuditError, DisclosureReadError, has_session_auth, no_store,
)
from .models import Password
from .models_hostproof import ProtectedSecret, VaultRecoveryKey, VaultUserKeypair
from .permissions import RevealDenied, denial_body

MAX_BODY = 256 * 1024


def host_proof_csp_policy():
    from django.conf import settings
    from django.utils.csp import CSP
    policy = dict(getattr(settings, 'CSP_POLICY', {}))
    policy.update({
        'connect-src': [CSP.SELF],
        'frame-src': [CSP.NONE],
        'frame-ancestors': [CSP.NONE],
        'object-src': [CSP.NONE],
        'base-uri': [CSP.NONE],
        'form-action': [CSP.SELF],
        'worker-src': [CSP.NONE],
    })
    return policy


def host_proof_page(view_func):
    """Session-only, no-store, HOST_PROOF_CSP."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not has_session_auth(request):
            raise PermissionDenied('High-security vault pages need a browser session.')
        response = view_func(request, *args, **kwargs)
        from django.conf import settings
        if getattr(settings, 'CSP_ENABLED', True):
            from core.csp_middleware import build_csp_header
            header, value, extra = build_csp_header(request, response, policy=host_proof_csp_policy())
            if value:
                response[header] = value
                for name, val in extra.items():
                    response[name] = val
        return no_store(response)
    return login_required(wrapper)


def _json_body(request):
    if len(request.body or b'') > MAX_BODY:
        raise hp.HostProofError('Request too large.', status=413)
    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        raise hp.HostProofError('Malformed JSON.') from None
    if not isinstance(data, dict):
        raise hp.HostProofError('Malformed JSON.')
    return data


def json_endpoint(view_func):
    """Session-only JSON endpoint: errors become {error, code} with a status,
    never a stack trace or a submitted value; every answer is no-store."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not has_session_auth(request):
            return no_store(JsonResponse({'error': 'A browser session is required.', 'code': 'session_required'},
                                         status=403))
        try:
            response = view_func(request, *args, **kwargs)
        except hp.HostProofError as exc:
            response = JsonResponse({'error': str(exc), 'code': exc.code}, status=exc.status)
        except RevealDenied as denial:
            response = JsonResponse(denial_body(denial), status=denial.status)
        except ApprovalAlreadyUsedError:
            # A concurrent fetch spent the single-use approval first: nothing
            # was recorded or delivered for this one (not an audit outage).
            response = JsonResponse({'error': 'Your approval was already used. Request a new one to open this '
                                              'entry again.', 'code': 'approval_already_used'}, status=403)
        except (AuditUnavailable, DisclosureAuditError):
            response = JsonResponse({'error': 'This could not be recorded in the audit log, so nothing was '
                                              'changed or shown. Try again shortly.', 'code': 'audit_unavailable'},
                                    status=503)
        except DisclosureReadError:
            response = JsonResponse({'error': 'The entry could not be read.', 'code': 'read_failed'}, status=500)
        return no_store(response)
    return login_required(wrapper)


def _entry(request, pk):
    """The entry, found the way every other vault view finds it (selected
    customer or Global View, personal entries for their owner only)."""
    from .views import _lookup_password
    password, _global = _lookup_password(request, pk)
    return password


# --- pages -----------------------------------------------------------------------

@host_proof_page
@require_GET
def keys_page(request):
    keypair = hp.active_keypair(request.user)
    recovery = hp.active_recovery_key()
    return render(request, 'vault/hostproof/keys.html', {
        'keypair': keypair,
        'recovery_key': recovery,
        'protected_count': Password.objects.filter(protection='host_proof',
                                                   protected_secret__keys__recipient=request.user,
                                                   protected_secret__keys__revoked_at__isnull=True)
                                           .distinct().count(),
    })


@host_proof_page
@require_GET
def entry_page(request, pk):
    password = _entry(request, pk)
    _access, decision = hp._decide(request, 'view_metadata', password)
    if not decision.allowed:
        raise Http404
    secret = ProtectedSecret.objects.filter(password=password).first()
    _a, write_decision = hp._decide(request, 'hp_write', password) if password.protection == 'server' \
        else (None, None)
    is_protected = password.protection == 'host_proof'
    entry_data = {
        'protected': is_protected,
        'record_uuid': str(password.record_uuid),
        'organization_id': password.organization_id,
        'has_totp': bool(password.otp_secret),
        'has_license_key': bool(password.license_key),
        'has_secure_notes': bool(password.encrypted_notes),
        # Metadata already shown on the entry page; carried into the ciphertext when chosen.
        'metadata': {} if is_protected else {m: getattr(password, m) or '' for m in hp.PROTECTABLE_METADATA},
    }
    return render(request, 'vault/hostproof/entry.html', {
        'entry_data': entry_data,
        'protectable': hp.PROTECTABLE_METADATA,
        'password': password,
        'secret': secret,
        'is_protected': is_protected,
        'can_protect': write_decision is not None and write_decision.allowed,
        'protect_refusal': (write_decision.reason if write_decision is not None and not write_decision.allowed
                            else ''),
        'keypair': hp.active_keypair(request.user),
    })


@host_proof_page
@require_GET
def new_page(request):
    org = get_request_organization(request)
    if org is None:
        return render(request, 'vault/hostproof/new.html', {'organization': None}, status=400)
    _access, decision = _decide_create(request, org)
    if not decision.allowed:
        raise PermissionDenied(decision.reason)
    return render(request, 'vault/hostproof/new.html', {
        'organization': org, 'keypair': hp.active_keypair(request.user),
        'password_types': Password.PASSWORD_TYPES,
    })


def _decide_create(request, org):
    from .policy import AccessRequest, decide
    access = AccessRequest(user=request.user, request=request, channel='web', action='create',
                           organization_id=org.pk)
    return access, decide(access)


@host_proof_page
@require_GET
def recovery_page(request):
    from .policy_state import can_admin_vault_security
    if not can_admin_vault_security(request.user, None):
        raise PermissionDenied('Only an install-wide vault security administrator can manage recovery.')
    keypairs = (VaultUserKeypair.objects.filter(status='active').select_related('user', 'recovery_key')
                .order_by('user__username'))
    latest = VaultRecoveryKey.objects.order_by('-version').first()
    return render(request, 'vault/hostproof/recovery.html', {
        'recovery_key': hp.active_recovery_key(),
        'next_version': (latest.version + 1) if latest else 1,
        'retired_keys': VaultRecoveryKey.objects.filter(status='retired').order_by('-version'),
        'keypairs': keypairs,
    })


# --- JSON: key pairs ------------------------------------------------------------------

@require_GET
@json_endpoint
def state(request):
    """The unlock state (151.14 lockdown semantics kept) and, for the signed-in
    user, their encrypted key record and the recovery key's public half."""
    from .views_lockdown import hostproof_lock_state
    lock_state, reason, generation = hostproof_lock_state(request)
    keypair = hp.active_keypair(request.user)
    recovery = hp.active_recovery_key()
    latest = VaultUserKeypair.objects.filter(user=request.user).order_by('-version').first()
    body = {
        'state': lock_state, 'reason': reason, 'policy_generation': generation,
        'user_id': request.user.pk,
        'enrolled': keypair is not None,
        'next_version': (latest.version + 1) if latest else 1,
        'keypair': hp.keypair_private_record(keypair) if keypair is not None and lock_state == 'unlocked' else None,
        'recovery_key': ({'version': recovery.version, 'public_key': recovery.public_key,
                          'fingerprint': recovery.fingerprint} if recovery else None),
        'min_iterations': hp.PBKDF2_MIN_ITERATIONS,
    }
    return JsonResponse(body)


@require_POST
@json_endpoint
def enrol(request):
    keypair = hp.enrol(request, _json_body(request))
    return JsonResponse({'ok': True, 'version': keypair.version, 'fingerprint': keypair.fingerprint})


@require_POST
@json_endpoint
def rewrap(request):
    keypair = hp.rewrap(request, _json_body(request))
    return JsonResponse({'ok': True, 'version': keypair.version})


# --- JSON: entries -------------------------------------------------------------------

@require_POST
@json_endpoint
def entry_fetch(request, pk):
    # POST (CSRF-checked), not GET: a fetch is a disclosure that spends a
    # single-use approval, writes the disclosure audit row and feeds the
    # detection counters. As a GET a cross-site link (SameSite=Lax sends the
    # session cookie on top-level navigations) could do all three for the
    # signed-in user (audit 2026-12-16, roadmap 117.141).
    return JsonResponse(hp.fetch(request, _entry(request, pk)))


@require_GET
@json_endpoint
def entry_recipients(request, pk):
    password = _entry(request, pk)
    _access, decision = hp._decide(request, 'view_metadata', password)
    if not decision.allowed:
        raise hp.HostProofError(decision.reason, status=decision.status, code=decision.code)
    return JsonResponse({'recipients': hp.recipients(password), 'record_uuid': str(password.record_uuid),
                         'organization_id': password.organization_id})


@require_POST
@json_endpoint
def entry_protect(request, pk):
    secret = hp.stage_protection(request, _entry(request, pk), _json_body(request))
    return JsonResponse({'ok': True, 'status': secret.status})


@require_POST
@json_endpoint
def entry_confirm(request, pk):
    secret = hp.confirm_protection(request, _entry(request, pk), _json_body(request))
    return JsonResponse({'ok': True, 'status': secret.status})


@require_POST
@json_endpoint
def entry_write(request, pk):
    secret = hp.write(request, _entry(request, pk), _json_body(request))
    return JsonResponse({'ok': True, 'item_key_version': secret.item_key_version})


@require_POST
@json_endpoint
def entry_share(request, pk):
    keypair = hp.share(request, _entry(request, pk), _json_body(request))
    return JsonResponse({'ok': True, 'user_id': keypair.user_id})


@require_POST
@json_endpoint
def entry_unshare(request, pk):
    secret = hp.unshare(request, _entry(request, pk), _json_body(request))
    return JsonResponse({'ok': True, 'rekey_required': secret.rekey_required})


@require_POST
@json_endpoint
def entry_create(request):
    org = get_request_organization(request)
    if org is None:
        raise hp.HostProofError('Select a customer first.', code='no_organization')
    password = hp.create_protected(request, org, _json_body(request))
    from django.urls import reverse
    return JsonResponse({'ok': True, 'id': password.pk,
                         'url': reverse('vault:hp_entry', args=[password.pk])})


@require_GET
@json_endpoint
def new_entry_recipients(request):
    """Possible recipients of a new entry in the selected customer."""
    org = get_request_organization(request)
    if org is None:
        raise hp.HostProofError('Select a customer first.', code='no_organization')
    probe = Password(organization=org, title='')
    return JsonResponse({'recipients': hp.recipients(probe, secret=None), 'organization_id': org.pk})


# --- JSON: recovery -----------------------------------------------------------------

@require_POST
@json_endpoint
def recovery_key_create(request):
    key = hp.create_recovery_key(request, _json_body(request))
    return JsonResponse({'ok': True, 'version': key.version, 'fingerprint': key.fingerprint})


@require_POST
@json_endpoint
def recovery_key_retire(request):
    hp.retire_recovery_key(request)
    return JsonResponse({'ok': True})


@json_endpoint
def recovery_user(request, user_id):
    if request.method == 'GET':
        return JsonResponse(hp.recovery_wrap_for(request, user_id))
    if request.method == 'POST':
        keypair = hp.recovery_reset(request, user_id, _json_body(request))
        return JsonResponse({'ok': True, 'version': keypair.version})
    return JsonResponse({'error': 'Method not allowed'}, status=405)

