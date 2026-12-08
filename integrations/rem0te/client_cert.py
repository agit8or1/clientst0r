"""Optional TLS client certificate for requests to Rem0te (SR-23, roadmap 63.17).

A Rem0te peer can pin a client certificate (its peers file `clientCertSha256`).
Clientst0r then presents one on every request to that peer, in addition to
the Ed25519 request signature (which still authenticates every request).

* The certificate and its private key are stored in the connection's
  encrypted credentials (never in field_mappings, never logged); the public
  facts (SHA-256 fingerprint of the DER certificate, expiry, when it was set,
  the previous fingerprint) are kept in field_mappings for display and for
  telling Rem0te which certificate to pin.
* Setting a new certificate replaces the old one (rotation); the previous
  fingerprint is kept so the operator can confirm the peer's pin moved.
* On each request the PEM pair is written to a private temporary directory
  (mode 0700, files 0600) for the TLS library and removed right after.
* Nothing here is required: without a certificate requests go out as before.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
from datetime import datetime, timezone as dt_tz

CRED_CERT = 'rem0te_client_cert_pem'
CRED_KEY = 'rem0te_client_key_pem'
META = 'rem0te_client_cert'
MAX_PEM = 64 * 1024


class ClientCertError(ValueError):
    """The certificate or key cannot be used; the message is safe to show."""


def _load(cert_pem: str, key_pem: str):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    if not cert_pem or not key_pem or len(cert_pem) > MAX_PEM or len(key_pem) > MAX_PEM:
        raise ClientCertError('Give a PEM certificate and a PEM private key.')
    try:
        cert = x509.load_pem_x509_certificate(cert_pem.encode('ascii'))
    except Exception:  # noqa: BLE001
        raise ClientCertError('The certificate is not a PEM X.509 certificate.')
    try:
        key = serialization.load_pem_private_key(key_pem.encode('ascii'), password=None)
    except TypeError:
        raise ClientCertError('The private key is encrypted; give it without a passphrase.')
    except Exception:  # noqa: BLE001
        raise ClientCertError('The private key is not a PEM private key.')
    spki = serialization.PublicFormat.SubjectPublicKeyInfo
    enc = serialization.Encoding.DER
    if key.public_key().public_bytes(enc, spki) != cert.public_key().public_bytes(enc, spki):
        raise ClientCertError('The private key does not belong to the certificate.')
    return cert


def describe(cert_pem: str) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(cert_pem.encode('ascii'))
    der = cert.public_bytes(serialization.Encoding.DER)
    not_after = getattr(cert, 'not_valid_after_utc', None) or cert.not_valid_after.replace(tzinfo=dt_tz.utc)
    return {'sha256': hashlib.sha256(der).hexdigest(), 'not_after': not_after.isoformat(),
            'subject': cert.subject.rfc4514_string()[:200]}


def status(connection) -> dict:
    """Public facts of the configured certificate ({} when none)."""
    meta = (connection.field_mappings or {}).get(META)
    return dict(meta) if isinstance(meta, dict) else {}


def set_certificate(connection, cert_pem: str, key_pem: str, user=None) -> dict:
    """Validate and store a client certificate (replacing any earlier one).
    Refuses an expired certificate. Audit-logged. Returns the public facts."""
    cert_pem, key_pem = (cert_pem or '').strip() + '\n', (key_pem or '').strip() + '\n'
    _load(cert_pem, key_pem)
    facts = describe(cert_pem)
    if datetime.fromisoformat(facts['not_after']) <= datetime.now(dt_tz.utc):
        raise ClientCertError('The certificate has expired.')
    creds = connection.get_credentials() or {}
    previous = status(connection).get('sha256', '')
    creds[CRED_CERT], creds[CRED_KEY] = cert_pem, key_pem
    connection.set_credentials(creds)
    m = dict(connection.field_mappings or {})
    m[META] = {**facts, 'set_at': datetime.now(dt_tz.utc).isoformat(), 'previous_sha256': previous}
    connection.field_mappings = m
    connection.save(update_fields=['encrypted_credentials', 'field_mappings'])
    _audit(connection, user, f'Rem0te client certificate {"rotated" if previous else "set"} '
                             f'(SHA-256 {facts["sha256"][:16]}…, expires {facts["not_after"][:10]})')
    return m[META]


def clear_certificate(connection, user=None) -> bool:
    creds = connection.get_credentials() or {}
    had = bool(creds.pop(CRED_CERT, None)) | bool(creds.pop(CRED_KEY, None))
    connection.set_credentials(creds)
    m = dict(connection.field_mappings or {})
    m.pop(META, None)
    connection.field_mappings = m
    connection.save(update_fields=['encrypted_credentials', 'field_mappings'])
    if had:
        _audit(connection, user, 'Rem0te client certificate removed')
    return had


def _audit(connection, user, description):
    try:
        from audit.models import AuditLog
        AuditLog.log(user=user, action='update', organization=getattr(connection, 'organization', None),
                     object_type='integrations.RMMConnection', object_id=connection.pk,
                     object_repr=str(connection)[:200], description=description)
    except Exception:  # noqa: BLE001 - the audit entry never blocks the change
        pass


@contextlib.contextmanager
def cert_files(connection):
    """(cert_path, key_path) for the duration of one request, or None."""
    getter = getattr(connection, 'get_credentials', None)
    creds = getter() if callable(getter) else {}
    creds = creds if isinstance(creds, dict) else {}
    cert_pem, key_pem = creds.get(CRED_CERT), creds.get(CRED_KEY)
    if not (isinstance(cert_pem, str) and isinstance(key_pem, str) and cert_pem and key_pem):
        yield None
        return
    d = tempfile.mkdtemp(prefix='r0cc-')
    try:
        os.chmod(d, 0o700)
        paths = []
        for name, pem in (('cert.pem', cert_pem), ('key.pem', key_pem)):
            p = os.path.join(d, name)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as fh:
                fh.write(pem)
            paths.append(p)
        yield tuple(paths)
    finally:
        shutil.rmtree(d, ignore_errors=True)
