"""
Secrets at rest: one envelope format, two model fields, one token hasher.

Envelope
--------
Every secret the application must be able to read back (API keys, client
secrets, SMTP/LDAP passwords, HMAC shared secrets, integration credential
blobs) is stored as::

    enc2$<base64(version 0x02 || nonce(12) || AES-256-GCM ciphertext+tag)>

- The AES key is derived from APP_MASTER_KEY with HKDF-SHA256 under the
  context ``field_secrets_v1`` — the same construction as the v2 layer in
  ``vault.encryption_v2``, with its own purpose so a leak of one derived key
  says nothing about the others.
- The AAD is ``"<app_label>.<Model>.<field>"`` (plus ``"#<pk>"`` for a
  ``SealedTextField(bind_row=True)``). A ciphertext copied into a
  different column fails authentication instead of decrypting into the wrong
  place. (Rows are not bound individually: several of these rows are created
  before they have a primary key and some are re-parented between
  organizations by their edit forms, both of which per-row AAD would break.)
- The ``enc2$`` prefix cannot occur in base64, so "is this already
  encrypted?" is an exact test, not a heuristic. Migrations and
  ``check_secrets_storage`` rely on that.

Fields
------
``EncryptedTextField``
    Transparent: the Python attribute is the plaintext, the column holds the
    envelope. Use it for single secrets on ordinary models.

``EncryptedJSONField``
    Same, for a JSON value (e.g. webhook custom headers).

``SealedTextField``
    Not transparent: the attribute *is* the envelope. For columns whose model
    already exposes explicit ``set_*``/``get_*`` methods (integration
    credential blobs). It exists so tooling can discover the column and so
    the methods have one place to call (``field.seal()`` / ``field.unseal()``).

Tokens the application issues and only ever compares (browser-extension
bearer tokens, inbound webhook URL tokens) are never stored reversibly: see
``hash_token``.
"""
import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import struct

from django import forms
from django.conf import settings
from django.db import models

logger = logging.getLogger('vault')

ENVELOPE_PREFIX = 'enc2$'
ENVELOPE_VERSION = 2
KEY_CONTEXT_FIELD = b'field_secrets_v1'

# Shown in forms instead of a stored secret.
SECRET_PLACEHOLDER = 'Stored encrypted — leave blank to keep the current value'


class SecretFieldError(Exception):
    """Raised when an envelope cannot be opened (wrong key, tampered value)."""


# ---------------------------------------------------------------------------
# Envelope primitives
# ---------------------------------------------------------------------------

V3_ENVELOPE_PREFIX = 'enc3$'   # root-derived key (151.21, vault.secret_fields_v3)


def is_sealed(value) -> bool:
    """An encrypted envelope of either format: ``enc2$`` (APP_MASTER_KEY) or
    ``enc3$`` (root-derived key, 151.21). Never re-sealed, never plaintext."""
    return isinstance(value, str) and (value.startswith(ENVELOPE_PREFIX) or value.startswith(V3_ENVELOPE_PREFIX))


def is_sealed_v2(value) -> bool:
    return isinstance(value, str) and value.startswith(ENVELOPE_PREFIX)


def is_sealed_v3(value) -> bool:
    return isinstance(value, str) and value.startswith(V3_ENVELOPE_PREFIX)


def _aad_bytes(aad) -> bytes:
    if isinstance(aad, bytes):
        return aad
    return str(aad or '').encode('utf-8')


