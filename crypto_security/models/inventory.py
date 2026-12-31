"""Cryptographic inventory: what is used where, and the evidence for it (158).

A CryptoRecord is one use of one algorithm at one place. It never holds key
material. Observations are append-only; an identical repeat only moves
`last_seen_at`, so history shows changes, not every collection.
"""
from django.core.exceptions import ValidationError
from django.db import models

from core.models import Organization
from core.utils import OrganizationManager

from .. import vocab
from .authorization import CollectionAuthorization


class CryptoRecord(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    # An asset may be deleted or merged; the record and its history stay.
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    asset_name = models.CharField(max_length=255, blank=True, help_text='Name when last seen; kept after removal.')
    category = models.CharField(max_length=20, choices=vocab.COLLECTION_CATEGORIES)
    component = models.CharField(max_length=255, blank=True, help_text='Service, library, tunnel or certificate.')
    component_version = models.CharField(max_length=100, blank=True)
    vendor = models.CharField(max_length=200, blank=True)
    protocol = models.CharField(max_length=60, blank=True)
    protocol_version = models.CharField(max_length=40, blank=True)
    purpose = models.CharField(max_length=20, choices=vocab.PURPOSES, default='unknown')
    algorithm_key = models.CharField(max_length=40, blank=True, db_index=True, help_text='Empty: not recognized.')
    algorithm_name = models.CharField(max_length=200, help_text='The name as the source wrote it.')
    parameter = models.CharField(max_length=60, blank=True)
    # Identity across repeats: a digest of customer, place, purpose and algorithm.
    fingerprint = models.CharField(max_length=64, editable=False)
    current = models.ForeignKey('Observation', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                editable=False)
    conflicting = models.BooleanField(default=False, editable=False,
                                      help_text='Current sources disagree about the state.')
    retired_at = models.DateTimeField(null=True, blank=True)
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'crypto_security_record'
        ordering = ['asset_name', 'component', 'pk']
        constraints = [models.UniqueConstraint(fields=['organization', 'fingerprint'], name='crypto_record_unique')]
        indexes = [models.Index(fields=['organization', 'category', 'retired_at'], name='crypto_record_category'),
                   models.Index(fields=['asset', 'retired_at'], name='crypto_record_asset')]

    def __str__(self):
        return f'{self.asset_name or self.component}: {self.algorithm_name}'

    def clean(self):
        if self.asset_id and self.asset.organization_id != self.organization_id:
            raise ValidationError({'asset': 'This asset belongs to another customer.'})


class Observation(models.Model):
    record = models.ForeignKey(CryptoRecord, on_delete=models.CASCADE, related_name='observations')
    authorization = models.ForeignKey(CollectionAuthorization, on_delete=models.RESTRICT, related_name='+')
    source = models.CharField(max_length=20, choices=vocab.SOURCES)
    source_ref = models.CharField(max_length=120, blank=True)
    source_record = models.CharField(max_length=200, blank=True)
    state = models.CharField(max_length=20, choices=vocab.EVIDENCE_STATES, default='unknown')
    confidence = models.CharField(max_length=10, choices=vocab.CONFIDENCE, default='unknown')
    observed_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    fresh_until = models.DateTimeField()

    class Meta:
        db_table = 'crypto_security_observation'
        ordering = ['-last_seen_at', '-pk']
        indexes = [models.Index(fields=['record', 'source', 'source_ref'], name='crypto_obs_source')]
