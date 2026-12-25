"""
Browser-extension API endpoints (Phase 28).

These views are the server-side surface for the WebExtension binary
(separate codebase, distributed via Chrome / Firefox / Edge stores). They
all use bearer-token auth except token-issue / token-list / token-revoke
which require the user's Django session (the extension can only get a
token by being signed in to the app first).
"""
import json
from urllib.parse import urlparse

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from accounts.permission_utils import filter_by_org_perm
from audit.models import AuditLog
from core.client_ip import get_client_ip
from .extension_auth import extension_auth_required
from .models import Password, WebExtensionAuthToken
from .permissions import RevealDenied, denial_body, gate_reveal
from .disclosure import DisclosureAuditError, DisclosureReadError, disclose, no_store


# ---------------------------------------------------------------------------
# Token lifecycle — session-authed (the user issues / revokes from the app)
# ---------------------------------------------------------------------------


TOKEN_ISSUE_RATE = '10/h'


@login_required
@require_http_methods(['POST'])
@ratelimit(group='vault.extension_token_issue', key='user', rate=TOKEN_ISSUE_RATE, method='POST', block=True)
def token_issue(request):
    """
    Issue a new browser-extension auth token for the current user.

    POST body (JSON or form-encoded):
      * label (str, optional) — user-friendly label
      * organization_id (int, optional) — pin to a specific org
      * ttl_days (int, optional) — override default TTL (capped at 90)

    Since 151.5 (INVENTORY G-08) issuing needs a fresh identity confirmation
    in this session (step-up, `vault:confirm_identity`), the
    `vault_extension_use` permission (in the pinned customer, or in at least
    one customer), a customer the user may select for a pin, and is limited
    to 10 per hour; the audit row is written durably with the token (no
    audit row, no token). The token records whether the session was
    verified with a second factor (`mfa_verified`).

    Returns the token string in the response body — the **only** time the
    server will ever surface the secret. If the user loses it, they revoke
    and reissue.
    """
    from django.db import transaction
    from django.urls import reverse
    from .disclosure import step_up_satisfied
    from .permissions import CODE_STEP_UP_REQUIRED

    payload = _parse_body(request)
    label = (payload.get('label') or '')[:120]
    org_id = payload.get('organization_id') or None
    ttl_days = payload.get('ttl_days')
    try:
        ttl_days = int(ttl_days) if ttl_days else None
    except (TypeError, ValueError):
        ttl_days = None
    if ttl_days is not None:
        ttl_days = max(1, min(ttl_days, WebExtensionAuthToken.MAX_TTL_DAYS))

    organization = None
    if org_id:
        from core.models import Organization
        try:
            organization = Organization.objects.get(id=int(org_id), is_active=True)
        except (Organization.DoesNotExist, TypeError, ValueError):
            return JsonResponse({'error': 'Invalid organization_id.'}, status=400)
        if not _user_has_org_access(request.user, organization):
            return JsonResponse({'error': 'Forbidden.'}, status=403)
    if not _has_extension_permission(request.user, organization, 'vault_extension_use'):
        return JsonResponse({'error': 'Extension use permission required.', 'code': 'permission_denied'},
                            status=403)
    if not step_up_satisfied(request):
        return no_store(JsonResponse({
            'error': 'Confirm your identity (password and authenticator code, or a passkey) '
                     'before issuing an extension token.',
            'code': CODE_STEP_UP_REQUIRED, 'step_up_required': True,
            'web_path': reverse('vault:confirm_identity'),
        }, status=403))

    is_verified = getattr(request.user, 'is_verified', None)
    mfa_verified = bool(callable(is_verified) and is_verified())
    from audit.guard import AuditUnavailable, require_audit
    try:
        with transaction.atomic():
            token_str, row = WebExtensionAuthToken.issue(
                user=request.user,
                organization=organization,
                label=label,
                ttl_days=ttl_days,
                mfa_verified=mfa_verified,
            )
            require_audit(
                'vault_extension_token_issue', request=request,
                user=request.user,
                action='create',
                organization=organization,
                object_type='vault.WebExtensionAuthToken',
                object_id=row.pk,
                object_repr=row.label or 'extension token',
                description='Issued browser-extension auth token',
                extra_data={'event': 'vault_extension_token_issue', 'channel': 'web',
                            'mfa_verified': mfa_verified,
                            'ttl_days': ttl_days or WebExtensionAuthToken.DEFAULT_TTL_DAYS},
            )
    except AuditUnavailable:
        return no_store(JsonResponse({'error': 'The token could not be recorded, so it was not issued. '
                                               'Try again shortly.', 'code': 'audit_unavailable'}, status=503))

    return no_store(JsonResponse({
        'id': row.pk,
        'token': token_str,
        'label': row.label,
        'organization_id': row.organization_id,
        'expires_at': row.expires_at.isoformat() if row.expires_at else None,
        'created_at': row.created_at.isoformat(),
        'mfa_verified': row.mfa_verified,
    }, status=201))


