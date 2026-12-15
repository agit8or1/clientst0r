"""
Browser-extension bearer-token authentication (Phase 28 — v3.17.327).

Browser extensions exchange the user's password for a `WebExtensionAuthToken`
once (via the Settings UI) and then carry the opaque token on every API call
in the `Authorization: Bearer <token>` header. They never carry a Django
session cookie because they live in a different origin from the app.

The `extension_auth_required` decorator resolves the bearer token, validates
expiry / revocation, attaches the token's user to the request, bumps
`last_used_at`, and resolves the request's organization context from the
`X-Organization-Id` header (falling back to the token's pinned org).
"""
from functools import wraps

from django.http import JsonResponse
from django.utils import timezone

from .models import WebExtensionAuthToken


def _extract_bearer_token(request):
    """Return the bearer token string or None."""
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if not auth_header:
        return None
    parts = auth_header.split(None, 1)
    if len(parts) != 2:
        return None
    scheme, token = parts
    if scheme.lower() != 'bearer':
        return None
    return token.strip() or None


def resolve_extension_token(request):
    """
    Look up the bearer token, return the (token_row, error_response) pair.
    On success: (row, None). On failure: (None, JsonResponse 401).
    """
    raw = _extract_bearer_token(request)
    if not raw:
        return None, JsonResponse(
            {'error': 'Missing bearer token in Authorization header.'},
            status=401,
        )
    # Stored hashed: look up by HMAC of the presented token.
    row = WebExtensionAuthToken.lookup(raw)
    if row is None:
        return None, JsonResponse({'error': 'Invalid token.'}, status=401)
    if row.revoked_at is not None:
        return None, JsonResponse({'error': 'Token has been revoked.'}, status=401)
    if row.expires_at and row.expires_at <= timezone.now():
        return None, JsonResponse({'error': 'Token has expired.'}, status=401)
    if not row.user.is_active:
        return None, JsonResponse({'error': 'Invalid token.'}, status=401)
    return row, None


def _resolve_organization_from_request(request, token_row):
    """
    Determine the organization for this extension call.

    Precedence:
      1. The token's pinned `organization` — a pinned token never acts for
         another customer, whatever the header says.
      2. `X-Organization-Id` header (extension explicitly chose an org).
      3. None (caller is in global view).

    Returns the Organization or None.
    """
    from core.models import Organization

    if token_row.organization_id:
        return token_row.organization
    header_val = request.META.get('HTTP_X_ORGANIZATION_ID')
    if header_val:
        try:
            org_id = int(header_val)
        except (TypeError, ValueError):
            return None
        try:
            return Organization.objects.get(id=org_id, is_active=True)
        except Organization.DoesNotExist:
            return None
    return token_row.organization


def extension_auth_required(view_func):
    """
    Decorator: validate bearer token, attach user + org to request, dispatch.

    On success:
      * `request.user`            — the token's user
      * `request.extension_token` — the WebExtensionAuthToken row
      * `request.current_organization` — resolved per the rules above

    Bumps `last_used_at` on every successful call.
    """
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        token_row, err = resolve_extension_token(request)
        if err is not None:
            return err

        request.user = token_row.user
        request.extension_token = token_row
        request.current_organization = _resolve_organization_from_request(
            request, token_row,
        )
        # Bump last_used_at — non-fatal on errors (e.g. read-only DB during
        # a maintenance window shouldn't block the call).
        try:
            token_row.touch()
        except Exception:
            pass
        return view_func(request, *args, **kwargs)

    return _wrapped


# ---------------------------------------------------------------------------
# 151.5 (WP-02b, INVENTORY S-02): extension tokens die with the credentials
# that issued them. A password change or a second-factor reset (a confirmed
# device removed, a TOTP seed replaced) revokes every active extension token
# of the user, records why (`revoked_reason`) and writes an audit row. API
# keys and mobile tokens are not touched here (they serve non-vault
# functions; ARCHITECTURE §7).
# ---------------------------------------------------------------------------

import logging

logger = logging.getLogger('vault')

