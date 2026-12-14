"""
Passkeys (Phase 111.1): WebAuthn credentials as a second factor at sign-in
and as the second factor of step-up confirmation.

Relying party: the origin is WEBAUTHN_ORIGIN (environment / settings) when
set, else Settings → General → Site URL, else the origin of the request
(whose host Django has already checked against ALLOWED_HOSTS). The rpId is
that origin's host name; it must be a domain (browsers refuse IP addresses,
except localhost). Registered passkeys work only on that host name.

Challenges are 32 random bytes kept in the server-side session with a
purpose, the user and a 5-minute expiry; every verification consumes the
challenge first, whether it succeeds or not, so a challenge is never usable
twice.

User verification (PIN / biometric on the authenticator) is "preferred" for
registration and the sign-in second factor (the password is the first
factor) and "required" for step-up, which then confirms a sensitive action
with password + passkey + user verification.
"""
import hashlib
import json
import logging
import secrets
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from . import webauthn
from .webauthn import WebAuthnError, b64url_decode, b64url_encode

logger = logging.getLogger(__name__)

SESSION_CHALLENGE = 'passkey_challenge'
SESSION_FAILURES = 'passkey_failures'
CHALLENGE_TTL = 300
MAX_PASSKEYS = 10
MAX_VERIFY_FAILURES = 5
TIMEOUT_MS = 120000

PURPOSE_REGISTER = 'register'
PURPOSE_SIGN_IN = 'sign_in'
PURPOSE_STEP_UP = 'step_up'
PURPOSES = (PURPOSE_REGISTER, PURPOSE_SIGN_IN, PURPOSE_STEP_UP)  # + PURPOSE_SECURITY_KEY (151.11)


class PasskeyError(Exception):
    def __init__(self, code, message='The passkey could not be verified.'):
        super().__init__(code)
        self.code = code
        self.message = message


# --- relying party -------------------------------------------------------------

def _origin_of(url):
    parts = urlsplit((url or '').strip())
    if parts.scheme not in ('https', 'http') or not parts.hostname:
        return ''
    origin = f'{parts.scheme}://{parts.hostname}'
    default = 443 if parts.scheme == 'https' else 80
    if parts.port and parts.port != default:
        origin += f':{parts.port}'
    return origin


def relying_party(request):
    """(rp_id, origin) for this installation."""
    origin = _origin_of(getattr(settings, 'WEBAUTHN_ORIGIN', '') or '')
    if not origin:
        try:
            from core.models import SystemSetting
            origin = _origin_of(SystemSetting.get_settings().site_url)
        except Exception:
            origin = ''
    if not origin and settings.DEBUG:
        # Development only: in production the origin must be configured, so a
        # passkey is never bound to whatever Host header a request carried.
        origin = _origin_of(request.build_absolute_uri('/'))
    rp_id = urlsplit(origin).hostname if origin else None
    if not rp_id:
        raise PasskeyError('no_origin', 'Passkeys need the Site URL (Settings → General) or WEBAUTHN_ORIGIN '
                                        'to be set to this installation\'s https address.')
    return rp_id, origin


def user_handle(user) -> bytes:
    """Stable, opaque WebAuthn user handle (no database id is revealed)."""
    return salted_hmac('accounts.passkeys.user_handle', str(user.pk)).digest()[:32]


def credential_hash(raw_id: bytes) -> str:
    return hashlib.sha256(raw_id).hexdigest()


def user_passkeys(user):
    from .models import PasskeyCredential
    return PasskeyCredential.objects.filter(user=user, confirmed=True)


def has_passkey(user) -> bool:
    return bool(user and user.is_authenticated and user_passkeys(user).exists())


# --- audit ---------------------------------------------------------------------

def audit(request, action, description, *, success=True, credential=None, extra=None):
    try:
        from audit.models import AuditLog
        from core.client_ip import get_client_ip
        AuditLog.log(
            user=request.user if request.user.is_authenticated else None,
            action=action, object_type='passkey',
            object_id=getattr(credential, 'pk', None),
            object_repr=(getattr(credential, 'name', '') or '')[:255],
            description=description, ip_address=get_client_ip(request) or None,
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255], path=request.path[:500],
            extra_data=dict(extra or {}, source='passkeys'), success=success,
        )
    except Exception:
        logger.exception('Could not write passkey audit entry')


