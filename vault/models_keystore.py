"""Root key references, recovery verifications and the crypto state switch
(roadmap 151.3, docs/vault_security/ARCHITECTURE.md §2.2). Fingerprints and
key ids only: no key material is ever stored in the database."""
from django.conf import settings
from django.db import models


class VaultRootKeyRef(models.Model):
    """One row per root key id the database knows about. Rows whose key the
    file lacks make vault_keys status and the system warnings fail closed."""
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('decrypt_only', 'Decrypt only'),
        ('retired', 'Retired'),
    ]
    kid = models.CharField(max_length=16, unique=True)
    fingerprint = models.CharField(max_length=32, help_text='HMAC-SHA256(key, "cs0r-root-fingerprint")[:16]; '
                                                            'identifies the key, cannot recover it.')
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.CharField(max_length=150, blank=True, help_text='OS user who ran vault_keys.')

    class Meta:
        db_table = 'vault_root_key_refs'
        ordering = ['created_at', 'kid']

    def __str__(self):
        return f'{self.kid} ({self.status}) {self.fingerprint}'


class VaultRecoveryVerification(models.Model):
    """A recovery check: a root recovery kit decrypted and matched the live
    keys (kind='root_kit'). Later packages add user and organisational kinds."""
    KIND_CHOICES = [
        ('root_kit', 'Root key recovery kit'),
    ]
    kind = models.CharField(max_length=32, choices=KIND_CHOICES)
    ok = models.BooleanField()
    at = models.DateTimeField(auto_now_add=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name='+')
    by_label = models.CharField(max_length=150, blank=True, help_text='OS user for console verifications.')
    kids = models.JSONField(default=list, blank=True)
    fingerprints = models.JSONField(default=dict, blank=True)
    detail = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = 'vault_recovery_verifications'
        ordering = ['-at']
        indexes = [models.Index(fields=['kind', 'ok', '-at'], name='vault_recver_kind_ok_at')]

    def __str__(self):
        return f'{self.kind} {"ok" if self.ok else "failed"} {self.at:%Y-%m-%d %H:%M}'


class VaultCryptoState(models.Model):
    """Single row. ``envelope_writes`` stays False until the migration tooling
    (WP-18) switches it on after preflight, a verified kit and a dry run;
    ``field_writes`` likewise for integration secrets (151.21)."""
    install_id = models.CharField(max_length=36, blank=True)
    envelope_writes = models.BooleanField(default=False)
    field_writes = models.BooleanField(default=False, help_text='Integration and service secrets are written '
                                                                'with the root-derived key (enc3$, 151.21).')
    legacy_reads_off = models.BooleanField(
        default=False, help_text='Finalized (151.18): legacy-format vault entries and enc2$ integration secrets '
                                 'are refused on read. Reversible from Vault Migration while the kept legacy '
                                 'copies exist.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'vault_crypto_state'

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f'crypto state (envelope writes {"on" if self.envelope_writes else "off"})'
