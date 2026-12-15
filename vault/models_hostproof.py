"""High-security (client-side encrypted, "host-proof") vault entries — roadmap 151.16 / 151.17 / 151.19.

The browser encrypts; the server stores only what is below and cannot decrypt
any of it (ARCHITECTURE §3, as built: plain WebCrypto, see the dated note there):

* ``VaultUserKeypair``  — a user's ECDH P-256 public key, and the private key
  wrapped (AES-256-GCM) under a key derived in the browser from the user's vault
  passphrase (PBKDF2-SHA256, >= 600 000 iterations). Optionally a second wrap of
  the private key sealed to the install's recovery public key (opt-in per user).
* ``ProtectedSecret``   — one per protected ``Password``: the AES-256-GCM
  ciphertext of the secret payload (password, TOTP seed, secure notes, license
  key and, where the user chose, notes / username / URL) under a random item key.
* ``ProtectedSecretKey`` — the item key sealed (ECIES: ephemeral ECDH P-256 +
  HKDF-SHA256 + AES-256-GCM) to one recipient's public key. Revocation keeps the
  row (who, when, by whom) and clears the sealed key; the item key is then
  rotated by a remaining holder.
* ``VaultRecoveryKey``  — the install's optional recovery public key. Its private
  half is generated in an administrator's browser, downloaded once
  (passphrase-protected) and never sent to the server.

Nothing here is a secret the server can use: no passphrase, no private key in
clear, no item key in clear, no plaintext.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

PBKDF2_MIN_ITERATIONS = 600_000
PBKDF2_MAX_ITERATIONS = 10_000_000
FORMAT_ITEM = 'cs0r-hp-1'


class ClientSideProtectedError(Exception):
    """A server-side path tried to read the secret of a high-security entry."""

    def __init__(self, pk=None):
        super().__init__(f'Vault entry {pk} is client-side protected; the server cannot read it.')
        self.pk = pk


class VaultRecoveryKey(models.Model):
    """The install's recovery public key (151.19). Off until an administrator
    creates one; at most one is active. Retired keys stay for the record and for
    the user wraps made to them."""
    STATUS_CHOICES = [('active', 'Active'), ('retired', 'Retired')]
    version = models.PositiveIntegerField(unique=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='active', db_index=True)
    algorithm = models.CharField(max_length=20, default='ECDH-P256')
    public_key = models.TextField(help_text='SubjectPublicKeyInfo (DER), base64.')
    fingerprint = models.CharField(max_length=64, help_text='SHA-256 of the public key (hex).')
    label = models.CharField(max_length=120, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    retired_at = models.DateTimeField(null=True, blank=True)
    retired_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')

    class Meta:
        db_table = 'vault_hp_recovery_key'
        ordering = ['-version']

    def __str__(self):
        return f'Vault recovery key v{self.version} ({self.status})'


class VaultUserKeypair(models.Model):
    """A user's high-security vault key pair (151.16). One active per user
    (enforced in vault.hostproof inside a transaction); superseded pairs stay so
    item keys wrapped to them can still be recovered."""
    STATUS_CHOICES = [('active', 'Active'), ('superseded', 'Superseded')]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='vault_keypairs')
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='active', db_index=True)
    algorithm = models.CharField(max_length=20, default='ECDH-P256')
    public_key = models.TextField(help_text='SubjectPublicKeyInfo (DER), base64.')
    fingerprint = models.CharField(max_length=64, db_index=True, help_text='SHA-256 of the public key (hex).')
    kdf = models.CharField(max_length=20, default='PBKDF2-SHA256')
    kdf_iterations = models.PositiveIntegerField()
    kdf_salt = models.CharField(max_length=64, help_text='Base64 salt (16-32 bytes).')
    wrapped_private_key = models.TextField(help_text='AES-256-GCM(PKCS#8 private key) under the passphrase key.')
    wrap_iv = models.CharField(max_length=32)
    recovery_key = models.ForeignKey(VaultRecoveryKey, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='user_wraps')
    recovery_wrapped_private_key = models.TextField(
        blank=True, help_text='The private key sealed to the recovery public key (opt-in), or empty.')
    must_change_passphrase = models.BooleanField(
        default=False, help_text='Set by a recovery reset: the next unlock must choose a new passphrase.')
    recovered_at = models.DateTimeField(null=True, blank=True)
    recovered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    superseded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'vault_hp_user_keypair'
        ordering = ['user_id', '-version']
        constraints = [
            models.UniqueConstraint(fields=['user', 'version'], name='vault_hp_keypair_user_version'),
        ]

    def __str__(self):
        return f'Vault key pair v{self.version} of user {self.user_id} ({self.status})'


class ProtectedSecret(models.Model):
    """The client-side ciphertext of one high-security entry (151.16).

    ``pending`` while the browser verifies that it can decrypt what it stored;
    the server-readable fields of the entry are cleared only when the browser
    confirms (vault.hostproof.confirm_protection)."""
    STATUS_CHOICES = [('pending', 'Pending verification'), ('active', 'Active')]
    password = models.OneToOneField('vault.Password', on_delete=models.CASCADE, related_name='protected_secret')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    format = models.CharField(max_length=20, default=FORMAT_ITEM)
    item_key_version = models.PositiveIntegerField(default=1)
    ciphertext = models.TextField(help_text='AES-256-GCM ciphertext of the secret payload, base64.')
    iv = models.CharField(max_length=32)
    protected_metadata = models.JSONField(
        default=list, blank=True,
        help_text='Metadata fields moved into the ciphertext (notes, username, url); stored blank in clear.')
    rekey_required = models.BooleanField(
        default=False, help_text='A recipient was removed: a remaining holder must rotate the item key.')
    rotate_at_source = models.BooleanField(
        default=False, help_text='Someone who lost access may have seen the secret: change it at the source.')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    protected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'vault_hp_protected_secret'

    def __str__(self):
        return f'Protected secret of entry {self.password_id} (v{self.item_key_version}, {self.status})'


class ProtectedSecretKey(models.Model):
    """The item key of a ProtectedSecret sealed to one recipient (151.16 / 151.19).

    Revocation keeps the row as the record (``revoked_at`` / ``revoked_by``) and
    clears ``wrapped_key``; the server stops delivering it at once."""
    secret = models.ForeignKey(ProtectedSecret, on_delete=models.CASCADE, related_name='keys')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                  related_name='vault_protected_keys')
    keypair = models.ForeignKey(VaultUserKeypair, on_delete=models.CASCADE, related_name='wrapped_items')
    item_key_version = models.PositiveIntegerField()
    wrapped_key = models.TextField(blank=True, help_text='ECIES envelope (JSON) of the item key; blank once revoked.')
    wrapped_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')

    class Meta:
        db_table = 'vault_hp_protected_key'
        ordering = ['secret_id', 'recipient_id']
        indexes = [models.Index(fields=['secret', 'item_key_version'])]

    def __str__(self):
        return f'Item key v{self.item_key_version} of entry secret {self.secret_id} for user {self.recipient_id}'
