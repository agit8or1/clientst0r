"""What a certificate says about its own cryptography."""
from __future__ import annotations


def _key(public_key):
    """'RSA-2048', 'P-256', 'Ed25519', or '' for a kind this library doesn't know."""
    from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa
    if isinstance(public_key, rsa.RSAPublicKey):
        return f'RSA-{public_key.key_size}'
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        name = public_key.curve.name
        return {'secp256r1': 'P-256', 'secp384r1': 'P-384', 'secp521r1': 'P-521'}.get(name, name)
    if isinstance(public_key, ed25519.Ed25519PublicKey):
        return 'Ed25519'
    return 'Ed448' if isinstance(public_key, ed448.Ed448PublicKey) else ''


def algorithms(der):
    """(key, signature) of a certificate; ('', '') when it can't be read. Never stops a check."""
    from cryptography import x509
    try:
        certificate = x509.load_der_x509_certificate(der)
        signature = certificate.signature_algorithm_oid
        name = getattr(signature, '_name', '') or signature.dotted_string
        try:
            key = _key(certificate.public_key())
        except Exception:  # noqa: BLE001 - a kind of key this library doesn't know
            key = certificate.public_key_algorithm_oid.dotted_string
        return key[:60], ('' if name == 'Unknown OID' else name)[:60] or signature.dotted_string
    except Exception:  # noqa: BLE001 - unreadable certificate
        return '', ''