def seal(plaintext: str, aad: str) -> str:
    """Encrypt `plaintext` into an envelope bound to `aad`."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from .encryption_v2 import derive_key

    if plaintext is None:
        raise ValueError('Cannot seal None')
    if not isinstance(plaintext, str):
        plaintext = str(plaintext)
    key = derive_key(KEY_CONTEXT_FIELD)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode('utf-8'), _aad_bytes(aad))
    blob = struct.pack('B', ENVELOPE_VERSION) + nonce + ct
    return ENVELOPE_PREFIX + base64.b64encode(blob).decode('ascii')


def seal_current(plaintext: str, aad: str) -> str:
    """Seal in the format writes use now: ``enc3$`` under the root-derived key
    while ``VaultCryptoState.field_writes`` is on (151.21), ``enc2$`` otherwise.
    Model fields write through this; ``seal`` stays ``enc2$`` for migrations
    and values that are not model columns."""
    from . import secret_fields_v3 as v3
    if v3.use_for(aad):
        return v3.seal(plaintext, aad)
    return seal(plaintext, aad)


_V3_COLUMN_AADS = None


def _legacy_field_read_refused(aad) -> bool:
    """151.18 finalize: enc2$ reads are refused in every column that takes enc3$
    (the vault license key column keeps its enc2$ layer and is never refused)."""
    global _V3_COLUMN_AADS
    from . import secret_fields_v3 as v3
    if _V3_COLUMN_AADS is None:
        # Model columns only: values sealed outside a column (a pending TOTP
        # secret in the session) keep enc2$ and are never refused.
        _V3_COLUMN_AADS = frozenset(f.aad for _m, f in v3.iter_fields())
    if str(aad or '').split('#', 1)[0] not in _V3_COLUMN_AADS:
        return False
    from .crypto.keys import legacy_reads_refused
    return legacy_reads_refused()


def unseal(value: str, aad: str) -> str:
    """Decrypt an envelope. ``enc3$`` opens with the root key it names (no
    fallback); ``enc2$`` tries the current key, then APP_MASTER_KEY_PREVIOUS."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from .encryption import get_decryption_keys
    from .encryption_v2 import derive_key

    if is_sealed_v3(value):
        from . import secret_fields_v3 as v3
        return v3.unseal(value, aad)
    if not is_sealed_v2(value):
        raise SecretFieldError('Value is not an encrypted envelope')
    if _legacy_field_read_refused(aad):
        raise SecretFieldError('Refused: enc2$ values in this column are switched off (the vault migration '
                               'was finalized)')
    try:
        blob = base64.b64decode(value[len(ENVELOPE_PREFIX):], validate=True)
    except (binascii.Error, ValueError) as e:
        raise SecretFieldError(f'Malformed envelope: {type(e).__name__}') from None
    if len(blob) < 1 + 12 + 16 or blob[0] != ENVELOPE_VERSION:
        raise SecretFieldError('Malformed envelope')
    nonce, ct = blob[1:13], blob[13:]
    for master in get_decryption_keys():
        try:
            pt = AESGCM(derive_key(KEY_CONTEXT_FIELD, master)).decrypt(
                nonce, ct, _aad_bytes(aad))
            return pt.decode('utf-8')
        except Exception:
            continue
    raise SecretFieldError(
        'Could not decrypt value with APP_MASTER_KEY or APP_MASTER_KEY_PREVIOUS')


# ---------------------------------------------------------------------------
# Legacy decoding — values written before this module existed.
#
# 'plain'   the column held plaintext.
# 'auto'    the column held v1 ciphertext, v2 api-credential ciphertext
#           (org_id=0), or plaintext. Mirrors the "decrypt, else assume
#           plaintext" fallback the application used at read time, so
#           converting a row never changes the value the application used.
# 'v1'      the column held v1 ciphertext; failure raises.
# 'v1_json' a JSON object whose string values are v1 ciphertexts
#           (vault.encryption.encrypt_dict). Returns the decrypted JSON text.
# 'v1_json_key:<k>'  as v1_json, returning only key <k> of the object.
# ---------------------------------------------------------------------------

def _try_v1(value):
    from .encryption import decrypt, EncryptionError
    try:
        return True, decrypt(value)
    except (EncryptionError, Exception):
        return False, None


