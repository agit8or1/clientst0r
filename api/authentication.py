"""
API authentication - API key authentication for DRF
"""
from rest_framework import authentication, exceptions
from django.utils import timezone
from .models import APIKey
from audit.models import AuditLog


class APIKeyAuthentication(authentication.BaseAuthentication):
    """
    API key authentication for DRF.
    Expects header: Authorization: Bearer cst_live_<key>
    (older keys start itdocs_live_ and still work)
    """
    keyword = 'Bearer'

    def authenticate(self, request):
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')

        if not auth_header:
            return None

        parts = auth_header.split()

        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():
            return None

        plaintext_key = parts[1]

        # Verify key
        api_key = APIKey.verify_key(plaintext_key)

        if not api_key:
            raise exceptions.AuthenticationFailed('Invalid API key')

        # Expired keys stop at once; a rotated key keeps working until the
        # grace period chosen at rotation ends (its expires_at).
        if api_key.is_expired:
            raise exceptions.AuthenticationFailed('API key expired')

        # Mutual TLS: a key pinned to a client certificate needs that
        # certificate, verified by a trusted reverse proxy (roadmap 81.8).
        from api_access.mtls import key_certificate_ok
        if not key_certificate_ok(request, api_key):
            raise exceptions.AuthenticationFailed('Client certificate required for this API key')

        # A customer user's key stops working for a customer they no longer
        # belong to. MSP staff are not tied to a membership; their grants
        # decide (has_perm_for_org below). The Django `is_staff` flag (admin
        # site access) does not make an account MSP staff (117.3).
        user = api_key.user
        profile = getattr(user, 'profile', None)
        is_msp_staff = (user.is_superuser
                        or (profile is not None and profile.is_staff_user()))
        if (api_key.organization_id and not is_msp_staff
                and not user.memberships.filter(
                    organization_id=api_key.organization_id, is_active=True).exists()):
            raise exceptions.AuthenticationFailed('Invalid API key')

        # A key for an offboarded (deactivated) customer stops working, and
        # the owner must still hold `api_access` in the key's customer now:
        # removing the flag from a role (or demoting the owner) ends their
        # keys on the next request.
        from accounts.permission_utils import has_perm_for_org
        if api_key.organization_id and not api_key.organization.is_active:
            raise exceptions.AuthenticationFailed('Invalid API key')
        if not has_perm_for_org(user, api_key.organization_id, 'api_access'):
            raise exceptions.AuthenticationFailed('Invalid API key')

        # Network rules for this key and its customer (Phase 81). Global,
        # integration and endpoint-group rules already ran in the middleware.
        from api_access.enforce import PUBLIC_MESSAGE, check_api_key
        if not check_api_key(request, api_key).allowed:
            raise exceptions.PermissionDenied(PUBLIC_MESSAGE)

        # Update last used
        api_key.last_used_at = timezone.now()
        api_key.last_used_ip = self.get_client_ip(request)
        api_key.save(update_fields=['last_used_at', 'last_used_ip'])

        # A break-glass account's key alerts the administrators (roadmap 111.4).
        from accounts.break_glass import note_api_use
        note_api_use(api_key, request)

        # Audit log for API key usage
        try:
            AuditLog.objects.create(
                user=api_key.user,
                action='api_call',
                object_type='APIKey',
                organization=api_key.organization,
                ip_address=api_key.last_used_ip,
                extra_data={'api_key_prefix': api_key.key_prefix},
            )
        except Exception:
            pass  # Never block auth due to audit log failure

        # Concurrency limit for this key, counted across workers (81.4). Taken
        # last so a refused or failed check above never holds a slot; the
        # middleware frees it when the response is produced.
        from . import concurrency
        try:
            lease_id = concurrency.acquire(api_key)
        except concurrency.LimitReached as exc:
            from api_access.enforce import record_concurrency_refusal
            record_concurrency_refusal(request, api_key, exc.limit)
            raise exceptions.Throttled(
                wait=concurrency.RETRY_AFTER_SECONDS,
                detail='Too many requests in flight with this API key; retry shortly.')
        concurrency.attach(request, lease_id)

        # Return user and set organization context
        request.current_organization = api_key.organization
        request.api_key = api_key

        return (api_key.user, None)

    def authenticate_header(self, request):
        return self.keyword

    def get_client_ip(self, request):
        """Client IP; X-Forwarded-For is honoured only from trusted proxies."""
        from core.client_ip import get_client_ip
        return get_client_ip(request)