REASON_PASSWORD_CHANGED = 'password_changed'
REASON_TWO_FACTOR_RESET = 'two_factor_reset'


def revoke_user_tokens(user_id, reason):
    """Revoke the user's active extension tokens. Returns how many."""
    from .models import WebExtensionAuthToken
    if not user_id:
        return 0
    try:
        n = (WebExtensionAuthToken.objects
             .filter(user_id=user_id, revoked_at__isnull=True)
             .update(revoked_at=timezone.now(), revoked_reason=reason[:40]))
    except Exception:  # noqa: BLE001 - never break the password change itself
        # The reason is in the audit record; the log names only the user (CodeQL
        # py/clear-text-logging-sensitive-data read the reason constants as secrets).
        logger.exception('Could not revoke extension tokens for user %s', user_id)
        return 0
    if n:
        try:
            from audit.guard import audit_or_report
            audit_or_report(
                'vault_extension_token_revoke', user=None, action='delete',
                object_type='vault.WebExtensionAuthToken', object_id=None,
                description=f'Revoked {n} browser-extension token(s): {reason.replace("_", " ")}',
                extra_data={'event': 'vault_extension_token_revoke', 'reason': reason,
                            'user_id': user_id, 'count': n},
            )
        except Exception:  # noqa: BLE001
            logger.exception('Audit entry for an extension token revocation failed')
    return n


def _user_pre_save(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._vault_password_changed = False
    if raw or not instance.pk:
        return
    if update_fields is not None and 'password' not in update_fields:
        return  # e.g. last_login on sign-in: no extra query
    old = sender._default_manager.filter(pk=instance.pk).values_list('password', flat=True).first()
    if old is None or old == instance.password:
        return
    raw = getattr(instance, '_password', None)
    if raw is not None:
        # A hasher upgrade at sign-in re-saves the same password under a new
        # hash: not a change.
        from django.contrib.auth.hashers import check_password
        try:
            if check_password(raw, old):
                return
        except Exception:  # noqa: BLE001 - unknown old hash: treat as a change
            pass
    instance._vault_password_changed = True


def _user_post_save(sender, instance, created, raw=False, **kwargs):
    if created or raw or not getattr(instance, '_vault_password_changed', False):
        return
    instance._vault_password_changed = False
    revoke_user_tokens(instance.pk, REASON_PASSWORD_CHANGED)


def _device_post_delete(sender, instance, **kwargs):
    try:
        from django_otp.models import Device
    except Exception:  # pragma: no cover
        return
    if not isinstance(instance, Device) or not getattr(instance, 'confirmed', False):
        return
    revoke_user_tokens(getattr(instance, 'user_id', None), REASON_TWO_FACTOR_RESET)


def _totp_post_init(sender, instance, **kwargs):
    d = instance.__dict__
    instance._vault_old_key = d.get('key') if (d.get('id') and d.get('confirmed')) else None


def _totp_post_save(sender, instance, created, raw=False, **kwargs):
    old = getattr(instance, '_vault_old_key', None)
    instance._vault_old_key = instance.key if instance.confirmed else None
    if created or raw or not old or old == instance.key:
        return
    revoke_user_tokens(instance.user_id, REASON_TWO_FACTOR_RESET)


def connect_signals():
    from django.contrib.auth.models import User
    from django.db.models.signals import post_delete, post_init, post_save, pre_save
    uid = 'vault.extension_auth.'
    pre_save.connect(_user_pre_save, sender=User, dispatch_uid=uid + 'user_pre')
    post_save.connect(_user_post_save, sender=User, dispatch_uid=uid + 'user_post')
    post_delete.connect(_device_post_delete, dispatch_uid=uid + 'device_del')
    try:
        from django_otp.plugins.otp_totp.models import TOTPDevice
        post_init.connect(_totp_post_init, sender=TOTPDevice, dispatch_uid=uid + 'totp_init')
        post_save.connect(_totp_post_save, sender=TOTPDevice, dispatch_uid=uid + 'totp_post')
    except Exception:  # pragma: no cover
        pass
