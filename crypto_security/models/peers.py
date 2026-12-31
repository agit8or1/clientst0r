"""What a connected application reported for one customer (158.12)."""
import uuid

from django.conf import settings
from django.db import models

from core.models import Organization

from .findings import Finding


class PeerState(models.Model):
    """One application at one customer. It holds figures and dates, never records."""
    connection = models.ForeignKey('connect.Connection', on_delete=models.CASCADE, related_name='+')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    categories = models.JSONField(default=list, blank=True)
    collector = models.CharField(max_length=80, blank=True)
    can_remediate = models.BooleanField(default=False)
    # {message type: [revision, digest]}: older messages are ignored.
    revisions = models.JSONField(default=dict, blank=True)
    collection = models.CharField(max_length=10, blank=True)
    collected_at = models.DateTimeField(null=True, blank=True)
    health = models.CharField(max_length=10, blank=True)
    message = models.CharField(max_length=300, blank=True)
    last_result = models.CharField(max_length=300, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    # Ours, and theirs. Either one stops it; only people start it again.
    paused = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')

    class Meta:
        db_table = 'crypto_security_peer'
        constraints = [models.UniqueConstraint(fields=['connection', 'organization'], name='crypto_peer_unique')]
        verbose_name = 'connected application'


class PeerRequest(models.Model):
    """A change we asked a connected application for."""
    STATES = (('sent', 'Sent'), ('received', 'Received'), ('declined', 'Declined'), ('planned', 'Planned'),
              ('in_progress', 'In progress'), ('done', 'Reported as done'), ('failed', 'Failed'))
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name='peer_requests')
    peer = models.ForeignKey(PeerState, on_delete=models.CASCADE, related_name='requests')
    state = models.CharField(max_length=12, choices=STATES, default='sent')
    message = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_peer_request'
        ordering = ['-created_at', '-pk']
