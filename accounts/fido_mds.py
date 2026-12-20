"""
FIDO Metadata Service (MDS3) BLOB import from a file (151.11).

An administrator downloads the BLOB (a JWS, https://mds3.fidoalliance.org/)
on any machine and uploads it on Administration -> Security -> Security keys,
together with the MDS root certificate (PEM; the one the FIDO Alliance
publishes for MDS). This server makes no network call.

Verification (FIDO Metadata Service v3.0, section 3.2), with `cryptography`:
  * the BLOB is a compact JWS: header.payload.signature, base64url;
  * the header's alg is RS256 or ES256 and its x5c chain (leaf first, at most
    five certificates) is unbroken, inside its validity periods and leads to
    the given root (accounts.webauthn_attestation.verify_chain);
  * the signature over header.payload verifies with the leaf's key;
  * the payload's serial number ``no`` is greater than the last imported one
    (an older or replayed BLOB is refused; the same BLOB again is a no-op).
Not done offline: the certificate revocation lists named in the chain are not
fetched (stated on the page). A ``nextUpdate`` in the past is imported with a
warning.

What the import changes:
  * the entries (AAGUID, description, attestation root certificates, latest
    status report) replace the previous BLOB's entries (FidoMetadataEntry);
  * an approved authenticator (ApprovedAuthenticator) whose AAGUID's latest
    status is a compromise or revocation is disabled at once (audited): every
    key of that model stops qualifying on its next use. Nothing is ever
    enabled or approved by an import.
An administrator may then create or refresh an approved authenticator from an
entry (``use_entry``): the entry's roots become its trust roots, through
hardware_keys.save_authenticator (identity confirmation, audit), as if pasted.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, utils as asym_utils
from django.db import transaction

from .hardware_keys import HardwareKeyError

MAX_BLOB_BYTES = 30 * 1024 * 1024
COMPROMISED_STATUSES = frozenset({
    'REVOKED', 'USER_VERIFICATION_BYPASS', 'ATTESTATION_KEY_COMPROMISE', 'USER_KEY_REMOTE_COMPROMISE',
    'USER_KEY_PHYSICAL_COMPROMISE',
})


class MetadataError(HardwareKeyError):
    """A BLOB that is refused (the message is shown; never contains key material)."""


def _b64url(part: str) -> bytes:
    part = part.strip()
    try:
        return base64.urlsafe_b64decode(part + '=' * (-len(part) % 4))
    except (ValueError, TypeError):
        raise MetadataError('The file is not a FIDO metadata BLOB (bad base64url).')


def _split(raw) -> tuple:
    if isinstance(raw, (bytes, bytearray)):
        if len(raw) > MAX_BLOB_BYTES:
            raise MetadataError('The file is too large for a FIDO metadata BLOB.')
        try:
            raw = bytes(raw).decode('ascii')
        except UnicodeDecodeError:
            raise MetadataError('The file is not a FIDO metadata BLOB (not ASCII).')
    text = (raw or '').strip()
    parts = text.split('.')
    if len(parts) != 3 or not all(parts):
        raise MetadataError('The file is not a FIDO metadata BLOB (a JWS has three parts).')
    return parts


def _verify_jws_signature(alg, key, signature: bytes, data: bytes):
    try:
        if alg == 'ES256':
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1) \
                    or len(signature) != 64:
                raise MetadataError('The BLOB signature does not match its key type.')
            der = asym_utils.encode_dss_signature(int.from_bytes(signature[:32], 'big'),
                                                  int.from_bytes(signature[32:], 'big'))
            key.verify(der, data, ec.ECDSA(hashes.SHA256()))
        elif alg == 'RS256':
            if not isinstance(key, rsa.RSAPublicKey):
                raise MetadataError('The BLOB signature does not match its key type.')
            key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        else:
            raise MetadataError(f'The BLOB signature algorithm {alg!r} is not supported.')
    except (InvalidSignature, ValueError, UnsupportedAlgorithm):
        raise MetadataError('The BLOB signature is not valid.')


def _json_part(part, what):
    try:
        return json.loads(_b64url(part))
    except ValueError:
        raise MetadataError(f'The BLOB {what} is not JSON.')


def _header_chain(h64) -> tuple:
    """(alg, certificate chain) from the BLOB header, or MetadataError."""
    from .webauthn_attestation import MAX_CHAIN
    header = _json_part(h64, 'header')
    if not isinstance(header, dict):
        raise MetadataError('The BLOB header is not a JSON object.')
    alg = header.get('alg')
    x5c = header.get('x5c')
    if not isinstance(x5c, list) or not x5c or len(x5c) > MAX_CHAIN or not all(isinstance(c, str) for c in x5c):
        raise MetadataError('The BLOB header has no usable certificate chain (x5c).')
    try:
        chain = [x509.load_der_x509_certificate(base64.b64decode(c, validate=True)) for c in x5c]
    except (ValueError, TypeError):
        raise MetadataError('A certificate in the BLOB header cannot be read.')
    return alg, chain


def verify_blob(raw, roots, *, at=None) -> tuple:
    """(payload dict, root fingerprint) or MetadataError."""
    from .webauthn import WebAuthnError
    from .webauthn_attestation import verify_chain
    h64, p64, s64 = _split(raw)
    alg, chain = _header_chain(h64)
    if not roots:
        raise MetadataError('Give the FIDO metadata root certificate (PEM).')
    try:
        fp = verify_chain(chain, roots, at=at)
    except WebAuthnError as exc:
        raise MetadataError(f'The BLOB certificate chain does not lead to the given root ({exc.detail}).')
    _verify_jws_signature(alg, chain[0].public_key(), _b64url(s64), f'{h64}.{p64}'.encode('ascii'))
    payload = _json_part(p64, 'payload')
    if not isinstance(payload, dict) or not isinstance(payload.get('no'), int) \
            or not isinstance(payload.get('entries'), list):
        raise MetadataError('The BLOB payload has no serial number or entries.')
    return payload, fp


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _der_to_pem(b64) -> str:
    try:
        cert = x509.load_der_x509_certificate(base64.b64decode(b64, validate=True))
    except (ValueError, TypeError):
        return ''
    return cert.public_bytes(serialization.Encoding.PEM).decode('ascii')


def _latest_report(e) -> dict:
    reports = [r for r in (e.get('statusReports') or []) if isinstance(r, dict) and r.get('status')]
    reports.sort(key=lambda r: str(r.get('effectiveDate') or ''))
    return reports[-1] if reports else {}


def _root_pems(ms) -> list:
    return [p for p in (_der_to_pem(c) for c in (ms.get('attestationRootCertificates') or [])
                        if isinstance(c, str)) if p]


def _entry_row(e, normalise_aaguid):
    """The FidoMetadataEntry fields of one BLOB entry, or None when it is skipped."""
    if not isinstance(e, dict):
        return None
    aaguid = normalise_aaguid(e.get('aaguid'))
    if not aaguid:
        return None  # U2F (attestationCertificateKeyIdentifiers) and UAF entries have no AAGUID
    ms = e.get('metadataStatement') if isinstance(e.get('metadataStatement'), dict) else {}
    latest = _latest_report(e)
    roots = _root_pems(ms)
    status = str(latest.get('status') or '')[:40]
    return {'aaguid': aaguid, 'description': str(ms.get('description') or '')[:200],
            'roots_pem': ''.join(roots), 'status': status,
            'status_date': _date(latest.get('effectiveDate')),
            'compromised': status in COMPROMISED_STATUSES}


def _entry_rows(payload):
    from .webauthn_attestation import normalise_aaguid
    rows, skipped = [], 0
    for e in payload['entries']:
        row = _entry_row(e, normalise_aaguid)
        if row is None:
            skipped += 1
            continue
        rows.append(row)
    return rows, skipped


def _check_newer(last, sha, payload):
    """MetadataError when the BLOB is already imported or not newer than the last import."""
    if last is not None and last.sha256 == sha:
        raise MetadataError(f'This BLOB (no. {last.no}) is already imported.')
    if last is not None and payload['no'] <= last.no:
        raise MetadataError(f'This BLOB (no. {payload["no"]}) is not newer than the imported one (no. {last.no}); '
                            'an older BLOB could hide a revocation.')


def _next_update_warnings(payload, at) -> tuple:
    """(next update date, warnings list) of the BLOB."""
    warnings = []
    next_update = _date(payload.get('nextUpdate'))
    today = (at or datetime.datetime.now(datetime.timezone.utc)).date()
    if next_update is None:
        warnings.append('The BLOB names no next update date.')
    elif next_update < today:
        warnings.append(f'The BLOB was due to be replaced on {next_update}: download a current one.')
    return next_update, warnings


def _store_entries(blob, rows) -> list:
    from .models import FidoMetadataEntry
    FidoMetadataEntry.objects.exclude(blob=blob).delete()
    seen = set()
    objs = []
    for r in rows:
        if r['aaguid'] in seen:
            continue
        seen.add(r['aaguid'])
        objs.append(FidoMetadataEntry(blob=blob, **r))
    FidoMetadataEntry.objects.bulk_create(objs, batch_size=500)
    return objs


def _disable_compromised(blob, rows) -> list:
    """Disable approved authenticators whose model the BLOB reports compromised; (name, aaguid, status) list."""
    from .models import ApprovedAuthenticator
    disabled = []
    compromised = {r['aaguid']: r['status'] for r in rows if r['compromised']}
    for entry in ApprovedAuthenticator.objects.filter(aaguid__in=list(compromised), enabled=True):
        entry.enabled = False
        entry.notes = (entry.notes + f'\nDisabled by the FIDO metadata import of BLOB no. {blob.no}: '
                                     f'status {compromised[entry.aaguid]}.').strip()[:2000]
        entry.save(update_fields=['enabled', 'notes', 'updated_at'])
        disabled.append((entry.name, entry.aaguid, compromised[entry.aaguid]))
    return disabled


def import_blob(raw, root_pem, *, by, request=None, at=None):
    """Verify and import a BLOB. Returns (blob, report dict). Raises
    MetadataError (nothing changed). The caller checked install-wide
    vault_security_admin and a confirmed identity."""
    from . import hardware_keys
    from .models import FidoMetadataBlob
    from .webauthn_attestation import TrustRootError, parse_trust_roots
    try:
        roots = parse_trust_roots(root_pem)
    except TrustRootError as exc:
        raise MetadataError(f'Root certificate: {exc}')
    data = raw if isinstance(raw, (bytes, bytearray)) else str(raw or '').encode('ascii', 'replace')
    sha = hashlib.sha256(bytes(data).strip()).hexdigest()
    payload, fp = verify_blob(raw, roots, at=at)
    last = FidoMetadataBlob.objects.order_by('-no', '-id').first()
    _check_newer(last, sha, payload)
    next_update, warnings = _next_update_warnings(payload, at)
    rows, skipped = _entry_rows(payload)
    with transaction.atomic():
        blob = FidoMetadataBlob.objects.create(
            no=payload['no'], next_update=next_update, legal_header=str(payload.get('legalHeader') or '')[:300],
            sha256=sha, root_fingerprint=fp, root_pem=(root_pem or '').strip(), entry_count=len(rows),
            warnings=warnings, imported_by=by if getattr(by, 'pk', None) else None)
        objs = _store_entries(blob, rows)
        disabled = _disable_compromised(blob, rows)
        report = {'no': blob.no, 'entries': len(objs), 'skipped_without_aaguid': skipped,
                  'warnings': warnings, 'disabled': [list(d) for d in disabled], 'root_fingerprint': fp}
        hardware_keys._audit(request, by, 'update', f'FIDO metadata BLOB no. {blob.no} imported '
                                                    f'({len(objs)} authenticator models, {len(disabled)} disabled)',
                             obj=blob, object_type='fido_metadata_blob', extra=report)
        if disabled:
            hardware_keys._bump_policy_generation()
    return blob, report


def latest_blob():
    from .models import FidoMetadataBlob
    return FidoMetadataBlob.objects.order_by('-no', '-id').first()


def entry_for(aaguid):
    from .models import FidoMetadataEntry
    from .webauthn_attestation import normalise_aaguid
    aaguid = normalise_aaguid(aaguid)
    return FidoMetadataEntry.objects.filter(aaguid=aaguid).order_by('-blob__no').first() if aaguid else None


def use_entry(aaguid, *, by, request=None):
    """Create or refresh the approved authenticator for `aaguid` from the
    imported metadata (its roots replace the trust roots). Refused for a
    compromised model or one without root certificates."""
    from . import hardware_keys
    from .models import ApprovedAuthenticator
    entry = entry_for(aaguid)
    if entry is None:
        raise MetadataError('No imported metadata names that AAGUID.')
    if entry.compromised:
        raise MetadataError(f'The metadata reports this model as {entry.status}: it cannot be approved.')
    if not entry.roots_pem:
        raise MetadataError('The metadata lists no attestation root certificate for this model.')
    instance = ApprovedAuthenticator.objects.filter(aaguid=entry.aaguid).first()
    return hardware_keys.save_authenticator(
        by=by, request=request, instance=instance, aaguid=entry.aaguid,
        name=(instance.name if instance else entry.description) or entry.aaguid,
        trust_roots_pem=entry.roots_pem, attestation_required=True,
        notes=((instance.notes + '\n') if instance and instance.notes else '')
        + f'Roots from FIDO metadata BLOB no. {entry.blob.no} (status {entry.status or "none"}).',
        enabled=instance.enabled if instance else True)
