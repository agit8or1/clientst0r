"""The browser push key pair lives in the database only (59.26).

Until now WEBPUSH_VAPID_PUBLIC_KEY / WEBPUSH_VAPID_PRIVATE_KEY from the
environment (.env) were used when both were set, otherwise the stored
psa.WebPushVapidKey row. Every browser subscription is bound to the public key
it was made with, so the pair in use must not change: a valid environment pair
becomes the row, also over a different row (one generated before the pair was
set, not in use since). Half a pair was never used and is ignored. A pair that
is invalid or does not match could not send or subscribe anything; it is
skipped and the stored row, or a new one made on first use, takes over.

The private key column is encrypted already (EncryptedTextField since 0112),
so no stored value needs converting. Reversing keeps the row; the environment
and .env are never written, so the earlier version reads the same pair there.
"""
import base64
import logging
import os
import sys

from django.db import migrations

logger = logging.getLogger('psa.webpush')


# The key format of psa.webpush, copied: a migration never imports live code.

def _b64u_decode(text):
    text = (text or '').strip().replace('+', '-').replace('/', '_')
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def _b64u_encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _load_private(text):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    text = text.strip()
    if text.startswith('-----BEGIN'):
        key = serialization.load_pem_private_key(text.encode(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError('not a P-256 key')
        return key
    raw = _b64u_decode(text)
    if len(raw) != 32:
        raise ValueError('not a 32-byte scalar')
    return ec.derive_private_key(int.from_bytes(raw, 'big'), ec.SECP256R1())


def checked_pair(public, private):
    """(public key base64url, private key PEM) of a matching P-256 pair, else None."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    try:
        key = _load_private(private)
        derived = _b64u_encode(key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
        if derived != _b64u_encode(_b64u_decode(public)):
            return None
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return None
    return derived, pem


def carry_over_environment(apps, schema_editor, environ=None):
    environ = os.environ if environ is None else environ
    public = environ.get('WEBPUSH_VAPID_PUBLIC_KEY') or ''
    private = environ.get('WEBPUSH_VAPID_PRIVATE_KEY') or ''
    if not (public.strip() and private.strip()):
        return
    pair = checked_pair(public, private)
    if pair is None:
        logger.warning('The browser push key pair in the environment is not valid and was not carried over; '
                       'the stored pair, or a new one, is used.')
        return
    WebPushVapidKey = apps.get_model('psa', 'WebPushVapidKey')
    # The first row is the one psa.webpush.vapid_keys reads.
    pk = WebPushVapidKey.objects.order_by('pk').values_list('pk', flat=True).first()
    WebPushVapidKey.objects.update_or_create(pk=pk, defaults={'public_key': pair[0], 'private_key': pair[1]})


def carry_over_unless_testing(apps, schema_editor):
    # A test database starts without keys, whatever environment the
    # developer's shell has (tests call carry_over_environment directly).
    if len(sys.argv) > 1 and sys.argv[1] == 'test':
        return
    carry_over_environment(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ('psa', '0131_contract_billing_day'),
    ]

    operations = [
        migrations.RunPython(carry_over_unless_testing, migrations.RunPython.noop),
    ]
