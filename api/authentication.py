"""
API authentication - API key authentication for DRF

Every way an API key is accepted goes through `establish()` (the REST API
through APIKeyAuthentication, the few plain Django endpoints that take a key
through `authenticate_plain_request`), so the same rules always apply. A key
works only while ALL of these hold (roadmap 117.8 / 117.9):

* the key exists, is active, has not expired, and its owner account is active;
* its stored metadata is complete and valid (customer, owner, permission
  level, scope); anything missing or unknown refuses the key (fail closed);
* the client certificate it is pinned to, if any, is presented;
* its customer is active, the owner still belongs to it (customer users) and
  still holds `api_access` there now;
* the network rules for the key and its customer allow the caller;
* a Read-Only key never makes a write request;
* a key limited to resources (51.85) reaches only those resources, with the
  access (read / write) given for each; an endpoint that names no resource
  is refused to such a key;
* an unrestricted key (made before 51.85) is refused once the install's
  retirement date for unrestricted keys has passed (51.92; off by default);
* the request's audit entry is written: for a write request this is required
  before anything happens (audit.guard.require_audit); a read continues when
  the audit log is unavailable and the failure is reported;
* the key's concurrency limit has a free slot.

Each request re-reads the key, the owner and their permissions (the
permission memo lives for one request only), so deactivating an account,
removing a permission or membership, or deactivating a customer ends the
key's access on the next request.
"""
from rest_framework import authentication, exceptions, status
from django.utils import timezone

from .models import APIKey, APIKeyScope
from .resources import scopes_valid
from accounts.models import Role

UNSAFE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')


