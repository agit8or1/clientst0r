"""
Vault models - Password storage with encryption
"""
import uuid

from django.conf import settings as django_settings
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from core.models import Organization, Tag, BaseModel
from core.utils import OrganizationManager
from .secret_fields import EncryptedTextField, hash_token
from .models_metadata import MetadataTextField, VaultMetadataPolicy  # noqa: F401
from .encryption_v2 import (
    encrypt_password, decrypt_password,
    encrypt_totp_secret, decrypt_totp_secret,
    encrypt_v2, decrypt_v2,
    KEY_CONTEXT_GENERIC, KEY_CONTEXT_PASSWORD
)
from .models_envelope import EnvelopeRecordMixin


class PasswordFolder(BaseModel):
    """
    Folder for organizing passwords within an organization.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='password_folders')
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='subfolders')
    color = models.CharField(max_length=7, default='#6c757d', help_text='Hex color for folder icon')
    icon = models.CharField(max_length=50, default='fa-folder', help_text='FontAwesome icon class')

    objects = OrganizationManager()

    class Meta:
        db_table = 'password_folders'
        ordering = ['name']
        unique_together = [['organization', 'name', 'parent']]
        indexes = [
            models.Index(fields=['organization', 'parent']),
        ]

    def __str__(self):
        if self.parent:
            return f"{self.parent.name} / {self.name}"
        return self.name

    @property
    def full_path(self):
        """Get full folder path."""
        if self.parent:
            return f"{self.parent.full_path} / {self.name}"
        return self.name

    @property
    def password_count(self):
        """Count passwords in this folder (including subfolders)."""
        count = self.passwords.count()
        for subfolder in self.subfolders.all():
            count += subfolder.password_count
        return count


class Password(EnvelopeRecordMixin, BaseModel):
    """
    Password vault entry with encrypted secret.
    Never stores plaintext passwords.
    """
    PASSWORD_TYPES = [
        ('api_key', 'API Key'),
        ('credit_card', 'Credit Card'),
        ('database', 'Database'),
        ('email', 'Email Account'),
        ('ftp', 'FTP/SFTP'),
        ('network_device', 'Network Device'),
        ('otp', 'OTP/TOTP (2FA)'),
        ('other', 'Other'),
        ('server', 'Server/VPS'),
        ('software_license', 'Software License'),
        ('ssh_key', 'SSH Key'),
        ('vpn', 'VPN'),
        ('website', 'Website Login'),
        ('wifi', 'WiFi Network'),
        ('windows_ad', 'Windows/Active Directory'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='passwords')
    folder = models.ForeignKey(PasswordFolder, on_delete=models.SET_NULL, null=True, blank=True, related_name='passwords', help_text='Password folder for organization')
    title = models.CharField(max_length=255)
    # 151.17: username, notes and the connection details below may be stored
    # encrypted by the install's metadata policy (vault.metadata); the
    # attribute is always the clear value.
    username = MetadataTextField(blank=True, form_max_length=255)
    url = models.URLField(max_length=2000, blank=True)
    notes = MetadataTextField(blank=True)
    # v3.17.659: secure notes, sealed like the password (v2, password key,
    # bound to the organization) and only ever shown through the reveal flow.
    encrypted_notes = models.TextField(
        blank=True,
        help_text='Encrypted secure notes (shown only on reveal, like the password)')

    # Type of password entry
    password_type = models.CharField(max_length=20, choices=PASSWORD_TYPES, default='website')

    # Encrypted fields (stored as base64 nonce||ciphertext)
    encrypted_password = models.TextField()

    # Type-specific fields
    email_server = MetadataTextField(blank=True, form_max_length=255, help_text='Email server (IMAP/SMTP)')
    email_port = models.CharField(max_length=10, blank=True, help_text='Email port')

    domain = MetadataTextField(blank=True, form_max_length=255, help_text='Domain name for Windows/AD')

    database_type = models.CharField(max_length=50, blank=True, help_text='Database type (MySQL, PostgreSQL, etc.)')
    database_host = MetadataTextField(blank=True, form_max_length=255, help_text='Database hostname')
    database_port = models.CharField(max_length=10, blank=True, help_text='Database port')
    database_name = MetadataTextField(blank=True, form_max_length=255, help_text='Database name')

    ssh_host = MetadataTextField(blank=True, form_max_length=255, help_text='SSH hostname/IP')
    ssh_port = models.CharField(max_length=10, blank=True, default='22', help_text='SSH port')

    license_key = EncryptedTextField(blank=True, help_text='Software license key (encrypted at rest)')

    # OTP/TOTP fields
    otp_secret = models.TextField(blank=True, help_text='Encrypted TOTP secret')
    otp_issuer = models.CharField(max_length=255, blank=True)

    # Expiration tracking
    expires_at = models.DateTimeField(null=True, blank=True, help_text='Password expiration date')
    expiry_notification_sent = models.BooleanField(default=False)

    # Password strength (0-100, calculated on save)
    strength_score = models.IntegerField(default=0, help_text='Password strength score (0=weak, 100=strong)')

    # My Vault (personal passwords)
    is_personal = models.BooleanField(default=False, help_text='Personal password (My Vault)')

    # Phase 37 (v3.17.241): per-credential approval gate. When True, the
    # `password_reveal` endpoint requires an approved VaultRevealRequest
    # (or a break-glass override) before it returns the plaintext.
    requires_reveal_approval = models.BooleanField(
        default=False,
        help_text='When set, revealing this password requires an approved '
                  'VaultRevealRequest (or an explicit break-glass override) '
                  'rather than just the requester\'s permissions.',
    )
    personal_owner = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='personal_passwords')

    # Security classification (roadmap 151.7, ARCHITECTURE §4). Existing rows
    # stay `standard`, which enables no new check (vault.classification). The
    # legacy `requires_reveal_approval` flag above maps to an approval_required
    # credential override. `policy_overrides` is stricter-only: it can add a
    # requirement or remove an allowance, never relax the classification.
    CLASSIFICATION_CHOICES = [
        ('standard', 'Standard'),
        ('sensitive', 'Sensitive'),
        ('privileged', 'Privileged'),
        ('critical', 'Critical'),
    ]
    USAGE_CHOICES = [('human', 'Human use'), ('service', 'Service / integration')]
    PROTECTION_CHOICES = [('server', 'Server-side encryption'), ('host_proof', 'Host-proof')]
    classification = models.CharField(max_length=16, choices=CLASSIFICATION_CHOICES, default='standard',
                                      db_index=True)
    usage = models.CharField(max_length=10, choices=USAGE_CHOICES, default='human',
                             help_text='Service credentials are read by the server for an integration.')
    protection = models.CharField(max_length=12, choices=PROTECTION_CHOICES, default='server')
    policy_overrides = models.JSONField(default=dict, blank=True,
                                        help_text='Stricter-only policy settings for this credential.')

    # Metadata
    tags = models.ManyToManyField(Tag, blank=True, related_name='passwords')
    custom_fields = models.JSONField(default=dict, blank=True, help_text='Additional custom data (e.g., breach scan frequency)')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='passwords_created')
    last_modified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='passwords_modified')

    # Organization-scoped manager
    # Envelope encryption (roadmap 151.6): immutable record identity, assigned
    # before any field is encrypted, and the format the record's secrets use
    # (2 = legacy APP_MASTER_KEY formats, 3 = envelope v3 only).
    record_uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    crypto_version = models.PositiveSmallIntegerField(default=2, editable=False)

    # 151.17: exact-match blind indexes of the encrypted metadata (vault.metadata);
    # empty while the column is stored in clear.
    username_bidx = models.CharField(max_length=32, blank=True, db_index=True, editable=False)
    database_host_bidx = models.CharField(max_length=32, blank=True, db_index=True, editable=False)
    database_name_bidx = models.CharField(max_length=32, blank=True, db_index=True, editable=False)
    ssh_host_bidx = models.CharField(max_length=32, blank=True, db_index=True, editable=False)
    email_server_bidx = models.CharField(max_length=32, blank=True, db_index=True, editable=False)
    domain_bidx = models.CharField(max_length=32, blank=True, db_index=True, editable=False)

    ENVELOPE_COLUMNS = {'encrypted_password': 'password', 'encrypted_notes': 'secure_notes',
                        'otp_secret': 'totp_seed'}
    ENVELOPE_SCOPE = ('org', 'organization_id')

    objects = OrganizationManager()

    class Meta:
        db_table = 'passwords'
        ordering = ['title']
        indexes = [
            models.Index(fields=['organization', 'title']),
        ]

    def __str__(self):
        return f"{self.title} ({self.organization.slug})"

    def _refuse_if_client_side(self):
        """151.16: a high-security entry has no server-readable secret. Every
        server-side reader refuses it (defence in depth behind decide())."""
        if self.protection == 'host_proof':
            from .models_hostproof import ClientSideProtectedError
            raise ClientSideProtectedError(self.pk)

    def set_password(self, plaintext_password):
        """
        Encrypt and store password using v2 encryption with AAD context.
        Includes organization ID but NOT password ID (since it may not exist yet).
        This ensures AAD remains consistent between encryption and decryption.
        Also calculates and stores password strength score.
        """
        from .utils import calculate_password_strength
        from .crypto.envelope import seal_field

        # Envelope v3 records seal under their own DEK (151.6); legacy records
        # keep the v2 format below.
        self.encrypted_password = seal_field(
            self, 'password', plaintext_password,
            legacy=lambda p: encrypt_password(
                p,
                org_id=self.organization_id,
                password_id=None  # Don't use ID in AAD to avoid mismatch on create
            ))

        # Calculate and store password strength
        strength_result = calculate_password_strength(plaintext_password)
        self.strength_score = strength_result['score']

    def get_password(self):
        """
        Decrypt and return password using v2 encryption with AAD verification.
        Falls back to v1 decryption for legacy passwords.
        """
        self._refuse_if_client_side()
        from .crypto.envelope import open_field
        return open_field(
            self, 'password', self.encrypted_password,
            legacy=lambda v: decrypt_password(
                v,
                org_id=self.organization_id,
                password_id=None  # Match encryption: don't use ID in AAD
            ))

    SECURE_NOTES_RECORD_TYPE = 'password_notes'

    def set_secure_notes(self, plaintext):
        """Seal secure notes with the password key and this organization as
        AAD. Empty text clears them."""
        from .crypto.envelope import seal_field
        if not plaintext:
            self.encrypted_notes = ''
            return
        self.encrypted_notes = seal_field(
            self, 'secure_notes', plaintext,
            legacy=lambda p: encrypt_v2(
                p, context=KEY_CONTEXT_PASSWORD, org_id=self.organization_id,
                record_type=self.SECURE_NOTES_RECORD_TYPE, record_id=None))

    def get_secure_notes(self):
        self._refuse_if_client_side()
        from .crypto.envelope import open_field
        if not self.encrypted_notes:
            return ''
        return open_field(
            self, 'secure_notes', self.encrypted_notes,
            legacy=lambda v: decrypt_v2(
                v, context=KEY_CONTEXT_PASSWORD, org_id=self.organization_id,
                record_type=self.SECURE_NOTES_RECORD_TYPE, record_id=None))

    def set_license_key(self, plaintext):
        """Store a license key. Legacy records keep the transparent ``enc2$``
        field encryption. On a v3 record the value is sealed with v3 (purpose
        ``license_key``, bound to customer, record and field) and the column's
        own ``enc2$`` layer wraps that v3 value."""
        from .crypto.envelope import seal_field
        self.license_key = seal_field(self, 'license_key', plaintext or '', legacy=lambda p: p)

    def get_license_key(self):
        """The license key in clear, for any record format. Prefer this to the
        ``license_key`` attribute, which on a v3 record holds the v3 value."""
        self._refuse_if_client_side()
        from .crypto.envelope import open_field
        value = self.license_key
        if not value:
            return value or ''
        return open_field(self, 'license_key', value, legacy=lambda v: v)

    @property
    def has_secure_notes(self):
        return bool(self.encrypted_notes)

    def set_otp_secret(self, plaintext_secret):
        """
        Encrypt and store OTP secret using TOTP-specific encryption context.
        """
        from .crypto.envelope import seal_field
        self.otp_secret = seal_field(
            self, 'totp_seed', plaintext_secret,
            legacy=lambda p: encrypt_totp_secret(p, org_id=self.organization_id))

    def get_otp_secret(self):
        """
        Decrypt and return OTP secret using TOTP-specific decryption context.
        Falls back to v1 decryption for legacy secrets, or returns plaintext if stored unencrypted.
        """
        self._refuse_if_client_side()
        import logging
        logger = logging.getLogger('vault')

        if not self.otp_secret:
            return None

        # Envelope v3 (151.6): v3 values open by prefix; a v3 record accepts
        # nothing else (no lazy re-encryption of plaintext otpauth:// on read).
        from .crypto import is_v3
        from .crypto.envelope import open_field, record_is_v3
        if is_v3(self.otp_secret) or record_is_v3(self):
            return open_field(self, 'totp_seed', self.otp_secret, legacy=None)

        # Check if it's stored as plaintext (migration case - old imports stored otpauth:// URIs unencrypted)
        if self.otp_secret.startswith('otpauth://'):
            logger.warning(f"Password {self.id}: TOTP secret is stored as plaintext otpauth:// URI, re-encrypting...")
            plaintext_secret = self.otp_secret
            # Re-encrypt it properly for future use
            try:
                self.set_otp_secret(plaintext_secret)
                self.save(update_fields=['otp_secret'])
                logger.info(f"Password {self.id}: TOTP secret re-encrypted successfully")
            except Exception as e:
                logger.error("Password %s: failed to re-encrypt TOTP secret (%s)", self.id, type(e).__name__)
            return plaintext_secret  # Return the plaintext URI for parsing

        # Check for corrupted encrypted data (less than minimum viable length)
        try:
            import base64
            encrypted_bytes = base64.b64decode(self.otp_secret)
            if len(encrypted_bytes) < 28:  # Minimum: 12 (nonce) + 16 (tag for empty plaintext)
                logger.error("Password %s: TOTP secret is corrupted (too short to be an encrypted value)", self.id)
                logger.error(f"Password {self.id}: This appears to be incomplete encrypted data from a failed import")
                # Mark the field as corrupted so it can be identified
                return None
        except Exception as e:
            logger.warning("Password %s: could not check encrypted TOTP value (%s)", self.id, type(e).__name__)

        try:
            return decrypt_totp_secret(
                self.otp_secret,
                org_id=self.organization_id
            )
        except Exception as e:
            logger.error("Password %s: TOTP decryption failed (%s)", self.id, type(e).__name__)
            raise

    def generate_otp(self):
        """
        Generate current TOTP code.
        Returns dict with code and seconds until expiry, or None if no secret.
        Returns error dict if generation fails.
        """
        import logging
        logger = logging.getLogger('vault')

        if not self.otp_secret:
            return None

        import pyotp
        import time
        import urllib.parse

        try:
            secret = self.get_otp_secret()
            if not secret:
                return None

            # Handle otpauth:// URI format from Bitwarden
            if secret.startswith('otpauth://'):
                try:
                    parsed = urllib.parse.urlparse(secret)
                    params = urllib.parse.parse_qs(parsed.query)
                    if 'secret' in params:
                        secret = params['secret'][0]
                    else:
                        logger.error("Password %s: otpauth:// URI has no secret parameter", self.id)
                        return {
                            'error': True,
                            'message': 'Invalid TOTP URI format (missing secret parameter).'
                        }
                except Exception as e:
                    logger.error("Password %s: could not parse otpauth:// URI (%s)", self.id, type(e).__name__)
                    return {
                        'error': True,
                        'message': f'Failed to parse TOTP URI ({type(e).__name__}).'
                    }

            # Clean the secret (remove spaces, dashes, underscores)
            secret = secret.strip().replace(' ', '').replace('-', '').replace('_', '').upper()

            # Handle URL encoding (e.g., %3D for =)
            if '%' in secret:
                import urllib.parse
                try:
                    secret = urllib.parse.unquote(secret)
                except Exception as e:
                    logger.warning("Password %s: URL decode of TOTP secret failed (%s)", self.id, type(e).__name__)

            # Nothing about the seed is logged (117.92): not a slice, not
            # its length, not which characters it contains.

            # Add base32 padding if needed (must be multiple of 8)
            padding_needed = len(secret) % 8
            if padding_needed:
                secret += '=' * (8 - padding_needed)

            # Validate base32 format
            try:
                import base64
                base64.b32decode(secret)
            except Exception as e:
                # Check for common issues
                invalid_chars = set(c for c in secret if c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=')
                if invalid_chars:
                    logger.error("Password %s: TOTP secret contains characters that are not base32", self.id)
                    return {
                        'error': True,
                        'message': 'Invalid TOTP secret: it contains characters that are not valid base32 (A–Z, 2–7).'
                    }
                else:
                    logger.error("Password %s: TOTP secret is not valid base32 (%s)", self.id, type(e).__name__)
                    return {
                        'error': True,
                        'message': 'Invalid TOTP secret format (not valid base32).'
                    }

            totp = pyotp.TOTP(secret)
            code = totp.now()

            # Calculate seconds until next code
            current_time = time.time()
            time_remaining = 30 - (int(current_time) % 30)

            return {
                'code': code,
                'time_remaining': time_remaining,
                'issuer': self.otp_issuer or self.title
            }

        except Exception as e:
            logger.error("Password %s: OTP generation failed (%s)", self.id, type(e).__name__)
            return {
                'error': True,
                'message': f'OTP generation error ({type(e).__name__}).'
            }

    @property
    def is_expired(self):
        """Check if password has expired."""
        if not self.expires_at:
            return False
        from django.utils import timezone
        return timezone.now() > self.expires_at

    @property
    def days_until_expiration(self):
        """Days until password expires."""
        if not self.expires_at:
            return None
        from django.utils import timezone
        delta = self.expires_at - timezone.now()
        return delta.days

    @property
    def password_status(self):
        """
        Get password status: 'breached', 'weak', or 'safe'.
        Priority: breached > weak > safe
        """
        # Check if breached first (highest priority)
        if self.is_breached:
            return 'breached'

        # Check if weak (strength score < 50)
        if self.strength_score < 50:
            return 'weak'

        # Otherwise it's safe
        return 'safe'

    @property
    def password_status_display(self):
        """Get user-friendly display label for password status."""
        status_labels = {
            'breached': 'Breached',
            'weak': 'Weak',
            'safe': 'Safe'
        }
        return status_labels.get(self.password_status, 'Unknown')

    @property
    def password_status_color(self):
        """Get Bootstrap color class for password status."""
        status_colors = {
            'breached': 'danger',
            'weak': 'warning',
            'safe': 'success'
        }
        return status_colors.get(self.password_status, 'secondary')

    def save(self, *args, **kwargs):
        # Ensure password is never stored in plaintext
        if hasattr(self, '_plaintext_password'):
            self.set_password(self._plaintext_password)
            delattr(self, '_plaintext_password')
        self._envelope_pre_save()
        self._license_key_pre_save()
        from .metadata import apply_indexes
        apply_indexes(self)  # 151.17 blind indexes
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            from .metadata import INDEXED_FIELDS, bidx_column
            extra = [bidx_column(f) for f in INDEXED_FIELDS if f in update_fields]
            if extra:
                kwargs['update_fields'] = list(update_fields) + extra
        super().save(*args, **kwargs)
        self._envelope_post_save()

    def _license_key_pre_save(self):
        """On a v3 record a license key assigned in clear (forms, API) is sealed
        with v3 here; an unchanged legacy value loaded from the database is a
        downgrade and refused, never re-sealed (that would launder it)."""
        from .crypto import EncryptionDowngradeError, is_v3
        from .crypto.envelope import record_is_v3, report_downgrade
        value = self.license_key
        if not record_is_v3(self) or not value or is_v3(value):
            return
        loaded = self.__dict__.get('_envelope_loaded') or {}
        if loaded.get('license_key') is not None and value == loaded['license_key']:
            report_downgrade(self, 'license_key')
            raise EncryptionDowngradeError(
                'Refused: a legacy-format value in a record that uses envelope encryption v3')
        self.set_license_key(value)

    def reencrypt_for_organization(self, organization):
        """Move this entry to ``organization`` with every secret re-encrypted for
        it (ARCHITECTURE §2.6): v3 entries get a fresh DEK under the target
        customer's KEK; legacy entries are re-sealed with the target's AAD.
        Authorization (``decide(action='move')``) is the caller's job. The
        caller saves; nothing is written here."""
        from .crypto.envelope import record_is_v3
        from .crypto import keys as envelope_keys
        password = self.get_password() if self.encrypted_password else ''
        notes = self.get_secure_notes()
        otp = self.get_otp_secret() if self.otp_secret else ''
        license_key = self.get_license_key()
        self.organization = organization
        if record_is_v3(self):
            envelope_keys.forget_record_keys(self)
            self.__dict__['_envelope_fresh_dek'] = True
        self.__dict__['_envelope_rekeyed'] = True
        if password:
            self.set_password(password)
        else:
            self.encrypted_password = ''
        self.set_secure_notes(notes)
        if otp:
            self.set_otp_secret(otp)
        if license_key:
            self.set_license_key(license_key)


class PasswordRelation(BaseModel):
    """
    Generic relation linking passwords to other entities (assets, docs, etc).
    """
    RELATION_TYPES = [
        ('asset', 'Asset'),
        ('document', 'Document'),
        ('contact', 'Contact'),
        ('integration', 'Integration'),
    ]

    password = models.ForeignKey(Password, on_delete=models.CASCADE, related_name='relations')
    relation_type = models.CharField(max_length=50, choices=RELATION_TYPES)
    relation_id = models.PositiveIntegerField()

    class Meta:
        db_table = 'password_relations'
        unique_together = [['password', 'relation_type', 'relation_id']]
        indexes = [
            models.Index(fields=['relation_type', 'relation_id']),
        ]

    def __str__(self):
        return f"{self.password.title} -> {self.relation_type}:{self.relation_id}"


class PersonalVault(EnvelopeRecordMixin, BaseModel):
    """
    User-specific encrypted vault for personal quick notes.
    Each user has their own vault with user-specific encryption.
    Not tied to any organization - purely personal.
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='personal_vault_items')
    title = models.CharField(max_length=255)

    # Encrypted content
    encrypted_content = models.TextField()

    # Optional metadata (not encrypted)
    category = models.CharField(max_length=100, blank=True, help_text="Optional: Organize, Notes, Snippets, etc.")

    # Quick access favorites
    is_favorite = models.BooleanField(default=False)

    # Envelope encryption (151.6): see Password. Keys are per user.
    record_uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    crypto_version = models.PositiveSmallIntegerField(default=2, editable=False)
    # 151.16: a My Vault item can be client-side encrypted (host-proof); its
    # ciphertext is then in ProtectedPersonalItem and encrypted_content is blank.
    protection = models.CharField(max_length=12, choices=Password.PROTECTION_CHOICES, default='server')

    ENVELOPE_COLUMNS = {'encrypted_content': 'personal_content'}
    ENVELOPE_SCOPE = ('user', 'user_id')

    class Meta:
        db_table = 'personal_vault'
        ordering = ['-is_favorite', '-updated_at']
        indexes = [
            models.Index(fields=['user', 'title']),
            models.Index(fields=['user', 'is_favorite']),
        ]

    def __str__(self):
        return f"{self.user.username}: {self.title}"

    def set_content(self, plaintext_content):
        """
        Encrypt and store content using v2 encryption.
        Uses user ID as context for user-specific encryption.
        """
        from .crypto.envelope import seal_field
        self.encrypted_content = seal_field(
            self, 'personal_content', plaintext_content,
            legacy=lambda p: encrypt_v2(
                p,
                context=KEY_CONTEXT_GENERIC,
                org_id=None,  # Personal vault is not org-scoped
                record_type='personal_vault',
                record_id=self.user_id
            ))

    def get_content(self):
        """
        Decrypt and return content using v2 encryption.
        Falls back to v1 decryption for legacy content.
        """
        if self.protection == 'host_proof':  # 151.16: the server has no readable copy
            from .models_hostproof import ClientSideProtectedError
            raise ClientSideProtectedError(self.pk)
        from .crypto.envelope import open_field
        if not self.encrypted_content:
            return ''
        return open_field(
            self, 'personal_content', self.encrypted_content,
            legacy=lambda v: decrypt_v2(
                v,
                context=KEY_CONTEXT_GENERIC,
                org_id=None,
                record_type='personal_vault',
                record_id=self.user_id
            ))

    def save(self, *args, **kwargs):
        self._envelope_pre_save()
        super().save(*args, **kwargs)
        self._envelope_post_save()