def _try_v2_api_org0(value):
    """vault.encryption_v2.decrypt_api_credentials(value, org_id=0), quietly."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from .encryption import get_decryption_keys
    from .encryption_v2 import derive_key, build_aad, KEY_CONTEXT_API_KEY
    try:
        blob = base64.b64decode(value, validate=True)
    except Exception:
        return False, None
    if len(blob) < 1 + 12 + 16 or blob[0] != 2:
        return False, None
    aad = build_aad(0, 'api_key', None)
    for master in get_decryption_keys():
        try:
            pt = AESGCM(derive_key(KEY_CONTEXT_API_KEY, master)).decrypt(blob[1:13], blob[13:], aad)
            return True, pt.decode('utf-8')
        except Exception:
            continue
    return False, None


def decode_legacy(value: str, mode: str = 'plain') -> str:
    """Return the plaintext a pre-envelope column value stood for."""
    if value is None or value == '':
        return value
    if mode == 'plain':
        return value
    if mode == 'auto':
        ok, pt = _try_v2_api_org0(value)
        if ok:
            return pt
        ok, pt = _try_v1(value)
        if ok:
            return pt
        return value
    if mode == 'v1':
        from .encryption import decrypt
        return decrypt(value)  # raises EncryptionError when it cannot
    if mode == 'v1_json' or mode.startswith('v1_json_key:'):
        from .encryption import decrypt_dict
        data = json.loads(value)
        if not isinstance(data, dict):
            raise SecretFieldError('Legacy credential blob is not a JSON object')
        data = decrypt_dict(data)
        if mode == 'v1_json':
            return json.dumps(data)
        return data.get(mode.split(':', 1)[1], '') or ''
    raise ValueError(f'Unknown legacy mode {mode!r}')


# ---------------------------------------------------------------------------
# Forms: never echo a stored secret.
# ---------------------------------------------------------------------------

class SecretInput(forms.PasswordInput):
    """Password input that never renders the stored value."""

    def __init__(self, attrs=None):
        attrs = {'autocomplete': 'new-password', 'placeholder': SECRET_PLACEHOLDER,
                 **(attrs or {})}
        super().__init__(attrs=attrs, render_value=False)


class SecretTextarea(forms.Textarea):
    """Textarea for multi-line secrets that never renders the stored value."""

    def __init__(self, attrs=None):
        attrs = {'placeholder': SECRET_PLACEHOLDER, 'autocomplete': 'off', **(attrs or {})}
        super().__init__(attrs=attrs)

    def format_value(self, value):
        return None


class SecretFormField(forms.CharField):
    """Blank input means "keep the stored value" (see save_form_data)."""
    widget = SecretInput

    def __init__(self, *args, **kwargs):
        kwargs['required'] = False
        kwargs.setdefault('strip', True)
        super().__init__(*args, **kwargs)

    def has_changed(self, initial, data):
        return bool(data)


def _ensure_secret_widget(field):
    """Swap a value-rendering widget for its non-rendering counterpart."""
    w = field.widget
    attrs = dict(getattr(w, 'attrs', {}) or {})
    if isinstance(w, (SecretInput, SecretTextarea)):
        return field
    if isinstance(w, forms.Textarea):
        field.widget = SecretTextarea(attrs=attrs)
    else:
        attrs.pop('value', None)
        field.widget = SecretInput(attrs=attrs)
    return field


# ---------------------------------------------------------------------------
# Model fields
# ---------------------------------------------------------------------------

class _AADMixin:
    def __init__(self, *args, aad=None, legacy='plain', bind_row=False, **kwargs):
        # `aad` pins the binding string; pass it explicitly before renaming a
        # model or field, or existing values will stop decrypting.
        # `bind_row` (SealedTextField only): the model seals with
        # `row_aad(pk)` = "<aad>#<pk>", so a ciphertext copied to another row
        # of the same column fails authentication too. Only for rows whose
        # primary key exists before the value is sealed (e.g. a UUID default)
        # and that are never re-parented.
        self._aad_override = aad
        self.legacy = legacy
        self.bind_row = bind_row
        super().__init__(*args, **kwargs)

    def row_aad(self, pk) -> str:
        if not self.bind_row:
            return self.aad
        # Normalise through the pk field so a raw-SQL value (a UUID stored as
        # 32 hex chars on SQLite / MySQL) binds the same as the model's pk.
        model = getattr(self, 'model', None)
        if model is not None:
            pk = model._meta.pk.to_python(pk)
        return f'{self.aad}#{pk}'

    def contribute_to_class(self, cls, name, *args, **kwargs):
        super().contribute_to_class(cls, name, *args, **kwargs)
        self.aad = self._aad_override or f'{cls._meta.app_label}.{cls.__name__}.{name}'

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self._aad_override:
            kwargs['aad'] = self._aad_override
        if self.legacy != 'plain':
            kwargs['legacy'] = self.legacy
        if self.bind_row:
            kwargs['bind_row'] = True
        return name, path, args, kwargs

    def seal(self, plaintext, aad=None):
        """Seal for this column (``aad`` overrides, e.g. ``row_aad(pk)``) in the
        current write format (``seal_current``)."""
        return seal_current(plaintext, aad or self.aad)

    def unseal(self, value):
        return unseal(value, self.aad)


class EncryptedTextField(_AADMixin, models.TextField):
    """Transparent encrypted text. See module docstring."""

    def from_db_value(self, value, expression, connection):
        if value is None or value == '':
            return value
        model = getattr(self, 'model', None)
        if model is not None and model._meta.app_label == 'vault':
            # Vault columns (license keys) never decrypt inside an AI /
            # diagnostic boundary (151.15, vault.ai_boundary).
            from .ai_boundary import assert_decrypt_allowed
            assert_decrypt_allowed(self.aad)
        if is_sealed(value):
            try:
                return unseal(value, self.aad)
            except SecretFieldError as e:
                # Leave the ciphertext in place rather than '' — saving the
                # row back must not erase a secret we could not read.
                logger.error('Cannot decrypt %s: %s', self.aad, e)
                return value
        # Written before encryption (or before the migration ran).
        try:
            return decode_legacy(value, self.legacy)
        except Exception:
            return value

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value is None or value == '' or is_sealed(value):
            return value
        return seal_current(value, self.aad)

    def value_to_string(self, obj):
        # dumpdata / serializers export ciphertext, never the secret.
        return self.get_prep_value(self.value_from_object(obj))

    def formfield(self, **kwargs):
        kwargs.setdefault('form_class', SecretFormField)
        kwargs.setdefault('widget', SecretInput)
        field = super().formfield(**kwargs)
        return _ensure_secret_widget(field)

    def save_form_data(self, instance, data):
        # An empty submission keeps the stored secret: the input is never
        # pre-filled, so empty means "not changing it", not "clear it".
        if data in (None, ''):
            return
        super().save_form_data(instance, data)


class EncryptedJSONField(EncryptedTextField):
    """Transparent encrypted JSON value (dict/list)."""

    def from_db_value(self, value, expression, connection):
        text = super().from_db_value(value, expression, connection)
        if text is None or text == '':
            return {} if text == '' else None
        if is_sealed(text):  # undecryptable — keep the envelope
            return text
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            return text

    def to_python(self, value):
        if isinstance(value, str) and value and not is_sealed(value):
            try:
                return json.loads(value)
            except ValueError:
                return value
        return value

    def get_prep_value(self, value):
        if value is None:
            return None
        if is_sealed(value):
            return value
        if not isinstance(value, str):
            value = json.dumps(value, sort_keys=True)
        if value == '':
            return value
        # Not super(): TextField.get_prep_value runs to_python, which would
        # turn the JSON text back into a dict before sealing.
        return seal_current(value, self.aad)

    def formfield(self, **kwargs):
        # JSON is edited through a purpose-built form field on the owning
        # form (see core.webhook_forms); never round-trip it raw.
        kwargs.setdefault('widget', SecretTextarea)
        return super().formfield(**kwargs)


class SealedTextField(_AADMixin, models.TextField):
    """Column holding an envelope that the model encrypts explicitly."""

    def unseal(self, value):
        model = getattr(self, 'model', None)
        if model is not None:
            from .ai_boundary import INTEGRATION_CREDENTIAL_APPS, assert_integration_decrypt_allowed
            if model._meta.app_label in INTEGRATION_CREDENTIAL_APPS:
                # 151.15: integration / service credentials are never opened
                # inside an AI / diagnostic boundary (least privilege).
                assert_integration_decrypt_allowed(self.aad)
        return super().unseal(value)

    def seal_json(self, data) -> str:
        if not data:
            return ''
        return self.seal(json.dumps(data))

    def unseal_json(self, value):
        """Envelope → dict. Pre-envelope values are decoded with `legacy`."""
        if not value:
            return {}
        if is_sealed(value):
            return json.loads(self.unseal(value))
        return json.loads(decode_legacy(value, self.legacy) or '{}')

    def unseal_text(self, value) -> str:
        if not value:
            return ''
        if is_sealed(value):
            return self.unseal(value)
        return decode_legacy(value, self.legacy) or ''


# ---------------------------------------------------------------------------
# Third-party columns with a fixed width: django-otp device secrets.
#
# TOTPDevice.key is a varchar(80) holding a hex seed (40 chars for the
# 20-byte seeds every enrolment path here generates). A standard envelope of
# that hex text is ~100 chars and would not fit, and the column belongs to
# django-otp's migrations, so it cannot be widened from here without the
# next django-otp release undoing it. Instead the *binary* seed is encrypted
# (same field key, AAD, and AES-256-GCM as `seal`) and written as
#
#     enc2h$<base64url-nopad(nonce(12) || ciphertext+tag)>
#
# which is 70 chars for a 20-byte seed (seeds up to 27 bytes fit).
#
# StaticToken.token is a varchar(16) holding a backup code that is only ever
# compared. It is stored as  h$<first 14 hex of hash_token(code)>  (56 bits
# of an HMAC keyed with API_KEY_SECRET; guessing is rate-limited by
# django-otp's throttling, and offline search needs the key).
#
# Both are wired onto the django-otp models by swapping the existing field
# instance's class (accounts.otp_storage.install, called from
# AccountsConfig.ready). The subclasses deconstruct as a plain CharField, so
# migration state for the third-party apps is unchanged.
# ---------------------------------------------------------------------------

HEX_ENVELOPE_PREFIX = 'enc2h$'
STATIC_TOKEN_HASH_PREFIX = 'h$'
STATIC_TOKEN_PURPOSE = 'otp_static.token'


def is_sealed_hex(value) -> bool:
    return isinstance(value, str) and value.startswith(HEX_ENVELOPE_PREFIX)


def seal_hex(hex_value: str, aad: str, max_length=None) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from .encryption_v2 import derive_key
    raw = binascii.unhexlify(hex_value.encode('ascii'))
    nonce = os.urandom(12)
    ct = AESGCM(derive_key(KEY_CONTEXT_FIELD)).encrypt(nonce, raw, _aad_bytes(aad))
    out = HEX_ENVELOPE_PREFIX + base64.urlsafe_b64encode(nonce + ct).decode('ascii').rstrip('=')
    if max_length and len(out) > max_length:
        raise ValueError(f'{aad}: secret too long to store encrypted '
                         f'({len(raw)} bytes; at most 27 fit)')
    return out


def unseal_hex(value: str, aad: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from .encryption import get_decryption_keys
    from .encryption_v2 import derive_key
    body = value[len(HEX_ENVELOPE_PREFIX):]
    try:
        blob = base64.urlsafe_b64decode(body + '=' * (-len(body) % 4))
    except (binascii.Error, ValueError) as e:
        raise SecretFieldError(f'Malformed envelope: {type(e).__name__}') from None
    if len(blob) < 12 + 16:
        raise SecretFieldError('Malformed envelope')
    for master in get_decryption_keys():
        try:
            pt = AESGCM(derive_key(KEY_CONTEXT_FIELD, master)).decrypt(
                blob[:12], blob[12:], _aad_bytes(aad))
            return binascii.hexlify(pt).decode('ascii')
        except Exception:
            continue
    raise SecretFieldError(
        'Could not decrypt value with APP_MASTER_KEY or APP_MASTER_KEY_PREVIOUS')


def hash_static_token(raw: str) -> str:
    return STATIC_TOKEN_HASH_PREFIX + hash_token(raw, STATIC_TOKEN_PURPOSE)[:14]


def is_hashed_static_token(value) -> bool:
    return (isinstance(value, str) and value.startswith(STATIC_TOKEN_HASH_PREFIX)
            and len(value) == len(STATIC_TOKEN_HASH_PREFIX) + 14)


class EncryptedHexKeyField(models.CharField):
    """Hex secret in a fixed-width column, encrypted as `enc2h$...`.

    Transparent like EncryptedTextField. Not declared on any model here: it
    replaces the class of django-otp's TOTPDevice.key field at startup.
    """

    aad = 'otp_totp.TOTPDevice.key'

    def from_db_value(self, value, expression, connection):
        if is_sealed_hex(value):
            try:
                return unseal_hex(value, self.aad)
            except SecretFieldError as e:
                logger.error('Cannot decrypt %s: %s', self.aad, e)
                return value
        return value  # pre-migration plaintext hex

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value in (None, '') or is_sealed_hex(value):
            return value
        return seal_hex(value, self.aad, self.max_length)

    def value_to_string(self, obj):
        return self.get_prep_value(self.value_from_object(obj))

    def deconstruct(self):
        name, _path, args, kwargs = super().deconstruct()
        return name, 'django.db.models.CharField', args, kwargs


class HashedStaticTokenField(models.CharField):
    """Backup code column that stores `h$<hash>` and compares by hash.

    Writes and lookups both go through get_prep_value, so django-otp's own
    ``token_set.filter(token=code)`` and ``token_set.create(token=code)``
    hash transparently. Reading returns the hash: codes cannot be shown
    again after they are generated.
    """

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value in (None, '') or is_hashed_static_token(value):
            return value
        return hash_static_token(value)

    def deconstruct(self):
        name, _path, args, kwargs = super().deconstruct()
        return name, 'django.db.models.CharField', args, kwargs


# ---------------------------------------------------------------------------
# Issued tokens: HMAC, never reversible.
# ---------------------------------------------------------------------------

def hash_token(raw: str, purpose: str) -> str:
    """HMAC-SHA256(API_KEY_SECRET, purpose || 0x00 || raw), hex.

    Same keying as api.models.hash_api_key, with a purpose prefix so a hash
    computed for one kind of token is useless as another.
    """
    key = settings.API_KEY_SECRET.encode('utf-8')
    msg = purpose.encode('utf-8') + b'\x00' + (raw or '').encode('utf-8')
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def looks_like_token_hash(value) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in '0123456789abcdef' for c in value))


# ---------------------------------------------------------------------------
# Discovery (rotation + audit tooling)
# ---------------------------------------------------------------------------

# Columns holding one-way hashes of issued tokens: (app_label, Model, field, format).
HASHED_SECRET_FIELDS = [
    ('vault', 'WebExtensionAuthToken', 'token_hash', 'hex64'),
    ('integrations', 'DistributorConnection', 'webhook_token_hash', 'hex64'),
    ('security_alerts', 'SecurityVendorConnection', 'webhook_token_hash', 'hex64'),
    ('security_alerts', 'SIEMWebhookEndpoint', 'token_hash', 'hex64'),
    ('threat_exposure', 'ConnectorDefinition', 'webhook_token_hash', 'hex64'),  # 119.21 webhook receivers
    ('api', 'APIKey', 'key_hash', 'hex64'),
    ('network_discovery', 'NetworkDiscoveryToken', 'token_hash', 'hex64'),
    ('network_discovery', 'DiscoverySite', 'key_hash', 'hex64'),
    ('core', 'SecureNote', 'access_password', 'django_password'),
    ('auth', 'User', 'password', 'django_password'),
    # v3.17.611
    ('api_mobile', 'MobileAuthToken', 'key_hash', 'hex64'),
    ('core', 'SecureNote', 'access_token_hash', 'hex64'),
    ('psa', 'TicketCSATSurvey', 'token_hash', 'hex64'),
    ('pulse', 'PulseResponse', 'token_hash', 'hex64'),  # pulse check answer links
    ('statuspage', 'StatusPage', 'token_hash', 'hex64'),
    ('core', 'OfflineDevice', 'token_hash', 'hex64'),  # 21.1 approved offline browsers
    ('scheduling', 'SchedulerWallboard', 'token_hash', 'hex64'),
    ('psa', 'Quote', 'customer_token_hash', 'hex64'),
    ('psa', 'QuoteRecipientLink', 'token_hash', 'hex64'),  # per-recipient quote sign links (65.15)
    ('psa', 'InvoiceViewLink', 'token_hash', 'hex64'),  # no-sign-in invoice links (65.15)
    ('otp_static', 'StaticToken', 'token', 'otp_static'),
    # Office edit-session access tokens (office.tokens, purpose office.access).
    ('office', 'AccessToken', 'token_hash', 'hex64'),
    # Contract signing links and e-mailed signing codes (contracts.signing).
    ('contracts', 'ContractAccessToken', 'token_hash', 'hex64'),
    ('contracts', 'ContractInvitation', 'code_hash', 'hex64'),
    # Wallboard display credentials / link tokens and TV pairing codes and
    # secrets (reports.displays).
    ('reports', 'WallboardDisplay', 'credential_hash', 'hex64'),
    ('reports', 'WallboardDisplay', 'previous_credential_hash', 'hex64'),  # rotation (83.6)
    ('reports', 'WallboardPairingRequest', 'code_hash', 'hex64'),
    ('reports', 'WallboardPairingRequest', 'secret_hash', 'hex64'),
    # Passkeys (111.1): SHA-256 of the credential id (lookup key) and of the
    # last accepted challenge (replay check).
    ('accounts', 'PasskeyCredential', 'credential_hash', 'hex64'),
    ('accounts', 'PasskeyCredential', 'last_challenge_hash', 'hex64'),
    # Document share links (107.2): SHA-256 of the link token; optional password.
    ('docs', 'DocumentShareLink', 'token_hash', 'hex64'),
    ('docs', 'DocumentShareLink', 'password_hash', 'django_password'),
]

# Columns encrypted by their model with vault.encryption_v2 and a per-row AAD
# (organization / user). (app_label, Model, field, context name, aad builder)
# The aad builder receives the row's values for the listed columns.
V2_ROW_FIELDS = [
    ('vault', 'Password', 'encrypted_password', 'KEY_CONTEXT_PASSWORD',
     ('organization_id',), lambda org: dict(org_id=org, record_type='password', record_id=None)),
    ('vault', 'Password', 'otp_secret', 'KEY_CONTEXT_TOTP',
     ('organization_id',), lambda org: dict(org_id=org, record_type='totp', record_id=None)),
    ('vault', 'Password', 'encrypted_notes', 'KEY_CONTEXT_PASSWORD',
     ('organization_id',), lambda org: dict(org_id=org, record_type='password_notes', record_id=None)),
    ('vault', 'PersonalVault', 'encrypted_content', 'KEY_CONTEXT_GENERIC',
     ('user_id',), lambda uid: dict(org_id=None, record_type='personal_vault', record_id=uid)),
]

# Secret-looking columns that are knowingly NOT encrypted or hashed, with the
# reason. check_secrets_storage reports these as accepted risks rather than
# failures; anything secret-named that is in none of the lists fails it.
ACCEPTED_PLAINTEXT_FIELDS = {
    ('field_ops', 'MobileDevice', 'expo_push_token'):
        'Push-notification address issued by Expo, not an authentication secret: '
        'it can only be used to send notifications to the device through Expo\'s '
        'push service, and the server must read it back to do exactly that.',
    ('vault', 'VaultKeyRotationJob', 'claim_token'):
        'Lease id of the runner that holds a key rotation job (151.10), not a secret: '
        'it grants nothing on its own and only lets that runner commit its next batch; '
        'the claim is re-checked by a conditional UPDATE together with the heartbeat.',
    ('vault', 'VaultUserKeypair', 'wrapped_private_key'):
        'High-security vault mode (151.16): already AES-256-GCM ciphertext produced in the '
        'browser under a key derived from the user\'s vault passphrase (PBKDF2-SHA256, '
        '600,000 rounds). The server never holds that key and never sees the private key, '
        'so sealing it again under the server master key would add nothing an attacker '
        'with the master key could not also read; shape and length are validated in '
        'vault/hostproof.py.',
    ('vault', 'VaultUserKeypair', 'recovery_wrapped_private_key'):
        'High-security vault mode recovery copy (151.19): the user\'s private key wrapped '
        'in the browser to the organisation recovery public key; only the holder of the '
        'offline recovery file can open it. Same reasoning as wrapped_private_key.',
    ('vault', 'VaultUserKeypair', 'kit_wrapped_private_key'):
        'High-security vault personal recovery kit (151.19): the user\'s private key wrapped '
        'in the browser (AES-256-GCM) under a key derived (HKDF-SHA256) from a 256-bit random '
        'code that is shown once to the user and never sent to the server. Same reasoning as '
        'wrapped_private_key; shape and length are validated in vault/hostproof_keys.py.',
}

# Columns sealed to a key other than the vault master key, on purpose: the
# AI gateway worker opens them without ever holding the master key. They are
# not re-encrypted by rotate_encryption_key; check_secrets_storage requires
# every non-empty value to carry the given envelope prefix.
# (app_label, Model, field) -> (prefix, reason).
GATEWAY_SEALED_FIELDS = {
    ('psa_ai', 'AIModelProfile', 'sealed_api_key'):
        ('aigw1.', 'AI provider API key sealed to the AI gateway key '
                   '(psa_ai/services/gateway_keys.py), so only the gateway can open it.'),
}

# Tables whose rows are raw credentials and must stay empty. They exist only
# because historical migrations reference the app; check_secrets_storage
# fails on any row. (app_label, Model) -> reason.
RETIRED_SECRET_TABLES = {
    ('authtoken', 'Token'):
        'DRF tokens stored raw. Replaced by api_mobile.MobileAuthToken (hashed) in '
        'v3.17.611; nothing authenticates against this table any more.',
}

# Secret-sounding names that are not secrets.
NOT_SECRET_FIELD_NAMES = {
    'password_type', 'p256dh_key', 'credential_id', 'idempotency_key',
    'notification_key', 'ssl_expiry_notified_key', 'domain_expiry_notified_key',
    'key_prefix', 'api_key_prefix', 'token_prefix', 'otp_issuer', 'auth_source',
    'ticket_priority_code',
}

SECRET_NAME_RE = (
    r'(password|passwd|passphrase|secret|token|api_?key|apikey|private_key|'
    r'credential|_pat$|^pat$|bind_password|auth_key|license_key|custom_headers)'
)


def iter_envelope_fields():
    """Yield (model, field) for every EncryptedTextField / SealedTextField."""
    from django.apps import apps
    for model in apps.get_models():
        if model._meta.proxy or not model._meta.managed:
            continue
        for f in model._meta.concrete_fields:
            if isinstance(f, (EncryptedTextField, SealedTextField)):
                yield model, f


def iter_hex_envelope_fields():
    """Yield (model, field) for every EncryptedHexKeyField (django-otp seeds)."""
    from django.apps import apps
    for model in apps.get_models():
        for f in model._meta.concrete_fields:
            if isinstance(f, EncryptedHexKeyField):
                yield model, f


# ---------------------------------------------------------------------------
# Migration helper
# ---------------------------------------------------------------------------

def seal_existing_rows(apps, schema_editor, app_label, model_name, field_name,
                       aad=None, legacy='plain'):
    """Encrypt every non-empty, not-yet-sealed value of one column in place.

    Raw SQL on purpose: the historical model's field would transparently
    decrypt/encrypt and hide what is actually in the column. Idempotent —
    sealed values are skipped. Returns the number of rows converted.
    """
    model = apps.get_model(app_label, model_name)
    field = model._meta.get_field(field_name)
    aad = aad or f'{app_label}.{model_name}.{field_name}'
    conn = schema_editor.connection
    qn = conn.ops.quote_name
    table, col, pk = qn(model._meta.db_table), qn(field.column), qn(model._meta.pk.column)
    converted = 0
    with conn.cursor() as cur:
        cur.execute(f'SELECT {pk}, {col} FROM {table} WHERE {col} IS NOT NULL')
        rows = cur.fetchall()
    for row_pk, value in rows:
        if value in (None, '') or is_sealed(value):
            continue
        if isinstance(value, (dict, list)):  # JSON column read by a driver
            value = json.dumps(value, sort_keys=True)
        try:
            plaintext = decode_legacy(value, legacy)
        except Exception as e:
            logger.error('seal_existing_rows: %s pk=%s left unchanged: %s', aad, row_pk, type(e).__name__)
            continue
        if plaintext in (None, ''):
            new_value = ''
        else:
            new_value = seal(plaintext, aad)
        with conn.cursor() as cur:
            cur.execute(f'UPDATE {table} SET {col} = %s WHERE {pk} = %s', [new_value, row_pk])
        converted += 1
    return converted


def encode_legacy(plaintext: str, mode: str = 'plain') -> str:
    """Inverse of decode_legacy: the pre-envelope representation of a value.

    Used only by migration reverses, so a rollback leaves each column in the
    form the previous release reads.
    """
    if plaintext in (None, ''):
        return plaintext
    if mode == 'plain':
        return plaintext
    if mode in ('auto', 'v1'):
        from .encryption import encrypt
        return encrypt(plaintext)
    if mode == 'v2api0':
        from .encryption_v2 import encrypt_api_credentials
        return encrypt_api_credentials(plaintext, org_id=0)
    if mode == 'v1_json':
        from .encryption import encrypt_dict
        return json.dumps(encrypt_dict(json.loads(plaintext)))
    if mode.startswith('v1_json_key:'):
        from .encryption import encrypt_dict
        return json.dumps(encrypt_dict({mode.split(':', 1)[1]: plaintext}))
    raise ValueError(f'Unknown legacy mode {mode!r}')


def unseal_existing_rows(apps, schema_editor, app_label, model_name, field_name,
                         aad=None, restore='plain'):
    """Reverse of seal_existing_rows: envelope -> legacy representation."""
    model = apps.get_model(app_label, model_name)
    field = model._meta.get_field(field_name)
    aad = aad or f'{app_label}.{model_name}.{field_name}'
    conn = schema_editor.connection
    qn = conn.ops.quote_name
    table, col, pk = qn(model._meta.db_table), qn(field.column), qn(model._meta.pk.column)
    with conn.cursor() as cur:
        cur.execute(f'SELECT {pk}, {col} FROM {table} WHERE {col} IS NOT NULL')
        rows = cur.fetchall()
    for row_pk, value in rows:
        if not is_sealed(value):
            continue
        new_value = encode_legacy(unseal(value, aad), restore)
        with conn.cursor() as cur:
            cur.execute(f'UPDATE {table} SET {col} = %s WHERE {pk} = %s', [new_value, row_pk])


def seal_column_operation(app_label, model_name, field_name, legacy='plain',
                          restore=None, aad=None):
    """A RunPython operation that seals one column, reversibly.

    `legacy` says how to read existing values; `restore` (defaults to
    `legacy`, with 'auto' restored as v1) says what the reverse writes.
    """
    from django.db import migrations

    restore = restore or ('v1' if legacy == 'auto' else legacy)

    def forward(apps, schema_editor):
        seal_existing_rows(apps, schema_editor, app_label, model_name, field_name,
                           aad=aad, legacy=legacy)

    def backward(apps, schema_editor):
        unseal_existing_rows(apps, schema_editor, app_label, model_name, field_name,
                             aad=aad, restore=restore)

    return migrations.RunPython(forward, backward, elidable=False)


def hash_token_column_operation(app_label, model_name, field_name, purpose,
                                prefix_field=None):
    """A RunPython operation that replaces raw issued tokens with their HMAC.

    Existing tokens keep working: the presented token hashes to the stored
    value. Idempotent (64-hex values are already hashes; a raw
    token_urlsafe(32) is 43 characters). Not reversible — the reverse is a
    no-op, so rolling back past it means re-issuing those tokens.
    """
    from django.db import migrations

    def forward(apps, schema_editor):
        model = apps.get_model(app_label, model_name)
        conn = schema_editor.connection
        qn = conn.ops.quote_name
        table = qn(model._meta.db_table)
        col = qn(model._meta.get_field(field_name).column)
        pk = qn(model._meta.pk.column)
        pcol = qn(model._meta.get_field(prefix_field).column) if prefix_field else None
        with conn.cursor() as cur:
            cur.execute(f'SELECT {pk}, {col} FROM {table}')
            rows = cur.fetchall()
        for row_pk, value in rows:
            if not value or looks_like_token_hash(value):
                continue
            with conn.cursor() as cur:
                if pcol:
                    cur.execute(f'UPDATE {table} SET {col} = %s, {pcol} = %s WHERE {pk} = %s',
                                [hash_token(value, purpose), value[:8], row_pk])
                else:
                    cur.execute(f'UPDATE {table} SET {col} = %s WHERE {pk} = %s',
                                [hash_token(value, purpose), row_pk])

    return migrations.RunPython(forward, migrations.RunPython.noop, elidable=False)


def hash_and_seal_token_operation(app_label, model_name, token_field, hash_field, purpose):
    """A RunPython operation for re-displayable link tokens.

    For each row whose `token_field` still holds a raw token: write its HMAC
    to `hash_field` (public lookups compare hashes) and replace the raw token
    with an enc2$ envelope (the owner's settings page can still show the
    link). Existing links keep working. The column must already be a
    TextField (an envelope is ~100 characters). Reverse decrypts the column
    back to the raw token, which the previous release reads.
    """
    from django.db import migrations

    def _cols(apps, schema_editor):
        model = apps.get_model(app_label, model_name)
        qn = schema_editor.connection.ops.quote_name
        return (qn(model._meta.db_table), qn(model._meta.pk.column),
                qn(model._meta.get_field(token_field).column),
                qn(model._meta.get_field(hash_field).column))

    aad = f'{app_label}.{model_name}.{token_field}'

    def forward(apps, schema_editor):
        table, pk, col, hcol = _cols(apps, schema_editor)
        conn = schema_editor.connection
        with conn.cursor() as cur:
            cur.execute(f'SELECT {pk}, {col}, {hcol} FROM {table}')
            rows = cur.fetchall()
        for row_pk, value, hashed in rows:
            if not value:
                continue
            raw = unseal(value, aad) if is_sealed(value) else value
            new_hash = hashed or hash_token(raw, purpose)
            new_value = value if is_sealed(value) else seal(raw, aad)
            with conn.cursor() as cur:
                cur.execute(f'UPDATE {table} SET {col} = %s, {hcol} = %s WHERE {pk} = %s',
                            [new_value, new_hash, row_pk])

    def backward(apps, schema_editor):
        table, pk, col, _h = _cols(apps, schema_editor)
        conn = schema_editor.connection
        with conn.cursor() as cur:
            cur.execute(f'SELECT {pk}, {col} FROM {table}')
            rows = cur.fetchall()
        for row_pk, value in rows:
            if is_sealed(value):
                with conn.cursor() as cur:
                    cur.execute(f'UPDATE {table} SET {col} = %s WHERE {pk} = %s',
                                [unseal(value, aad), row_pk])

    return migrations.RunPython(forward, backward, elidable=False)
