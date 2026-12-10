"""Central redaction for audit entries (roadmap 117.11).

Every AuditLog row passes through `redact_entry` when it is first written
(AuditLog.save), so no caller can store a secret in the audit trail by
accident: not in `extra_data`, not in the description, the object name or
the path. Two rules:

* Field names. A value stored under a name that holds a secret (password,
  token, client_secret, private_key, ...) is replaced by REDACTED, at any
  depth of `extra_data`. Names that only describe a secret (`api_key_prefix`,
  `password_id`, `token_count`) are kept: the rule matches whole names and
  secret-bearing suffixes, not substrings.
* Secret-shaped text. Anything that looks like a Clientst0r API key, a
  bearer credential or a PEM private key is masked wherever it appears in a
  string; an API key keeps its first 12 characters (the prefix shown in the
  key list), so the entry still says which key it was.

Rows are redacted only when inserted: sealed rows are never rewritten (their
MAC covers the stored bytes), and display code applies
audit.middleware.redacted_extra again for rows written before this rule.
"""
from __future__ import annotations

import re

REDACTED = '***REDACTED***'

# Whole field names that hold a secret.
SECRET_NAMES = frozenset({
    'password', 'passwd', 'pass', 'pwd', 'secret', 'token', 'api_key', 'apikey', 'access_token',
    'refresh_token', 'id_token', 'auth_token', 'client_secret', 'private_key', 'passphrase', 'otp',
    'otp_code', 'otp_secret', 'totp_secret', 'license_key', 'authorization', 'cookie', 'session_key',
    'sessionid', 'csrfmiddlewaretoken', 'plaintext', 'plaintext_key', 'key_plaintext', 'bearer',
    'shared_secret', 'webhook_secret', 'signing_secret', 'encryption_key', 'master_key', 'secret_key',
    'new_password', 'old_password', 'password1', 'password2', 'pin', 'recovery_code', 'backup_code',
})

# Field-name endings that hold a secret (smtp_password, hmac_secret, ...).
SECRET_SUFFIXES = ('_password', '_passwd', '_secret', '_token', '_passphrase', '_private_key',
                   '_api_key', '_apikey', '_plaintext')

_API_KEY = re.compile(r'\b((?:cst_live_|itdocs_live_)[0-9a-fA-F]{3})[0-9a-fA-F]{8,}')
_BEARER = re.compile(r'\b(Bearer|bearer|BEARER|Token)\s+(?=[A-Za-z._~+/=-]*\d)([A-Za-z0-9._~+/=-]{20,})')
_PEM = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)', re.S)


def is_secret_name(name) -> bool:
    key = str(name or '').strip().lower().replace('-', '_')
    return key in SECRET_NAMES or key.endswith(SECRET_SUFFIXES)


def _holds_secret(name, value) -> bool:
    # A flag such as {'otp': True} says a code was used; it is not the code.
    if value is None or isinstance(value, bool) or value in ('', [], {}):
        return False
    return is_secret_name(name)


def redact_text(value):
    """Mask secret-shaped substrings in one string; other values unchanged."""
    if not isinstance(value, str) or not value:
        return value
    out = _API_KEY.sub(lambda m: m.group(1) + '…' + REDACTED, value)
    out = _BEARER.sub(lambda m: m.group(1) + ' ' + REDACTED, out)
    out = _PEM.sub(REDACTED, out)
    return out


def redact_data(value, _depth=0):
    """`value` (dict / list / scalar) with secret fields and secret-shaped text masked."""
    if _depth > 20:
        return REDACTED
    if isinstance(value, dict):
        return {k: (REDACTED if _holds_secret(k, v) else redact_data(v, _depth + 1))
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_data(v, _depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_entry(row):
    """Redact an AuditLog instance in place before it is first saved."""
    row.extra_data = redact_data(row.extra_data or {})
    for field in ('description', 'object_repr', 'path', 'user_agent'):
        setattr(row, field, redact_text(getattr(row, field, '') or ''))
    return row