class PasswordBreachCheck(BaseModel):
    """
    Track password breach check results from HaveIBeenPwned.
    Stores historical breach checks for each password.
    """
    password = models.ForeignKey(
        Password,
        on_delete=models.CASCADE,
        related_name='breach_checks'
    )
    checked_at = models.DateTimeField(auto_now_add=True)
    is_breached = models.BooleanField(default=False)
    breach_count = models.PositiveIntegerField(
        default=0,
        help_text='Number of times password found in breaches'
    )
    breach_source = models.CharField(
        max_length=50,
        default='haveibeenpwned',
        help_text='Source of breach data'
    )

    objects = OrganizationManager()

    class Meta:
        db_table = 'password_breach_checks'
        ordering = ['-checked_at']
        indexes = [
            models.Index(fields=['password', '-checked_at']),
            models.Index(fields=['is_breached']),
        ]

    def __str__(self):
        status = "BREACHED" if self.is_breached else "Safe"
        return f"{self.password.title} - {status} ({self.checked_at})"


# Add helper methods to Password model
def get_latest_breach_check(self):
    """Get most recent breach check result."""
    return self.breach_checks.first()


def is_breached(self):
    """Check if password is currently marked as breached."""
    latest = self.get_latest_breach_check()
    return latest and latest.is_breached