@login_required
@require_http_methods(['GET'])
def token_list(request):
    """List the calling user's extension tokens (no secret material)."""
    rows = (WebExtensionAuthToken.objects
            .filter(user=request.user)
            .order_by('-created_at'))
    return JsonResponse({
        'tokens': [
            {
                'id': r.pk,
                'label': r.label,
                'token_prefix': r.token_prefix,  # display only; the token is never stored
                'organization_id': r.organization_id,
                'created_at': r.created_at.isoformat(),
                'last_used_at': r.last_used_at.isoformat() if r.last_used_at else None,
                'expires_at': r.expires_at.isoformat() if r.expires_at else None,
                'revoked_at': r.revoked_at.isoformat() if r.revoked_at else None,
                'is_active': r.is_active,
            }
            for r in rows
        ],
    })


@login_required
@require_http_methods(['DELETE', 'POST'])
def token_revoke(request, pk):
    """
    Revoke a token. Accepts DELETE (preferred) or POST (for form fallback).
    Only the token's owner — or a superuser — can revoke.
    """
    try:
        row = WebExtensionAuthToken.objects.get(pk=pk)
    except WebExtensionAuthToken.DoesNotExist:
        return JsonResponse({'error': 'Token not found.'}, status=404)
    if row.user_id != request.user.pk and not request.user.is_superuser:
        return JsonResponse({'error': 'Forbidden.'}, status=403)
    if row.revoked_at is None:
        row.revoke(reason='user' if row.user_id == request.user.pk else 'administrator')
        AuditLog.log(
            user=request.user,
            action='delete',
            organization=row.organization,
            object_type='vault.WebExtensionAuthToken',
            object_id=row.pk,
            object_repr=row.label or 'extension token',
            description='Revoked browser-extension auth token',
            ip_address=get_client_ip(request),
        )
    return JsonResponse({'id': row.pk, 'revoked': True})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_body(request):
    """Best-effort: JSON body, fall back to form POST."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            return json.loads(request.body or b'{}')
        except (ValueError, json.JSONDecodeError):
            return {}
    return request.POST.dict() if request.method == 'POST' else {}


def _is_msp_staff(user):
    return hasattr(user, 'profile') and getattr(user.profile, 'is_staff_user', lambda: False)()


def _user_has_org_access(user, organization):
    """May `user` pin a token to `organization`? Superusers: any customer.
    MSP staff: the customers they may select (navigable_org_ids, 151.5 G-07;
    before, any customer). Others: an active membership."""
    if user.is_superuser:
        return True
    if _is_msp_staff(user):
        from accounts.permission_utils import navigable_org_ids
        reach = navigable_org_ids(user)
        return reach is None or organization.pk in reach
    return user.memberships.filter(organization=organization, is_active=True).exists()


def _has_extension_permission(user, organization, attr_name):
    """
    Does `user` hold the extension permission `attr_name`
    ('vault_extension_use', 'vault_extension_offline_cache') in
    `organization` (an Organization, its pk, or None for "in at least one
    customer")?

    151.5 (INVENTORY G-07): the per-customer permission decides for
    everyone (accounts.permission_utils, the same rule as every other vault
    permission). Superusers and MSP staff no longer pass unconditionally;
    MSP staff hold it through their role like any other permission.
    """
    from accounts.permission_utils import orgs_with_perm, user_has_org_perm
    if organization is None:
        allowed = orgs_with_perm(user, attr_name)
        return allowed is None or bool(allowed)
    return user_has_org_perm(user, getattr(organization, 'pk', organization), attr_name)


def _visible_password_qs(user, organization, attr_name='vault_extension_use'):
    """
    QuerySet of Password rows visible to `user` in `organization`. The
    extension never sees personal-vault entries; those are session-scoped
    only. When organization is None the caller is in global view (MSP staff
    and superusers only).

    Rows are further narrowed to customers where the user's role grants
    `vault_view` — `vault_extension_use` lets the extension talk to the
    vault, it does not by itself grant sight of a customer's passwords — and,
    in global view, to customers where the user holds `attr_name` (151.5).
    """
    if organization is None:
        if not (user.is_superuser or _is_msp_staff(user)):
            # Org users without an org pinned -> nothing
            return Password.objects.none()
        qs = filter_by_org_perm(Password.objects.filter(is_personal=False), user, 'vault_view')
        org_ids = qs.order_by().values_list('organization_id', flat=True).distinct()
        allowed = [o for o in org_ids if _has_extension_permission(user, o, attr_name)]
        return qs.filter(organization_id__in=allowed)
    qs = Password.objects.filter(organization=organization, is_personal=False)
    return filter_by_org_perm(qs, user, 'vault_view')


def _listable(request, qs):
    """`qs` without the customers decide(action='list') refuses on the
    extension channel now (lockdown, suspension, identity)."""
    from .channel_access import filter_listable
    return filter_listable(request, 'extension', qs)


def _credential_permission_denied(request, password):
    """403 unless the user holds vault_extension_use in the entry's own
    customer (151.5: the token's org context alone is not enough)."""
    if _has_extension_permission(request.user, password.organization_id, 'vault_extension_use'):
        return None
    return JsonResponse({'error': 'Extension use permission required.'}, status=403)


def _access(request, password, action):
    from .policy import AccessRequest
    return AccessRequest(user=request.user, request=request, channel='extension', action=action,
                         credential=password)


def _gate(request, password, event, action='reveal_password'):
    """Run the shared reveal gate (vault.policy.decide() on the extension
    channel); return an error response if it refuses."""
    try:
        gate_reveal(request, password, channel='extension', action=action)
    except RevealDenied as denial:
        AuditLog.log(
            user=request.user,
            action='read',
            organization=password.organization,
            object_type='vault.Password',
            object_id=password.pk,
            object_repr=password.title,
            description=f'{event} blocked — {denial.detail}',
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
            extra_data={'event': event, 'blocked_reason': denial.detail, 'code': denial.code,
                        'channel': 'extension'},
            success=False,
        )
        # Stable `code` for the extension (117.93); legacy flags kept.
        return JsonResponse(denial_body(denial, password, user=request.user), status=denial.status)
    return None


def _host_from_url(value):
    """Lower-cased host (sans port) from a URL string. None on failure."""
    if not value:
        return None
    try:
        parsed = urlparse(value if '://' in value else 'http://' + value)
    except Exception:
        return None
    host = (parsed.hostname or '').lower()
    return host or None


# ---------------------------------------------------------------------------
# Bearer-authed extension endpoints — Phase 28 v3.17.328
# ---------------------------------------------------------------------------


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['GET'])
@extension_auth_required
def autofill(request):
    """
    Autofill match endpoint.

    GET /vault/api/extension/autofill?url=https://example.com/login

    Returns minimal payload — title, username, totp_available — and
    excludes encrypted blobs / secrets. Audit-logs every call as
    `vault_autofill` regardless of match count (so a tech who hits a
    page where no credential exists still leaves a trail).

    Gated by RoleTemplate.vault_extension_use.
    """
    organization = request.current_organization
    if not _has_extension_permission(request.user, organization, 'vault_extension_use'):
        return JsonResponse({'error': 'Extension use permission required.'}, status=403)

    url = request.GET.get('url', '').strip()
    if not url:
        return JsonResponse({'error': 'url parameter required.'}, status=400)
    target_host = _host_from_url(url)
    if not target_host:
        return JsonResponse({'error': 'Could not parse url.'}, status=400)

    from .channel_access import hosts_match
    qs = _listable(request, _visible_password_qs(request.user, organization))
    matches = []
    # 151.5 (G-10): exact host or the same registrable domain
    # (`login.example.com` and `www.example.com` match a credential stored for
    # `example.com`); a bare suffix such as `com` or `co.uk` matches nothing.
    for pw in qs.exclude(url='')[:500]:
        pw_host = _host_from_url(pw.url)
        if not pw_host:
            continue
        if hosts_match(pw_host, target_host):
            matches.append({
                'id': pw.pk,
                'title': pw.title,
                'username': pw.username,
                'totp_available': bool(pw.otp_secret),
                'url': pw.url,
            })
        if len(matches) >= 50:
            break

    AuditLog.log(
        user=request.user,
        action='read',
        organization=organization,
        object_type='vault.Password',
        object_id=None,
        description=f'vault_autofill — host={target_host} matches={len(matches)}',
        ip_address=get_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
        extra_data={'event': 'vault_autofill', 'host': target_host,
                    'match_count': len(matches)},
    )

    return no_store(JsonResponse({
        'host': target_host,
        'matches': matches,
        'count': len(matches),
    }))


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['GET'])
@extension_auth_required
@ratelimit(group='vault.extension_sync', key='user', rate='120/h', method='GET', block=True)
def bulk_sync(request):
    """
    Bulk-sync the user's visible passwords as encrypted blobs for offline cache.

    GET /vault/api/extension/sync?cursor=<id>&limit=<n>

    Each row carries the **encrypted** ciphertext blob — the extension
    decrypts client-side using the master-derived key. Server never
    transmits plaintext on this endpoint.

    Gated by RoleTemplate.vault_extension_offline_cache.
    """
    organization = request.current_organization
    if not _has_extension_permission(request.user, organization,
                                      'vault_extension_offline_cache'):
        return JsonResponse(
            {'error': 'Offline cache permission required.'}, status=403,
        )

    try:
        limit = max(1, min(int(request.GET.get('limit', 100)), 500))
    except (TypeError, ValueError):
        limit = 100
    cursor = request.GET.get('cursor')
    qs = _listable(request, _visible_password_qs(request.user, organization,
                                                  'vault_extension_offline_cache')).order_by('id')
    if cursor:
        try:
            qs = qs.filter(id__gt=int(cursor))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Invalid cursor.'}, status=400)

    rows = list(qs[:limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = rows[-1].pk if rows and has_more else None

    # Entries whose reveal needs approval or depends on an access rule
    # (country, address, time) are sent without their secret and marked
    # online-only, so the next sync replaces a copy cached before the entry
    # became restricted (v3.17.653; v3.17.652 left them out entirely, which
    # never told a client to drop an old copy).
    from .access_rules import ONLINE_ONLY_MESSAGE, online_only_ids
    online_only = online_only_ids(Password.objects.filter(pk__in=[pw.pk for pw in rows]), request.user)

    # Entries whose classification policy forbids bulk export or the offline
    # cache (151.5, decide()'s channel policy for `bulk_sync`) carry no
    # ciphertext either.
    from .classification import resolve_policy
    for pw in rows:
        policy = resolve_policy(pw)
        if not (policy.bulk_export_allowed and policy.offline_cache_allowed):
            online_only.add(pw.pk)
        if pw.protection == 'host_proof':
            # 151.16: a high-security entry has no server-readable secret and
            # is never cached by a client: online-only, opened in the web app.
            online_only.add(pw.pk)

    # 151.5 (G-09): the export is audited durably before it is sent: no audit
    # row, no ciphertext (503).
    from audit.guard import AuditUnavailable, require_audit
    try:
        require_audit(
            'vault_extension_sync', request=request,
            user=request.user,
            action='read',
            organization=organization,
            object_type='vault.Password',
            object_id=None,
            description=f'vault_extension_sync — count={len(rows)}, online_only={len(online_only)}',
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
            extra_data={'event': 'vault_extension_sync', 'count': len(rows),
                        'online_only': len(online_only), 'channel': 'extension',
                        'ids': [pw.pk for pw in rows][:500]},
        )
    except AuditUnavailable:
        return no_store(JsonResponse({'error': 'This sync could not be recorded, so nothing was sent. '
                                               'Try again shortly.', 'code': 'audit_unavailable'}, status=503))

    # Entries the user may not reveal (no vault_view_password there) carry no
    # ciphertext either, the same as online-only entries. One lookup for the
    # page (vault_* flags follow memberships for staff without a global role,
    # as can_access_password does).
    from accounts.permission_utils import orgs_with_perm
    reveal_orgs = orgs_with_perm(request.user, 'vault_view_password')

    def _may_reveal(pw):
        if pw.is_personal:
            return pw.personal_owner_id == request.user.pk
        return reveal_orgs is None or pw.organization_id in reveal_orgs

    def row(pw):
        restricted = pw.pk in online_only or not _may_reveal(pw)
        return {
            'id': pw.pk,
            'title': pw.title,
            'username': pw.username,
            'url': pw.url,
            'organization_id': pw.organization_id,
            'encrypted_password': None if restricted else pw.encrypted_password,
            'online_only': restricted,
            'high_security': pw.protection == 'host_proof',
            'message': ONLINE_ONLY_MESSAGE if restricted else '',
            'password_type': pw.password_type,
            'totp_available': bool(pw.otp_secret) and not restricted,
            'updated_at': pw.updated_at.isoformat() if pw.updated_at else None,
        }

    return no_store(JsonResponse({
        'count': len(rows),
        'next_cursor': next_cursor,
        'has_more': has_more,
        # A complete sync (every page until has_more is false) is the whole
        # cache: drop any cached entry that is missing, and drop the cached
        # secret of any entry marked online_only.
        'cache_policy': 'replace',
        'passwords': [row(pw) for pw in rows],
    }))


# ---------------------------------------------------------------------------
# v3.17.329 — TOTP, reveal, master-password verify
# ---------------------------------------------------------------------------


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['GET'])
@extension_auth_required
# 151.5 (G-03): the one-time-code limit (100/hour per user); it had none.
@ratelimit(group='vault.totp', key='user', rate='100/h', method='GET', block=True)
def totp_code(request, pk):
    """
    Return the current TOTP code for the password's stored otp_secret.

    GET /vault/api/extension/<pk>/totp/

    Returns `{code, valid_until_unix, time_remaining}`. Audit-logs as
    `vault_extension_totp`. Gated by vault_extension_use.
    """
    organization = request.current_organization
    if not _has_extension_permission(request.user, organization, 'vault_extension_use'):
        return JsonResponse({'error': 'Extension use permission required.'}, status=403)

    qs = _visible_password_qs(request.user, organization)
    try:
        password = qs.get(pk=pk)
    except Password.DoesNotExist:
        return JsonResponse({'error': 'Password not found.'}, status=404)

    denied = _credential_permission_denied(request, password) or _gate(
        request, password, 'vault_extension_totp', action='totp_code')
    if denied is not None:
        return denied

    if not password.otp_secret:
        return JsonResponse({'error': 'No TOTP secret configured.'}, status=400)

    # Audit row first, code generated after it in the same transaction
    # (117.50): no audit row, no code and nothing decrypted.
    from .views import OtpUnavailable, _otp_or_raise
    try:
        otp_data = disclose(request, password, action='read', consume=False, channel='extension',
                            field='totp_code', description=f'vault_extension_totp — {password.title}',
                            extra={'event': 'vault_extension_totp'},
                            reveal=lambda: _otp_or_raise(password),
                            access=_access(request, password, 'totp_code'))
    except RevealDenied as denial:
        return no_store(JsonResponse(denial_body(denial, password, user=request.user), status=denial.status))
    except DisclosureReadError as e:
        msg = e.original.message if isinstance(e.original, OtpUnavailable) else 'TOTP error.'
        return JsonResponse({'error': msg}, status=400)
    except DisclosureAuditError as e:
        return no_store(JsonResponse({'error': str(e)}, status=503))

    import time as _time
    valid_until = int(_time.time()) + otp_data['time_remaining']

    return no_store(JsonResponse({
        'code': otp_data['code'],
        'time_remaining': otp_data['time_remaining'],
        'valid_until_unix': valid_until,
        'issuer': otp_data.get('issuer', ''),
    }))


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['POST'])
@extension_auth_required
# Shares the web vault's 30/hour counter (v3.17.652); it had no limit.
@ratelimit(group='vault.reveal', key='user', rate='30/h', method='POST', block=True)
def reveal(request, pk):
    """
    Decrypt and return the password plaintext for the extension to autofill.

    POST /vault/api/extension/<pk>/reveal/

    Honours the `requires_reveal_approval` gate — if set, the caller
    must already have an approved VaultRevealRequest on file. Without
    one, returns 403 with `requires_approval: true`. Audit-logs as
    `vault_extension_reveal`. Gated by vault_extension_use.
    """
    organization = request.current_organization
    if not _has_extension_permission(request.user, organization, 'vault_extension_use'):
        return JsonResponse({'error': 'Extension use permission required.'}, status=403)

    qs = _visible_password_qs(request.user, organization)
    try:
        password = qs.get(pk=pk)
    except Password.DoesNotExist:
        return JsonResponse({'error': 'Password not found.'}, status=404)

    denied = _credential_permission_denied(request, password) or _gate(
        request, password, 'vault_extension_reveal')
    if denied is not None:
        return denied

    # Audit row and approval use in one transaction before the secret is
    # decrypted (117.20, 117.50): no audit row, nothing decrypted, no secret,
    # approval kept. Same action and object type as the web, REST and mobile
    # reveals. A decrypt failure rolls the row back and is recorded as such.
    try:
        plaintext = disclose(request, password, channel='extension', field='password',
                             description=f'vault_extension_reveal — {password.title}',
                             extra={'event': 'vault_extension_reveal'},
                             reveal=password.get_password,
                             access=_access(request, password, 'reveal_password'))
    except RevealDenied as denial:
        return no_store(JsonResponse(denial_body(denial, password, user=request.user), status=denial.status))
    except DisclosureReadError as e:
        AuditLog.log(
            user=request.user,
            action='read',
            organization=password.organization,
            object_type='vault.Password',
            object_id=password.pk,
            object_repr=password.title,
            description=f'vault_extension_reveal decrypt failed: {e.cause}',
            ip_address=get_client_ip(request),
            extra_data={'event': 'vault_extension_reveal'},
            success=False,
        )
        return JsonResponse({'error': 'Decrypt failed.'}, status=500)
    except DisclosureAuditError as e:
        return no_store(JsonResponse({'error': str(e)}, status=e.status))

    return no_store(JsonResponse({'password': plaintext}))


