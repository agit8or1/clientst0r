"""The fields every vault audit row carries (roadmap 151.8, ARCHITECTURE §10.2).

``vault_audit_fields()`` builds the ``extra_data`` part of a vault audit row:

    event_class      'vault' (lets syslog / SIEM receivers of the external
                     copy filter vault events; the retention class uses it too)
    channel          web | portal | api | mobile | extension | system
    action           reveal, copy, totp, edit_secret, ... (vault.policy.ACTIONS)
    record_uuid      the entry's stable id: its UUID when the model has one,
                     else "<app.model>:<pk>"
    classification   the entry's classification (standard when unset)
    auth_method      how the actor proved who they are for this request:
                     password+otp, password, passkey, hw_key, session,
                     api_key, mobile_token, extension_token, system
    device_id        a one-way hash identifying the device (offline-device
                     cookie, extension token or mobile token id), or ''
    ticket_id        the ticket the access was made for, or None
    reason           the typed justification, truncated and passed through
                     the audit redaction; omitted on refusals
    result           allowed | denied | step_up | approval_required | error
    correlation_id   the request's X-Request-ID / correlation id
    policy_generation the vault policy generation the decision was made under
    approval_id      the VaultRevealRequest spent for this disclosure, or None

Timestamp, user, organization, IP address and user agent are AuditLog
columns. Nothing here reads, decrypts or stores a secret value: the builder
only looks at metadata, request attributes and the policy decision, and the
row is redacted again when it is saved (audit.redaction).

``require_security_audit()`` is the durable path for vault security changes
(key changes, policy changes, lockdowns, approvals): it raises
``audit.guard.AuditUnavailable`` when the row cannot be written, so the
caller refuses the change (fail closed).
"""
from __future__ import annotations

import hashlib
import hmac

REASON_MAX = 200
DEVICE_LABEL = b'clientst0r audit device v1'

AUTH_BY_CHANNEL = {
    'api': 'api_key',
    'mobile': 'mobile_token',
    'extension': 'extension_token',
    'system': 'system',
}


def _device_hash(value) -> str:
    if not value:
        return ''
    return hmac.new(DEVICE_LABEL, str(value).encode(), hashlib.sha256).hexdigest()[:24]


def device_id(request) -> str:
    """A one-way identifier for the requesting device (never the cookie or
    token itself)."""
    if request is None:
        return ''
    ext = getattr(request, 'extension_token', None)
    if ext is not None and getattr(ext, 'pk', None) is not None:
        return _device_hash(f'extension:{ext.pk}')
    for attr in ('auth', 'api_key'):
        auth = getattr(request, attr, None)
        if auth is not None and getattr(auth, 'pk', None) is not None:
            return _device_hash(f'{type(auth).__name__}:{auth.pk}')
    try:
        from core.offline_pages import DEVICE_COOKIE
        cookie = (getattr(request, 'COOKIES', None) or {}).get(DEVICE_COOKIE)
    except Exception:  # noqa: BLE001 - no cookie support: no device id
        cookie = None
    return _device_hash(f'cookie:{cookie}') if cookie else ''


def _has_otp(user) -> bool:
    try:
        from django_otp import user_has_device
        return bool(user_has_device(user))
    except Exception:  # noqa: BLE001
        return False


def auth_method(request, channel) -> str:
    if channel in AUTH_BY_CHANNEL:
        return AUTH_BY_CHANNEL[channel]
    if request is None:
        return 'system'
    try:
        from tech_access.protected import fresh_auth_detail
        detail = fresh_auth_detail(request)
    except Exception:  # noqa: BLE001 - no session: no step-up detail
        detail = {}
    via = (detail or {}).get('via') or ''
    if via == 'passkey':
        return 'hw_key' if detail.get('hardware_class') else 'passkey'
    if via == 'password':
        user = getattr(request, 'user', None)
        return 'password+otp' if user is not None and _has_otp(user) else 'password'
    return 'session'


def record_uuid(credential) -> str:
    if credential is None:
        return ''
    for attr in ('record_uuid', 'uuid'):
        value = getattr(credential, attr, None)
        if value:
            return str(value)
    return f'{credential._meta.label_lower}:{credential.pk}'