# Attach methods to Password model
Password.get_latest_breach_check = get_latest_breach_check
Password.is_breached = property(is_breached)


# ---------------------------------------------------------------------------
# Client portal access — extends Password with portal-visibility flags.
# Defined as a separate "extension" to avoid touching Password's main field
# layout. Migrations add the columns onto the password table directly.
# ---------------------------------------------------------------------------

# These fields are attached via add_to_class so existing Password rows
# remain untouched; only new behaviour is layered on.

CLIENT_ACCESS_MODES = [
    ('none', 'Staff only — never shown in client portal'),
    ('all_org', 'All members of the client organization'),
    ('specific_users', 'Specific portal users (explicit list)'),
    ('org_admin_managed', 'Delegated — the client org admin manages access'),
]


Password.add_to_class(
    'client_visible',
    models.BooleanField(
        default=False,
        help_text='If False, this password never appears in the customer portal — '
                  'regardless of access mode.',
    ),
)
Password.add_to_class(
    'client_access_mode',
    models.CharField(
        max_length=20, choices=CLIENT_ACCESS_MODES, default='none',
        help_text='Who within the client org can see this password in the portal.',
    ),
)
Password.add_to_class(
    'client_allowed_users',
    models.ManyToManyField(
        User, blank=True, related_name='vault_passwords_granted',
        help_text='Explicit user list — only honoured when access_mode="specific_users".',
    ),
)