# ---------------------------------------------------------------------------
# Master-password verify (Phase 28 v3.17.329; key derivation replaced 117.90)
#
# The extension unlocks locally with a master password the server never
# sees. To prove to the server that it holds that unlock, it pairs once per
# token: POST verify-master/pair/ returns a verification key derived with
# HKDF from the install master key and bound to this user and this token.
# The extension stores the key wrapped under its master password. Later it
# fetches a nonce and returns HMAC_SHA256(key, nonce).
#
# The earlier stub keyed the HMAC with SHA-256 of the user's stored password
# hash, so anyone with a database copy could compute it. That construction is
# no longer accepted: a token that has not paired gets a stable
# `pairing_required` refusal, never `verified: true`.
# ---------------------------------------------------------------------------


def _verify_master_refusal(code, message, status):
    return no_store(JsonResponse({'error': message, 'code': code, 'verified': False},
                                 status=status))


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['POST'])
@extension_auth_required
def verify_master_pair(request):
    """
    Hand the extension its master-password verification key, once per token.

    POST /vault/api/extension/verify-master/pair/

    Returns `{verification_key, algorithm}` (hex, 32 bytes). A second call
    on the same token returns 409 `already_paired`; to pair again, issue a
    new token from a signed-in session and revoke the old one.
    """
    from .encryption import EncryptionError

    token = request.extension_token
    organization = request.current_organization
    if not _has_extension_permission(request.user, organization, 'vault_extension_use'):
        return JsonResponse({'error': 'Extension use permission required.'}, status=403)
    try:
        key = token.verify_master_keys()[0]
    except EncryptionError:
        return _verify_master_refusal('unavailable', 'Verification is unavailable.', 503)

    # Claim the pairing atomically: two concurrent calls cannot both get it.
    claimed = (WebExtensionAuthToken.objects
               .filter(pk=token.pk, master_paired_at__isnull=True)
               .update(master_paired_at=timezone.now()))
    if not claimed:
        return _verify_master_refusal(
            'already_paired',
            'This token has already paired. Issue a new token to pair again.', 409)

    AuditLog.log(
        user=request.user,
        action='create',
        organization=organization,
        object_type='vault.WebExtensionAuthToken',
        object_id=token.pk,
        object_repr=token.label or 'extension token',
        description='vault_extension_verify_master_pair',
        ip_address=get_client_ip(request),
        extra_data={'event': 'vault_extension_verify_master_pair'},
    )
    return no_store(JsonResponse({
        'verification_key': key.hex(),
        'algorithm': 'HMAC-SHA256',
    }, status=201))


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['GET'])
@extension_auth_required
def verify_master_nonce(request):
    """
    Issue a per-call nonce the extension will HMAC with its verification key.

    GET /vault/api/extension/verify-master/nonce/

    Returns `{nonce, ttl_seconds}`. The nonce is cached against the bearer
    token's id; the matching POST must arrive within 60 seconds.
    """
    import secrets
    from core.proxy_headers import shared_counter_cache
    # One store for every worker: the matching POST may reach another worker
    # process than this GET (the per-process default cache refused it there).
    cache = shared_counter_cache()
    nonce = secrets.token_urlsafe(32)
    cache.set(f'extension_master_nonce:{request.extension_token.pk}', nonce, 60)
    return no_store(JsonResponse({
        'nonce': nonce,
        'ttl_seconds': 60,
        'paired': request.extension_token.master_paired_at is not None,
    }))


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['POST'])
@extension_auth_required
def verify_master(request):
    """
    Verify the extension's HMAC of the previously-issued nonce.

    POST /vault/api/extension/verify-master/

    Body (JSON): `{nonce, hmac_hex}` — HMAC_SHA256(verification_key, nonce)
    where verification_key came from `verify-master/pair/`.

    Returns 200 `{verified: true}` on match; 401 on mismatch or an expired
    nonce; 409 `pairing_required` when the token never paired. Every
    failure says `verified: false`.
    """
    import hmac
    import hashlib
    from core.proxy_headers import shared_counter_cache
    from .encryption import EncryptionError
    cache = shared_counter_cache()   # where verify_master_nonce stored it (153.80)

    payload = _parse_body(request)
    nonce = payload.get('nonce') or ''
    given = payload.get('hmac_hex') or ''
    if not isinstance(nonce, str) or not isinstance(given, str) or not nonce or not given:
        return _verify_master_refusal('bad_request', 'nonce + hmac_hex required.', 400)

    token = request.extension_token
    cache_key = f'extension_master_nonce:{token.pk}'
    expected_nonce = cache.get(cache_key)
    # Burn the nonce whatever the outcome.
    cache.delete(cache_key)
    if not expected_nonce or not hmac.compare_digest(expected_nonce, nonce):
        return _verify_master_refusal('nonce_invalid', 'Nonce expired or mismatch.', 401)

    if token.master_paired_at is None:
        ok = False
        code = 'pairing_required'
    else:
        try:
            keys = token.verify_master_keys()
        except EncryptionError:
            return _verify_master_refusal('unavailable', 'Verification is unavailable.', 503)
        ok = False
        for key in keys:
            expected = hmac.new(key, nonce.encode('utf-8'), hashlib.sha256).hexdigest()
            if hmac.compare_digest(expected, given.lower()):
                ok = True
        code = None if ok else 'hmac_mismatch'

    AuditLog.log(
        user=request.user,
        action='read',
        organization=request.current_organization,
        object_type='vault.WebExtensionAuthToken',
        object_id=token.pk,
        description='vault_extension_verify_master',
        ip_address=get_client_ip(request),
        extra_data={'event': 'vault_extension_verify_master', 'verified': ok,
                    **({'reason': code} if code else {})},
        success=ok,
    )

    if code == 'pairing_required':
        return _verify_master_refusal(
            'pairing_required',
            'This token has not paired for master-password verification.', 409)
    if not ok:
        return _verify_master_refusal('hmac_mismatch', 'HMAC mismatch.', 401)
    return no_store(JsonResponse({'verified': True}))