# --- challenges ----------------------------------------------------------------

def _issue_challenge(request, purpose):
    challenge = secrets.token_bytes(32)
    request.session[SESSION_CHALLENGE] = {
        'purpose': purpose, 'challenge': b64url_encode(challenge),
        'user': request.user.pk, 'expires': int(time.time()) + CHALLENGE_TTL,
    }
    return challenge


def _consume_challenge(request, purpose) -> bytes:
    """The pending challenge for `purpose`, removed from the session."""
    stored = request.session.pop(SESSION_CHALLENGE, None)
    if not isinstance(stored, dict) or stored.get('purpose') != purpose \
            or stored.get('user') != request.user.pk:
        raise PasskeyError('no_challenge', 'Start again: there is no passkey request waiting.')
    expires = stored.get('expires')
    if not isinstance(expires, int) or expires < int(time.time()):
        raise PasskeyError('expired_challenge', 'The passkey request expired. Start again.')
    return b64url_decode(stored.get('challenge'), 'challenge')


def _payload(body):
    if isinstance(body, (bytes, bytearray)):
        if len(body) > 64 * 1024:
            raise PasskeyError('bad_request', 'The request is too large.')
        try:
            body = json.loads(body.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise PasskeyError('bad_request', 'The request could not be read.')
    if not isinstance(body, dict):
        raise PasskeyError('bad_request', 'The request could not be read.')
    return body


# --- registration ----------------------------------------------------------------

def registration_options(request):
    rp_id, _ = relying_party(request)
    user = request.user
    challenge = _issue_challenge(request, PURPOSE_REGISTER)
    return {
        'challenge': b64url_encode(challenge),
        'rp': {'id': rp_id, 'name': 'Clientst0r'},
        'user': {'id': b64url_encode(user_handle(user)), 'name': user.username[:64],
                 'displayName': (user.get_full_name() or user.username)[:64]},
        'pubKeyCredParams': [{'type': 'public-key', 'alg': webauthn.ALG_ES256},
                             {'type': 'public-key', 'alg': webauthn.ALG_RS256}],
        'timeout': TIMEOUT_MS,
        'attestation': 'none',
        'authenticatorSelection': {'residentKey': 'preferred', 'userVerification': 'preferred'},
        'excludeCredentials': [{'type': 'public-key', 'id': c.credential_id}
                               for c in user_passkeys(user)],
    }


def _clean_name(name):
    name = ' '.join(str(name or '').split())[:64] or 'Passkey'
    if name.lower() in ('default', 'backup'):  # reserved by django-two-factor-auth
        name = f'Passkey ({name})'
    return name


def register(request, body):
    """Verify a navigator.credentials.create() response and store the passkey."""
    from .models import PasskeyCredential
    data = _payload(body)
    challenge = _consume_challenge(request, PURPOSE_REGISTER)
    if user_passkeys(request.user).count() >= MAX_PASSKEYS:
        raise PasskeyError('too_many', f'You can register at most {MAX_PASSKEYS} passkeys.')
    rp_id, origin = relying_party(request)
    response = data.get('response') if isinstance(data.get('response'), dict) else {}
    try:
        raw_id = b64url_decode(data.get('rawId'), 'rawId')
        result = webauthn.verify_registration(
            client_data_json=b64url_decode(response.get('clientDataJSON'), 'clientDataJSON'),
            attestation_object=b64url_decode(response.get('attestationObject'), 'attestationObject'),
            challenge=challenge, rp_id=rp_id, origins=[origin])
    except WebAuthnError as exc:
        raise PasskeyError(exc.code)
    if raw_id != result.credential_id:
        raise PasskeyError('id_mismatch')
    digest = credential_hash(result.credential_id)
    if PasskeyCredential.objects.filter(credential_hash=digest).exists():
        raise PasskeyError('duplicate', 'This passkey is already registered.')
    aaguid = result.aaguid.hex()
    return PasskeyCredential.objects.create(
        user=request.user, name=_clean_name(data.get('name')), confirmed=True,
        credential_id=b64url_encode(result.credential_id), credential_hash=digest,
        public_key=result.public_key, alg=result.alg, sign_count=result.sign_count,
        aaguid=(f'{aaguid[:8]}-{aaguid[8:12]}-{aaguid[12:16]}-{aaguid[16:20]}-{aaguid[20:]}'
                if len(aaguid) == 32 else ''),
        attestation_format=result.fmt, backup_eligible=result.backup_eligible,
        backup_state=result.backup_state)


# --- security keys (151.11, WP-07) ------------------------------------------------------

PURPOSE_SECURITY_KEY = 'security_key'
MAX_TRANSPORTS = ('usb', 'nfc', 'ble', 'internal', 'hybrid', 'smart-card')


def security_key_registration_options(request):
    """Like registration_options, but asks a roaming authenticator for its
    attestation with user verification required (ARCHITECTURE §5.2)."""
    rp_id, _ = relying_party(request)
    user = request.user
    challenge = _issue_challenge(request, PURPOSE_SECURITY_KEY)
    return {
        'challenge': b64url_encode(challenge),
        'rp': {'id': rp_id, 'name': 'Clientst0r'},
        'user': {'id': b64url_encode(user_handle(user)), 'name': user.username[:64],
                 'displayName': (user.get_full_name() or user.username)[:64]},
        'pubKeyCredParams': [{'type': 'public-key', 'alg': webauthn.ALG_ES256},
                             {'type': 'public-key', 'alg': webauthn.ALG_RS256}],
        'timeout': TIMEOUT_MS,
        'attestation': 'direct',
        'authenticatorSelection': {'authenticatorAttachment': 'cross-platform', 'residentKey': 'discouraged',
                                   'requireResidentKey': False, 'userVerification': 'required'},
        'excludeCredentials': [{'type': 'public-key', 'id': c.credential_id}
                               for c in user_passkeys(user)],
    }


def register_security_key(request, body):
    """Verify a security-key registration (attestation checked against the
    approved authenticators) and store it, classified. Returns the
    credential and the attestation result (for the message shown)."""
    from . import hardware_keys, webauthn_attestation
    from .models import PasskeyCredential
    data = _payload(body)
    challenge = _consume_challenge(request, PURPOSE_SECURITY_KEY)
    if user_passkeys(request.user).count() >= MAX_PASSKEYS:
        raise PasskeyError('too_many', f'You can register at most {MAX_PASSKEYS} passkeys and security keys.')
    rp_id, origin = relying_party(request)
    response = data.get('response') if isinstance(data.get('response'), dict) else {}
    try:
        raw_id = b64url_decode(data.get('rawId'), 'rawId')
        reg = webauthn_attestation.verify_security_key_registration(
            client_data_json=b64url_decode(response.get('clientDataJSON'), 'clientDataJSON'),
            attestation_object=b64url_decode(response.get('attestationObject'), 'attestationObject'),
            challenge=challenge, rp_id=rp_id, origins=[origin], trust_roots_for=hardware_keys.trust_roots_for)
    except WebAuthnError as exc:
        raise PasskeyError(exc.code)
    result = reg.credential
    if raw_id != result.credential_id:
        raise PasskeyError('id_mismatch')
    digest = credential_hash(result.credential_id)
    if PasskeyCredential.objects.filter(credential_hash=digest).exists():
        raise PasskeyError('duplicate', 'This key is already registered.')
    transports = response.get('transports')
    transports = ','.join(t for t in transports if t in MAX_TRANSPORTS)[:100] if isinstance(transports, list) else ''
    hardware_class, verified, root = hardware_keys.class_at_registration(reg)
    cred = PasskeyCredential.objects.create(
        user=request.user, name=_clean_name(data.get('name') or 'Security key'), confirmed=True,
        credential_id=b64url_encode(result.credential_id), credential_hash=digest,
        public_key=result.public_key, alg=result.alg, sign_count=result.sign_count,
        aaguid=reg.aaguid, attestation_format=result.fmt, backup_eligible=result.backup_eligible,
        backup_state=result.backup_state, security_key=True, attestation_verified=verified,
        attestation_chain_fingerprint=root, transports=transports, hardware_class=hardware_class)
    return cred, reg.attestation


# --- authentication ----------------------------------------------------------------

def authentication_options(request, purpose, hardware_only=False):
    if purpose not in (PURPOSE_SIGN_IN, PURPOSE_STEP_UP):
        raise PasskeyError('bad_request')
    rp_id, _ = relying_party(request)
    creds = [c for c in user_passkeys(request.user) if not c.clone_warning]
    if hardware_only:
        # 151.11: a vault requirement for an approved hardware key; only those are offered.
        from .hardware_keys import is_approved_hardware
        creds = [c for c in creds if is_approved_hardware(c)]
        if not creds:
            raise PasskeyError('no_hardware_key', 'You have no approved security key.')
    if not creds:
        raise PasskeyError('no_passkey', 'You have no usable passkey.')
    challenge = _issue_challenge(request, purpose)
    return {
        'challenge': b64url_encode(challenge), 'rpId': rp_id, 'timeout': TIMEOUT_MS,
        'userVerification': 'required' if purpose == PURPOSE_STEP_UP else 'preferred',
        'allowCredentials': [{'type': 'public-key', 'id': c.credential_id} for c in creds],
    }


def authenticate(request, body, purpose):
    """Verify a navigator.credentials.get() response for the signed-in user;
    returns the PasskeyCredential. Step-up requires user verification."""
    from .models import PasskeyCredential
    data = _payload(body)
    challenge = _consume_challenge(request, purpose)
    rp_id, origin = relying_party(request)
    response = data.get('response') if isinstance(data.get('response'), dict) else {}
    try:
        raw_id = b64url_decode(data.get('rawId'), 'rawId')
    except WebAuthnError as exc:
        raise PasskeyError(exc.code)
    # Only the signed-in user's own passkeys: another user's credential id is
    # simply unknown here.
    with transaction.atomic():
        cred = (PasskeyCredential.objects.select_for_update()
                .filter(user=request.user, confirmed=True, credential_hash=credential_hash(raw_id))
                .first())
        if cred is None:
            raise PasskeyError('unknown_credential')
        if cred.clone_warning:
            raise PasskeyError('clone_warning', 'This passkey is blocked: remove it and register it again.')
        challenge_hash = hashlib.sha256(challenge).hexdigest()
        if cred.last_challenge_hash and constant_time_compare(cred.last_challenge_hash, challenge_hash):
            # The same assertion again (double submit or a concurrent request
            # that copied the session before the first consumed the challenge).
            raise PasskeyError('replay', 'That passkey response was already used. Start again.')
        try:
            handle = response.get('userHandle')
            if handle and b64url_decode(handle, 'userHandle') != user_handle(request.user):
                raise WebAuthnError('wrong_user')
            result = webauthn.verify_authentication(
                client_data_json=b64url_decode(response.get('clientDataJSON'), 'clientDataJSON'),
                authenticator_data=b64url_decode(response.get('authenticatorData'), 'authenticatorData'),
                signature=b64url_decode(response.get('signature'), 'signature'),
                challenge=challenge, rp_id=rp_id, origins=[origin],
                public_key=bytes(cred.public_key), alg=cred.alg,
                stored_sign_count=cred.sign_count, require_uv=(purpose == PURPOSE_STEP_UP))
        except WebAuthnError as exc:
            if exc.code == 'sign_count':
                cred.clone_warning = True
                cred.save(update_fields=['clone_warning'])
                audit(request, 'login_failed',
                      'Passkey signature counter went backwards: possible cloned authenticator; '
                      'the passkey is blocked', success=False, credential=cred,
                      extra={'code': 'sign_count', 'purpose': purpose})
                # The error is raised after the atomic block, so the block is kept.
                return_error = PasskeyError('sign_count', 'This passkey is blocked: remove it and register it again.')
            else:
                return_error = PasskeyError(exc.code)
        else:
            return_error = None
            cred.sign_count = result.sign_count
            cred.backup_state = result.backup_state
            cred.last_used_at = timezone.now()
            cred.last_challenge_hash = challenge_hash
            cred.save(update_fields=['sign_count', 'backup_state', 'last_used_at', 'last_challenge_hash'])
    if return_error is not None and return_error.code == 'sign_count':
        # A cloned authenticator may already hold a verified session: end all
        # of this user's sessions, not only the request that tripped the check.
        from . import session_epoch
        session_epoch.sign_out(cred.user, session_epoch.SCOPE_ALL, request=request,
                               reason='passkey signature counter went backwards')
    if return_error:
        raise return_error
    return cred


def record_failure(request) -> int:
    count = int(request.session.get(SESSION_FAILURES, 0) or 0) + 1
    request.session[SESSION_FAILURES] = count
    return count


def clear_failures(request):
    request.session.pop(SESSION_FAILURES, None)