def password_visible_to_portal_user(self, user, *, is_member=None):
    """Return True if `user` should see this password in the customer portal.

    Rules:
      * `is_personal=True` is never portal-visible
      * `client_visible=False` is never portal-visible
      * Mode `none`            → False
      * Mode `all_org`         → user has Membership in this Password.organization
      * Mode `specific_users`  → user in `client_allowed_users` AND has Membership
      * Mode `org_admin_managed` → handled like `specific_users` (the org_admin
        is responsible for adding users to `client_allowed_users`)

    Always denies if the user has no active membership in this org.
    """
    if not user or not user.is_authenticated or self.is_personal or not self.client_visible:
        return False
    mode = self.client_access_mode or 'none'
    if mode not in ('all_org', 'specific_users', 'org_admin_managed'):
        return False
    if is_member is None:
        # `is_member` lets a caller that already knows the membership (vault.policy
        # memoizes it per request) skip this query on list pages (151.4).
        is_member = _portal_membership_active(self, user)
    if not is_member:
        return False
    if mode == 'all_org':
        return True
    return _in_client_allowed_users(self, user)


def _portal_membership_active(password, user):
    """Whether `user` has an active membership in the entry's customer (False when it cannot be read)."""
    try:
        from accounts.models import Membership
        return Membership.objects.filter(
            user=user, organization_id=password.organization_id, is_active=True,
        ).exists()
    except Exception:
        return False