class AuditUnavailableError(exceptions.APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = 'audit_unavailable'

    def __init__(self):
        from audit.guard import UNAVAILABLE_MESSAGE
        super().__init__(UNAVAILABLE_MESSAGE)


def _metadata_complete(api_key) -> bool:
    """Every field the authorization decision needs is present and known."""
    return bool(
        api_key.organization_id and getattr(api_key, 'organization', None) is not None
        and api_key.user_id and getattr(api_key, 'user', None) is not None
        and api_key.role in Role.values
        and api_key.scope in APIKeyScope.values
        and scopes_valid(getattr(api_key, 'resource_scopes', None))
    )


def validate_key(request, plaintext_key):
    """The APIKey for `plaintext_key` if every credential rule holds; raises
    AuthenticationFailed / PermissionDenied otherwise. No side effects."""
    api_key = APIKey.verify_key(plaintext_key)
    if not api_key:
        raise exceptions.AuthenticationFailed('Invalid API key')

    if not _metadata_complete(api_key):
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
    # belong to. MSP staff are not tied to a membership; their grants decide.
    user = api_key.user
    profile = getattr(user, 'profile', None)
    # The Django `is_staff` flag (admin site access) does not make an
    # account MSP staff (117.3).
    is_msp_staff = (user.is_superuser
                    or (profile is not None and profile.is_staff_user()))
    if (not is_msp_staff
            and not user.memberships.filter(
                organization_id=api_key.organization_id, is_active=True).exists()):
        raise exceptions.AuthenticationFailed('Invalid API key')

    # A key for an offboarded (deactivated) customer stops working, and
    # the owner must still hold `api_access` in the key's customer now:
    # removing the flag from a role (or demoting the owner) ends their
    # keys on the next request.
    # `api_access` is a capability at the key's customer: a grant limited to
    # own / assigned records still holds it, and the rows the key reaches
    # are limited by that record scope in the API views (117.4 / 117.8).
    from accounts.permission_utils import user_has_org_perm
    if not api_key.organization.is_active:
        raise exceptions.AuthenticationFailed('Invalid API key')
    if not user_has_org_perm(user, api_key.organization_id, 'api_access'):
        raise exceptions.AuthenticationFailed('Invalid API key')

    # Network rules for this key and its customer (Phase 81). Global,
    # integration and endpoint-group rules already ran in the middleware.
    from api_access.enforce import PUBLIC_MESSAGE, check_api_key
    if not check_api_key(request, api_key).allowed:
        raise exceptions.PermissionDenied(PUBLIC_MESSAGE)
    return api_key


def establish(request, plaintext_key):
    """Authenticate `plaintext_key` for this request: validate it, record
    the call, enforce Read-Only and concurrency, and mark the request as
    made with this key. Returns the APIKey; raises a DRF APIException."""
    api_key = validate_key(request, plaintext_key)
    from core.client_ip import get_client_ip
    django_request = getattr(request, '_request', request)
    method = (getattr(request, 'method', '') or '').upper()
    writing = method in UNSAFE_METHODS

    # Update last used
    api_key.last_used_at = timezone.now()
    api_key.last_used_ip = get_client_ip(django_request)
    api_key.save(update_fields=['last_used_at', 'last_used_ip'])

    # A break-glass account's key alerts the administrators (roadmap 111.4).
    from accounts.break_glass import note_api_use
    note_api_use(api_key, request)

    request.api_key = api_key
    django_request.api_key = api_key

    from audit.guard import AuditUnavailable, audit_or_report, require_audit
    entry = dict(user=api_key.user, action='api_call', object_type='APIKey', object_id=api_key.pk,
                 object_repr=str(api_key)[:255], organization=api_key.organization, request=request,
                 description=f'API {method} {getattr(django_request, "path", "")}'[:500],
                 extra_data={'api_key_prefix': api_key.key_prefix, 'method': method,
                             'key_level': api_key.role, 'key_scope': api_key.scope,
                             'key_resources': api_key.resource_scopes})

    # A Read-Only key never writes, whatever the endpoint (117.8). The views
    # check the level per action as well; this is the backstop.
    if writing and api_key.role == Role.READONLY:
        entry['success'] = False
        entry['extra_data']['refused'] = 'read_only_key'
        audit_or_report('api_call', **entry)
        raise exceptions.PermissionDenied(
            "This API key's permission level (Read-Only) does not allow changes.")

    # A key limited to resources reaches only those (51.85). Unrestricted
    # keys (every key made before) pass here; the other checks still apply.
    from . import resources
    allowed, resource, needed = resources.check(api_key, django_request)
    if not allowed:
        entry['success'] = False
        entry['extra_data']['refused'] = 'resource_scope'
        entry['extra_data']['resource'] = resource or ''
        entry['extra_data']['access_needed'] = needed
        audit_or_report('api_call', **entry)
        raise exceptions.PermissionDenied(resources.refusal_message(resource, needed))

    # Unrestricted (legacy) keys (51.92): their usage is counted so they can
    # be limited from observed use, and the install's retirement policy
    # applies (off by default; warn; or refuse from a date, audited).
    from . import legacy_keys
    legacy_keys.record_usage(api_key, django_request, writing)
    legacy_keys.enforce(api_key, request, django_request, entry)

    # Writes are recorded before they happen; reads continue when the audit
    # log is unavailable, and the failure is reported (C03, 117.10).
    if writing:
        try:
            require_audit('api_write', **entry)
        except AuditUnavailable:
            raise AuditUnavailableError()
    else:
        audit_or_report('api_call', **entry)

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

    request.current_organization = api_key.organization
    return api_key


def bearer_key(request):
    """The plaintext key from `Authorization: Bearer <key>`, or None."""
    parts = (request.META.get('HTTP_AUTHORIZATION', '') or '').split()
    if len(parts) != 2 or parts[0].lower() != 'bearer':
        return None
    return parts[1]


def authenticate_plain_request(request):
    """For plain Django views that accept an API key: (api_key, None) or
    (None, JsonResponse with the refusal). Same rules as the REST API."""
    from django.http import JsonResponse
    plaintext = bearer_key(request)
    if not plaintext:
        return None, JsonResponse({'error': 'Authorization: Bearer <api_key> required.'}, status=401)
    try:
        api_key = establish(request, plaintext)
    except exceptions.APIException as exc:
        body = {'error': str(exc.detail)}
        response = JsonResponse(body, status=exc.status_code)
        if isinstance(exc, exceptions.Throttled) and exc.wait:
            response['Retry-After'] = str(int(exc.wait))
        return None, response
    request.user = api_key.user
    return api_key, None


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

        api_key = establish(request, parts[1])
        return (api_key.user, None)

    def authenticate_header(self, request):
        return self.keyword

    def get_client_ip(self, request):
        """Client IP; X-Forwarded-For is honoured only from trusted proxies."""
        from core.client_ip import get_client_ip
        return get_client_ip(request)
