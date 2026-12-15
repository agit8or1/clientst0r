"""Envelope encryption key rows (roadmap 151.6, docs/vault_security/ARCHITECTURE.md §2.1).

Only *wrapped* keys are stored: a customer KEK is AES-256-GCM encrypted under a
root key from the root key file (never in the database), a credential DEK under
its customer KEK. A database or backup alone therefore yields nothing usable.
Rotation (151.10) adds versions and never deletes one; deleting a customer or user
deletes its keys with its records (the data they protect is gone too).
"""
from django.conf import settings
from django.db import models
from django.db.models import Q
from core.deletion import CASCADE_CHECKED


KEY_STATUS_CHOICES = [
    ('active', 'Active'),
    ('decrypt_only', 'Decrypt only'),
    ('retired', 'Retired'),
]


class VaultCustomerKey(models.Model):
    """A key-encryption key for one customer (``organization``) or, for the
    Personal vault, one user (``owner_user``). Exactly one of the two is set."""
    organization = models.ForeignKey('core.Organization', null=True, blank=True, on_delete=CASCADE_CHECKED,
                                     related_name='vault_customer_keys')
    owner_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=CASCADE_CHECKED,
                                   related_name='vault_personal_keys')
    version = models.PositiveIntegerField()
    root_kid = models.CharField(max_length=16, help_text='Root key id this KEK is wrapped under.')
    wrapped_key = models.TextField(help_text='base64(nonce || AES-256-GCM(root key, KEK)); AAD binds scope, '
                                             'version and root kid.')
    status = models.CharField(max_length=16, choices=KEY_STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'vault_customer_keys'
        ordering = ['organization_id', 'owner_user_id', 'version']
        constraints = [
            models.CheckConstraint(
                condition=(Q(organization__isnull=False, owner_user__isnull=True)
                           | Q(organization__isnull=True, owner_user__isnull=False)),
                name='vault_custkey_one_scope'),
            models.UniqueConstraint(fields=['organization', 'version'], condition=Q(organization__isnull=False),
                                    name='vault_custkey_org_version'),
            models.UniqueConstraint(fields=['owner_user', 'version'], condition=Q(owner_user__isnull=False),
                                    name='vault_custkey_user_version'),
        ]

    @property
    def scope_label(self):
        return str(self.organization_id) if self.organization_id is not None else f'u{self.owner_user_id}'

    def __str__(self):
        return f'KEK {self.scope_label} v{self.version} ({self.status}, root {self.root_kid})'


class VaultDataKey(models.Model):
    """A per-record data-encryption key, wrapped by its customer KEK. Field keys
    are derived from it per purpose (HKDF); one record may have several
    versions while a rotation runs."""
    record_uuid = models.UUIDField(db_index=True)
    version = models.PositiveIntegerField()
    customer_key = models.ForeignKey(VaultCustomerKey, on_delete=models.CASCADE, related_name='data_keys')
    wrapped_key = models.TextField(help_text='base64(nonce || AES-256-GCM(KEK, DEK)); AAD binds scope, record '
                                             'uuid, DEK version and KEK version.')
    status = models.CharField(max_length=16, choices=KEY_STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'vault_data_keys'
        ordering = ['record_uuid', 'version']
        constraints = [
            models.UniqueConstraint(fields=['record_uuid', 'version'], name='vault_datakey_record_version'),
        ]

    def __str__(self):
        return f'DEK {self.record_uuid} v{self.version} ({self.status})'


class RecordIdentityError(ValueError):
    """Something tried to change a record's immutable ``record_uuid``."""


class EnvelopeRecordMixin:
    """Shared behaviour of vault records that carry ``record_uuid`` and
    ``crypto_version`` (Password, PersonalVault).

    - ``record_uuid`` is assigned in ``__init__`` (field default) and never changes:
      ``save()`` compares it with the value loaded from the database.
    - On a ``crypto_version=3`` record every column in ``ENVELOPE_COLUMNS`` must be
      empty or a v3 value when saved, and the owning customer/user cannot change
      without re-encryption: either would leave values that cannot be opened, or
      would accept substituted legacy ciphertext.
    """
    ENVELOPE_COLUMNS = {}          # column -> purpose
    ENVELOPE_SCOPE = ('org', 'organization_id')

    def envelope_scope(self):
        kind, attr = self.ENVELOPE_SCOPE
        return kind, getattr(self, attr)

    @classmethod
    def from_db(cls, db, field_names, values):
        inst = super().from_db(db, field_names, values)
        inst._envelope_snapshot()
        return inst

    def _envelope_snapshot(self):
        d = self.__dict__
        d['_envelope_loaded'] = {
            'record_uuid': d.get('record_uuid'),
            'scope': d.get(self.ENVELOPE_SCOPE[1]),
            'license_key': d.get('license_key'),
        }
        d.pop('_envelope_rekeyed', None)

    def _envelope_pre_save(self):
        from vault.crypto import EncryptionDowngradeError, EnvelopeIntegrityError, is_v3
        from vault.crypto import envelope
        loaded = self.__dict__.get('_envelope_loaded')
        if self.record_uuid is None:
            raise RecordIdentityError('record_uuid is required')
        if loaded is not None and loaded['record_uuid'] is not None:
            if str(self.record_uuid) != str(loaded['record_uuid']):
                raise RecordIdentityError('record_uuid is immutable')
        elif self.pk is not None:   # instance not loaded from the database: compare with the stored row
            stored = type(self)._base_manager.filter(pk=self.pk).values_list('record_uuid', flat=True).first()
            if stored is not None and str(stored) != str(self.record_uuid):
                raise RecordIdentityError('record_uuid is immutable')
        if self._state.adding:
            envelope.record_uses_v3(self)   # a new record decides its format once
        if not envelope.record_is_v3(self):
            return
        if (loaded is not None and loaded['scope'] is not None
                and loaded['scope'] != getattr(self, self.ENVELOPE_SCOPE[1])
                and not self.__dict__.get('_envelope_rekeyed')):
            raise EnvelopeIntegrityError('an envelope-encrypted entry cannot change customer or owner without '
                                         're-encryption')
        for column, purpose in self.ENVELOPE_COLUMNS.items():
            value = getattr(self, column)
            if value and not is_v3(value):
                envelope.report_downgrade(self, purpose)
                raise EncryptionDowngradeError(
                    'Refused: a legacy-format value in a record that uses envelope encryption v3')

    def _envelope_post_save(self):
        self._envelope_snapshot()