def _in_client_allowed_users(password, user):
    prefetched = getattr(password, '_prefetched_objects_cache', {}).get('client_allowed_users')
    if prefetched is not None:
        # A prefetch (possibly narrowed to `user`): absence means not granted.
        return any(u.pk == user.pk for u in prefetched)
    return password.client_allowed_users.filter(pk=user.pk).exists()


Password.add_to_class('visible_to_portal_user', password_visible_to_portal_user)


# ---------------------------------------------------------------------------
# VaultAccessRule (v3.17.163) — GeoIP / IP / time-of-day access gates for
# vault Passwords. Decision engine lives in `vault/access_rules.py`.
# ---------------------------------------------------------------------------


class VaultAccessRule(models.Model):
    """
    Access rule that gates a vault Password's reveal/view based on
    the requester's GeoIP country, source IP / CIDR, and current time.

    Rules are scoped to one of: a specific Password, a specific User,
    or an Organization. Multiple rules can apply -- DENY rules win,
    then highest-priority ALLOW. If no rule matches, default is ALLOW
    (back-compat with installs that have no rules configured).
    """
    SCOPE_CHOICES = [
        ('item', 'Specific Password'),
        ('user', 'Specific User'),
        ('organization', 'Organization'),
    ]
    EFFECT_CHOICES = [
        ('allow', 'Allow access'),
        ('deny', 'Deny access'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='vault_access_rules',
        help_text='Tenant that owns the rule. For organization-scoped '
                  'rules this is also the target.',
    )
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    priority = models.PositiveIntegerField(
        default=100,
        help_text='Lower number = checked first.',
    )
    effect = models.CharField(
        max_length=20, choices=EFFECT_CHOICES, default='allow',
    )

    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES)
    target_password = models.ForeignKey(
        'vault.Password', on_delete=models.CASCADE, null=True, blank=True,
        related_name='access_rules',
        help_text='Required when scope=item.',
    )
    target_user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        null=True, blank=True, related_name='vault_access_rules',
        help_text='Required when scope=user.',
    )
    # scope=organization uses the `organization` FK above

    # GeoIP restrictions -- list of ISO 3166-1 alpha-2 codes
    allowed_countries = models.JSONField(
        default=list, blank=True,
        help_text='ISO codes that pass. Empty = no country restriction. '
                  'Example: ["US", "CA", "GB"].',
    )
    blocked_countries = models.JSONField(
        default=list, blank=True,
        help_text='ISO codes that fail (overrides allowed_countries).',
    )

    # IP restrictions -- list of CIDR strings
    allowed_cidrs = models.JSONField(
        default=list, blank=True,
        help_text='Source IP CIDRs that pass. Empty = no IP restriction. '
                  'Example: ["10.0.0.0/8", "203.0.113.0/24"].',
    )
    blocked_cidrs = models.JSONField(
        default=list, blank=True,
        help_text='Source IP CIDRs that fail (overrides allowed_cidrs).',
    )

    # Time-of-day restrictions
    allowed_weekdays = models.JSONField(
        default=list, blank=True,
        help_text='List of weekday integers 0=Monday .. 6=Sunday. '
                  'Empty = all days allowed.',
    )
    allowed_hour_start = models.TimeField(
        null=True, blank=True,
        help_text='Earliest hour (in `timezone`) that access is allowed. '
                  'Blank = no time floor.',
    )
    allowed_hour_end = models.TimeField(
        null=True, blank=True,
        help_text='Latest hour. Blank = no time ceiling.',
    )
    timezone = models.CharField(
        max_length=60, default='UTC',
        help_text='IANA timezone name for the time window.',
    )

    # Step-up (117.20): when this rule allows access, the person must also
    # have confirmed their identity (password + authenticator code, or
    # password + passkey) within the last few minutes. Channels without a
    # browser session (API keys, browser extension, mobile app, portal
    # without confirmation) are refused for such entries.
    require_reauth = models.BooleanField(
        default=False,
        help_text='Require a fresh password (and authenticator) confirmation before a secret is shown.',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )

    class Meta:
        db_table = 'vault_access_rules'
        ordering = ['priority', '-updated_at']
        indexes = [
            models.Index(fields=['organization', 'is_active']),
            models.Index(fields=['scope', 'is_active']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_scope_display()} - {self.get_effect_display()})'

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.scope == 'item' and not self.target_password_id:
            raise ValidationError({'target_password': 'Required when scope=item.'})
        if self.scope == 'user' and not self.target_user_id:
            raise ValidationError({'target_user': 'Required when scope=user.'})
        if self.allowed_hour_start and self.allowed_hour_end and \
                self.allowed_hour_end <= self.allowed_hour_start:
            raise ValidationError({
                'allowed_hour_end': 'End time must be after start time.',
            })

    def matches_target(self, password, user):
        """True if this rule's scope-target matches (password, user)."""
        if self.scope == 'item':
            return self.target_password_id == password.pk
        if self.scope == 'user':
            return user is not None and self.target_user_id == user.pk
        if self.scope == 'organization':
            return self.organization_id == password.organization_id
        return False