def classification(credential, decision=None) -> str:
    policy = getattr(decision, 'policy', None)
    if policy is not None and getattr(policy, 'classification', None):
        return policy.classification
    if credential is None:
        return ''
    try:
        from vault.classification import classification_of
        return classification_of(credential)
    except Exception:  # noqa: BLE001
        return getattr(credential, 'classification', '') or 'standard'


def clean_reason(reason) -> str:
    if not reason:
        return ''
    from .redaction import redact_text
    text = ' '.join(str(reason).split())
    if len(text) > REASON_MAX:
        text = text[:REASON_MAX - 1] + '…'
    return redact_text(text)


def _policy_generation(request):
    try:
        from vault.policy_state import policy_generation
        return int(policy_generation(request))
    except Exception:  # noqa: BLE001 - recorded as unknown
        return None


def _correlation(request) -> str:
    try:
        from .guard import correlation_id
        return correlation_id(request) or ''
    except Exception:  # noqa: BLE001
        return ''


def _result(decision, result):
    if result:
        return result
    if decision is None:
        return 'allowed'
    outcome = getattr(decision, 'outcome', '') or ''
    return {'allow': 'allowed', 'deny': 'denied'}.get(outcome, outcome or 'denied')


def find_spent_approval(credential, user, decision=None):
    """The id of the approval this disclosure just spent (claimed moments
    before in the same transaction by vault.permissions.claim_approval), or
    None when the entry needs no approval."""
    if credential is None or user is None or getattr(user, 'pk', None) is None:
        return None
    policy = getattr(decision, 'policy', None)
    if not (getattr(credential, 'requires_reveal_approval', False)
            or (policy is not None and getattr(policy, 'approval_required', False))):
        return None
    try:
        from datetime import timedelta
        from django.utils import timezone
        from vault.models import Password, VaultRevealRequest
        if not isinstance(credential, Password):
            return None
        return (VaultRevealRequest.objects
                .filter(password=credential, requester=user,
                        revealed_at__gte=timezone.now() - timedelta(minutes=2))
                .order_by('-revealed_at', '-pk').values_list('pk', flat=True).first())
    except Exception:  # noqa: BLE001
        return None


def vault_audit_fields(request, credential=None, *, action, channel=None, access=None, decision=None,
                       result='', ticket_id=None, reason=None, approval_id=None, include_reason=True) -> dict:
    """The §10.2 fields for one vault audit row (no secrets, see module doc)."""
    if access is not None:
        request = request if request is not None else getattr(access, 'request', None)
        credential = credential if credential is not None else getattr(access, 'credential', None)
        channel = channel or getattr(access, 'channel', None)
        ticket_id = ticket_id if ticket_id is not None else getattr(access, 'ticket_id', None)
        reason = reason if reason is not None else getattr(access, 'reason', '')
    if not channel:
        try:
            from vault.policy import channel_for
            channel = channel_for(request)
        except Exception:  # noqa: BLE001
            channel = 'web'
    fields = {
        'event_class': 'vault',
        'channel': channel,
        'action': action,
        'record_uuid': record_uuid(credential),
        'classification': classification(credential, decision),
        'auth_method': auth_method(request, channel),
        'device_id': device_id(request),
        'ticket_id': ticket_id,
        'result': _result(decision, result),
        'correlation_id': _correlation(request),
        'policy_generation': _policy_generation(request),
        'approval_id': approval_id,
    }
    if include_reason:
        fields['reason'] = clean_reason(reason)
    return fields


def require_security_audit(operation, *, user=None, request=None, description, object_type='vault_security_event',
                           object_id=None, object_repr='', organization=None, action='update', extra=None,
                           success=True):
    """Durable audit row for a vault security change (key, policy, lockdown,
    approval). Raises audit.guard.AuditUnavailable when it cannot be written;
    run it inside the change's transaction so both commit or neither does."""
    from .guard import require_audit
    data = vault_audit_fields(request, None, action=operation, channel='system' if request is None else None,
                              result='allowed' if success else 'error', include_reason=False)
    data.update(extra or {})
    data['event'] = data.get('event') or operation
    return require_audit(operation, request=request, user=user, organization=organization, action=action,
                         object_type=object_type, object_id=object_id, object_repr=(object_repr or '')[:255],
                         description=description[:1000], extra_data=data, success=success)
