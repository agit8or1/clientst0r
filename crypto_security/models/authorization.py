"""Collection authorizations: who allowed which evidence, for what, until when (158)."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import Organization
from core.utils import OrganizationManager

from .. import vocab
from .config import clean_keys, site_of


class CollectionAuthorization(models.Model):
    """One approved scope at one customer. It covers only what it names: an
    asset added later is covered only when `all_assets` was approved."""
    DRAFT, APPROVED, REVOKED = 'draft', 'approved', 'revoked'
    STATUSES = ((DRAFT, 'Waiting for approval'), (APPROVED, 'Approved'), (REVOKED, 'Revoked'))

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    location = models.ForeignKey('locations.Location', on_delete=models.RESTRICT, null=True, blank=True,
                                 related_name='+', help_text='Limit to one site; empty covers the customer.')
    all_assets = models.BooleanField(
        default=False, help_text='Covers every managed asset in the scope, including ones added later.')
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+',
                                    db_table='crypto_security_authorization_assets')
    excluded_assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+',
                                             db_table='crypto_security_authorization_excluded')
    source = models.CharField(max_length=20, choices=vocab.SOURCES)
    source_ref = models.CharField(max_length=120, blank=True, help_text='The one connection it covers, if any.')
    categories = models.JSONField(default=list)
    data_classes = models.JSONField(default=list, blank=True)
    justification = models.TextField()
    document_ref = models.CharField(max_length=300, blank=True, help_text='Contract or authorization document.')
    effective_from = models.DateTimeField()
    expires_at = models.DateTimeField()
    min_interval_minutes = models.PositiveIntegerField(default=1440, help_text='Shortest time between collections.')
    retention_days = models.PositiveIntegerField(default=730)
    collected_at = models.DateTimeField(null=True, blank=True, editable=False)
    collected_note = models.CharField(max_length=300, blank=True, editable=False)
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT, editable=False)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     related_name='+', editable=False)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+', editable=False)
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'crypto_security_authorization'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'source', 'status', 'expires_at'],
                                name='crypto_auth_lookup')]

    def __str__(self):
        return f'{self.organization}: {self.get_source_display()} ({self.get_status_display()})'

    def clean(self):
        self.categories = clean_keys(self.categories, vocab.CATEGORY_KEYS, 'collection categories')
        self.data_classes = clean_keys(self.data_classes, vocab.DATA_CLASS_KEYS, 'data classifications')
        errors = self._period_errors()
        if not self.categories:
            errors['categories'] = 'Choose at least one collection category.'
        if not (self.justification or '').strip():
            errors['justification'] = 'Say why this collection is needed.'
        if self.location_id and self.organization_id and not site_of(self.organization, self.location_id):
            errors['location'] = 'This site belongs to another customer.'
        if errors:
            raise ValidationError(errors)

    def _period_errors(self):
        if self.effective_from and self.expires_at and self.expires_at <= self.effective_from:
            return {'expires_at': 'The end must be after the start.'}
        return {}


class AuthorizationEvent(models.Model):
    """Append-only history of an authorization; survives edits of the scope."""
    authorization = models.ForeignKey(CollectionAuthorization, on_delete=models.CASCADE, related_name='events')
    action = models.CharField(max_length=20)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=300, blank=True)
    scope = models.JSONField(default=dict, help_text='The scope as it was at this moment.')

    class Meta:
        db_table = 'crypto_security_authorization_event'
        ordering = ['at', 'pk']