class VaultRevealRequest(models.Model):
    """
    Phase 37 (v3.17.241): a request from a user to reveal a password
    that has `requires_reveal_approval=True`. Either approved by an
    admin (normal flow) or self-approved with `is_break_glass=True`
    and a mandatory justification (emergency flow).
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('denied', 'Denied'),
        ('cancelled', 'Cancelled'),
        ('expired', 'Expired'),
    ]

    password = models.ForeignKey(
        Password, on_delete=models.CASCADE, related_name='reveal_requests',
    )
    requester = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='vault_reveal_requests',
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    justification = models.TextField(
        help_text='Why the requester needs to reveal this password.',
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    decided_by = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='vault_reveal_decisions',
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_notes = models.TextField(blank=True)

    is_break_glass = models.BooleanField(
        default=False,
        help_text='True when the requester self-approved via the emergency '
                  'break-glass flow. Logs harder + auto-notifies admins.',
    )
    expires_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the approved reveal window closes. Default: 1 hour '
                  'after approval. Reveals after this point require a fresh request.',
    )
    revealed_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the requester actually revealed the password using '
                  'this approval. Single-use (cleared on use).',
    )

    # 151.12 (ARCHITECTURE §9): what the approval is bound to. claim_approval
    # spends it only for this credential, requester, customer, channel and
    # action; `any` is a channel or action the requester asked for on a
    # policy without single-use authorisation (and the binding of approvals
    # that existed before 151.12, see `legacy_binding`).
    GRANT_SINGLE_USE, GRANT_WINDOW, GRANT_CHECKOUT = 'single_use', 'window', 'checkout'
    GRANT_TYPE_CHOICES = [
        (GRANT_SINGLE_USE, 'One disclosure'),
        (GRANT_WINDOW, 'Time window'),
        (GRANT_CHECKOUT, 'Checkout'),
    ]
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    channel = models.CharField(max_length=16, default='web')
    action = models.CharField(max_length=32, default='reveal_password')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               db_constraint=False, related_name='+')
    grant_type = models.CharField(max_length=16, choices=GRANT_TYPE_CHOICES, default=GRANT_SINGLE_USE)
    window_ends = models.DateTimeField(null=True, blank=True)
    approvals_required = models.PositiveSmallIntegerField(default=1)
    approvals_received = models.PositiveSmallIntegerField(default=0)
    consumed_channel = models.CharField(max_length=16, blank=True)
    legacy_binding = models.BooleanField(
        default=False, help_text='Existed before 151.12; bound at upgrade to its credential, requester, '
                                 'customer, any channel and any reveal action of that credential.')

    class Meta:
        db_table = 'vault_reveal_requests'
        ordering = ['-requested_at']
        indexes = [
            models.Index(fields=['password', 'status']),
            models.Index(fields=['requester', '-requested_at']),
            models.Index(fields=['status', 'expires_at']),
        ]

    def __str__(self):
        flag = ' (break-glass)' if self.is_break_glass else ''
        return f'{self.requester.username} → {self.password.title}{flag} [{self.status}]'

    @property
    def is_currently_valid(self) -> bool:
        """True if this approval can be used to reveal right now."""
        if self.status != 'approved':
            return False
        if self.revealed_at is not None:
            return False  # single-use
        # 151.12: an approval without an end is never usable.
        if self.expires_at is None or self.expires_at <= timezone.now():
            return False
        return True

    @property
    def approver_count(self) -> int:
        return int(self.approvals_received or 0)

    def save(self, *args, **kwargs):
        # 151.12: the customer binding is always the credential's own customer
        # at the time of the request; an approval does not follow a moved entry.
        if self.organization_id is None and self.password_id is not None:
            self.organization_id = (Password.objects.filter(pk=self.password_id)
                                    .values_list('organization_id', flat=True).first())
            update_fields = kwargs.get('update_fields')
            if update_fields is not None:
                kwargs['update_fields'] = list(update_fields) + ['organization']
        super().save(*args, **kwargs)

    def approve(self, *, user, notes='', window_minutes=60):
        from datetime import timedelta as _td
        self.status = 'approved'
        self.decided_by = user
        self.decided_at = timezone.now()
        self.decision_notes = (notes or '')[:5000]
        self.expires_at = self.decided_at + _td(minutes=window_minutes)
        self.save(update_fields=['status', 'decided_by', 'decided_at',
                                  'decision_notes', 'expires_at'])

    def deny(self, *, user, notes=''):
        self.status = 'denied'
        self.decided_by = user
        self.decided_at = timezone.now()
        self.decision_notes = (notes or '')[:5000]
        self.save(update_fields=['status', 'decided_by', 'decided_at',
                                  'decision_notes'])

    def mark_revealed(self):
        self.revealed_at = timezone.now()
        self.save(update_fields=['revealed_at'])


# ---------------------------------------------------------------------------
# WebExtensionAuthToken (Phase 28 — v3.17.327) — short-lived bearer tokens
# scoped to browser-extension sessions. Extensions never carry the user's
# Django session cookie; they exchange the user's password for a token via
# the Settings UI, then send `Authorization: Bearer <token>` on every API
# call. Tokens are revocable, expire automatically, and carry an optional
# organization pin for cross-org-aware extensions.
# ---------------------------------------------------------------------------


class WebExtensionAuthToken(models.Model):
    """
    Bearer-auth token issued to a browser-extension installation. One user
    can have multiple tokens (e.g. Chrome on Mac + Firefox on a different
    machine); each is independently revocable.

    Fields:
      * user            — owning user (membership scope is resolved at call
                          time via the standard org middleware).
      * organization    — optional pin; when set, the token only resolves
                          requests whose `X-Organization-Id` header matches
                          (or is omitted, in which case the pinned org is
                          used). When None, the extension can switch orgs
                          freely (still constrained by user memberships).
      * token_hash      — HMAC-SHA256 of the bearer token (see
                          `vault.secret_fields.hash_token`). The token itself
                          is returned once at issue and never stored, so a
                          database read does not yield working credentials.
      * token_prefix    — first characters of the token, for display only.
      * label           — user-supplied free text ("Chrome on Mac"). Helps
                          the user identify which extension to revoke.
      * created_at      — issue timestamp.
      * last_used_at    — bumped on every authenticated extension call so
                          the user can see "last seen 5 minutes ago".
      * expires_at      — hard expiry. Tokens past this point cannot
                          authenticate even if not explicitly revoked.
      * revoked_at      — explicit revocation timestamp. Once set, the
                          token is permanently dead.
    """
    DEFAULT_TTL_DAYS = 30

    user = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='extension_tokens',
    )
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, null=True, blank=True,
        related_name='extension_tokens',
        help_text='Optional organization pin. NULL = token honours the '
                  'X-Organization-Id header per request.',
    )
    token_hash = models.CharField(
        max_length=64, unique=True, db_index=True,
        help_text='HMAC-SHA256 of the bearer token. The token itself is '
                  'returned to the extension once and never stored.',
    )
    token_prefix = models.CharField(
        max_length=12, blank=True,
        help_text='First characters of the token, for identification only.',
    )
    label = models.CharField(
        max_length=120, blank=True,
        help_text='User-friendly label (e.g. "Chrome on Mac").',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(
        help_text='Hard expiry. Tokens past this point cannot authenticate.',
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    master_paired_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the extension collected its master-password '
                  'verification key (once per token; re-pair = new token).',
    )
    # 151.5 (WP-02b): how the token was issued, for vault.policy.decide().
    mfa_verified = models.BooleanField(
        default=False,
        help_text='Issued from a session verified with a second factor (or a passkey). '
                  'Credentials whose policy requires MFA are refused to tokens without it.',
    )
    revoked_reason = models.CharField(
        max_length=40, blank=True, default='',
        help_text='Why the token was revoked (user, password_changed, two_factor_reset, ...).',
    )

    class Meta:
        db_table = 'vault_webextension_tokens'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self):
        return f'{self.user.username} — {self.label or "extension"}'

    @classmethod
    def issue(cls, *, user, organization=None, label='', ttl_days=None, mfa_verified=False):
        """
        Issue a new token. Returns the (unsaved-token-string, model_row)
        tuple so the view can return the secret to the client exactly once.
        """
        import secrets
        from datetime import timedelta as _td
        ttl = ttl_days or cls.DEFAULT_TTL_DAYS
        token_str = secrets.token_urlsafe(32)
        row = cls.objects.create(
            user=user,
            organization=organization,
            token_hash=cls.hash(token_str),
            token_prefix=token_str[:8],
            label=(label or '')[:120],
            expires_at=timezone.now() + _td(days=ttl),
            mfa_verified=bool(mfa_verified),
        )
        return token_str, row

    HASH_PURPOSE = 'vault.webextension'

    @classmethod
    def hash(cls, raw_token):
        return hash_token(raw_token, cls.HASH_PURPOSE)

    @classmethod
    def lookup(cls, raw_token):
        """Row for a presented bearer token, or None."""
        if not raw_token:
            return None
        return (cls.objects.select_related('user', 'organization')
                .filter(token_hash=cls.hash(raw_token)).first())

    def revoke(self, reason=''):
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.revoked_reason = (reason or '')[:40]
            self.save(update_fields=['revoked_at', 'revoked_reason'])

    # 151.5: new tokens live at most this long (older tokens keep their expiry).
    MAX_TTL_DAYS = 90

    @property
    def is_active(self) -> bool:
        if self.revoked_at is not None:
            return False
        if self.expires_at and self.expires_at <= timezone.now():
            return False
        return True

    # Master-password verification key (117.90). Derived with HKDF from the
    # install master key, bound to this user and this token, so it can be
    # neither computed from a database copy (the old construction used the
    # stored password hash) nor reused across tokens or users.
    VERIFY_MASTER_CONTEXT = b'vault_extension_verify_master_v1'

    def verify_master_keys(self):
        """Candidate keys: current master key first, then any previous key
        still configured for rotation. Raises EncryptionError when no
        master key is configured (callers fail closed)."""
        from .encryption import get_decryption_keys
        from .encryption_v2 import derive_key
        info = b'|'.join([
            self.VERIFY_MASTER_CONTEXT,
            b'user:%d' % self.user_id,
            b'token:%d' % self.pk,
            self.created_at.isoformat().encode('ascii'),
        ])
        return [derive_key(info, master) for master in get_decryption_keys()]

    def touch(self):
        """Bump last_used_at to now. Cheap single-field save."""
        self.last_used_at = timezone.now()
        self.save(update_fields=['last_used_at'])


# Vault security state (roadmap 151.2): lockdowns, suspensions, incidents,
# counters, generations and settings live in their own module.
from .models_security import (  # noqa: E402,F401
    VaultAccessCounter, VaultCustomerTouch, VaultIncidentNote, VaultLockdown, VaultLockdownTarget,
    VaultPolicyGeneration, VaultSecurityIncident, VaultSecuritySettings, VaultSessionGeneration,
    VaultStepUpClaim, VaultSuspension,
)
# Root key store (roadmap 151.3): key references, recovery verifications, crypto state.
from .models_keystore import VaultCryptoState, VaultRecoveryVerification, VaultRootKeyRef  # noqa: E402,F401
# Envelope encryption v3 (roadmap 151.6): wrapped customer KEKs and record DEKs.
from .models_envelope import VaultCustomerKey, VaultDataKey  # noqa: E402,F401
# Security classification policy rows (roadmap 151.7).
from .models_classification import VaultClassificationPolicy  # noqa: E402,F401
# Approval decisions, access grants and checkouts (roadmap 151.12).
from .models_approvals import VaultAccessGrant, VaultApprovalDecision, VaultCheckout  # noqa: E402,F401
# Key rotation and re-encryption jobs (roadmap 151.10).
from .models_rotation import VaultKeyRotationJob, VaultLegacyCiphertext, VaultMigrationRun  # noqa: E402,F401
# Suspicious access detection rules, settings and known devices (roadmap 151.13).
from .models_detection import VaultDetectionRule, VaultDetectionSettings, VaultKnownDevice  # noqa: E402,F401
# Emergency lockdown recovery code and rotation workflow (roadmap 151.14).
from .models_lockdown import VaultLockdownRecoveryCode, VaultRotationTask  # noqa: E402,F401
# Roadmap 151.16 / 151.19: high-security (client-side encrypted) entries.
from .models_hostproof import (  # noqa: E402,F401
    ProtectedPersonalItem, ProtectedSecret, ProtectedSecretKey, VaultKeyPin, VaultKeyRotationWrap, VaultRecoveryKey,
    VaultRecoveryRequest, VaultRecoveryShare, VaultRecoveryShareRelease, VaultUserKeypair,
)

from .models_health import VaultPasswordHealthCheck  # noqa: E402,F401