# ---------------------------------------------------------------------------
# Strong-password generator (Phase 28 v3.17.330)
# ---------------------------------------------------------------------------


# CSRF-exempt: bearer token from the Authorization header only (extension_auth.resolve_extension_token); session cookies are never used, so CSRF does not apply.
@csrf_exempt
@require_http_methods(['GET'])
@extension_auth_required
def generate(request):
    """
    Generate a strong password for the extension's "fill new credential" UI.

    GET /vault/api/extension/generate?length=24&symbols=1&numbers=1&uppercase=1&lowercase=1

    Returns `{password, length, charset_size, entropy_bits}`. Uses the
    same generator as the in-app `/vault/api/generate/` endpoint so the
    output distribution is identical.

    Gated by vault_extension_use.
    """
    import math
    from .utils import generate_password

    organization = request.current_organization
    if not _has_extension_permission(request.user, organization, 'vault_extension_use'):
        return JsonResponse({'error': 'Extension use permission required.'}, status=403)

    try:
        length = int(request.GET.get('length', 24))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Invalid length.'}, status=400)
    length = max(8, min(length, 128))

    def _bool(name, default):
        v = request.GET.get(name)
        if v is None:
            return default
        return str(v).strip().lower() in ('1', 'true', 'yes', 'y', 'on')

    use_uppercase = _bool('uppercase', True)
    use_lowercase = _bool('lowercase', True)
    use_digits    = _bool('numbers', _bool('digits', True))
    use_symbols   = _bool('symbols', True)

    if not any([use_uppercase, use_lowercase, use_digits, use_symbols]):
        return JsonResponse(
            {'error': 'At least one character class must be selected.'},
            status=400,
        )

    pw = generate_password(
        length=length,
        use_uppercase=use_uppercase,
        use_lowercase=use_lowercase,
        use_digits=use_digits,
        use_symbols=use_symbols,
    )

    charset_size = (
        (26 if use_uppercase else 0)
        + (26 if use_lowercase else 0)
        + (10 if use_digits else 0)
        + (26 if use_symbols else 0)  # we use 26 symbols in vault.utils.generate_password
    )
    entropy_bits = round(length * math.log2(charset_size), 2) if charset_size else 0.0

    return JsonResponse({
        'password': pw,
        'length': length,
        'charset_size': charset_size,
        'entropy_bits': entropy_bits,
    })
