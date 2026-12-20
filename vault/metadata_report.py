"""Vault metadata exposure report — roadmap 151.17.

Counts, per field, how many vault entries keep a value in clear in the database,
how many the metadata policy stores encrypted (151.17, vault.metadata)
(and so in backups and in search), how many high-security entries moved that
field into their client-side ciphertext, and how many legacy TOTP seeds are
still stored unencrypted. Counts only: never a value, a length or a hash.
"""
from __future__ import annotations

from django.db.models import Count, Q

CLEAR_FIELDS = ('notes', 'username', 'url', 'database_host', 'database_name', 'ssh_host', 'email_server', 'domain')
PROTECTABLE = ('notes', 'username', 'url')


def _protected_meta_counts(secrets):
    """Per protectable field, how many active high-security entries keep it in ciphertext."""
    protected_meta = {f: 0 for f in PROTECTABLE}
    for meta in secrets.values_list('protected_metadata', flat=True):
        for f in meta or ():
            if f in protected_meta:
                protected_meta[f] += 1
    return protected_meta


def build_report(organization_id=None) -> dict:
    from .models import Password
    from .models_hostproof import ProtectedSecret
    qs = Password._base_manager.all()
    if organization_id is not None:
        qs = qs.filter(organization_id=organization_id)
    from .metadata import METADATA_FIELDS, SEALED_PREFIXES, encrypted_fields

    def sealed(f):
        q = Q()
        for prefix in SEALED_PREFIXES:
            q |= Q(**{f'{f}__startswith': prefix})
        return q
    # 151.17: a value the metadata policy stored encrypted is not "in clear".
    agg = {f'clear_{f}': Count('pk', filter=~Q(**{f: ''}) & ~sealed(f)) for f in CLEAR_FIELDS}
    agg.update({f'enc_{f}': Count('pk', filter=sealed(f)) for f in METADATA_FIELDS})
    agg.update(
        total=Count('pk'),
        host_proof=Count('pk', filter=Q(protection='host_proof')),
        plaintext_totp=Count('pk', filter=Q(otp_secret__startswith='otpauth://')),
        custom_fields=Count('pk', filter=~Q(custom_fields={})),
    )
    counts = qs.aggregate(**agg)
    secrets = ProtectedSecret.objects.filter(password__in=qs.filter(protection='host_proof'), status='active')
    protected_meta = _protected_meta_counts(secrets)
    return {
        'total': counts['total'],
        'host_proof': counts['host_proof'],
        'plaintext_totp': counts['plaintext_totp'],
        'entries_with_custom_fields': counts['custom_fields'],
        'clear': {f: counts[f'clear_{f}'] for f in CLEAR_FIELDS},
        'protected_in_ciphertext': protected_meta,
        # 151.17: encrypted by the metadata policy (server-side), and the policy now.
        'encrypted': {f: counts[f'enc_{f}'] for f in METADATA_FIELDS},
        'policy_encrypted_fields': sorted(encrypted_fields()),
    }
