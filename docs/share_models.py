"""Document share links (107.2): time-limited, revocable, read-only links to one document or one of its versions.

The link's bearer token is a 256-bit random value shown once; only its SHA-256 is stored (`token_hash`) and the
first characters (`token_prefix`) help staff tell links apart. An optional password is stored as a Django password
hash. A link belongs to the document's customer and ends at its expiry, when staff revoke it, when its view limit is
used up, after too many wrong passwords, or when the document stops being live.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

MAX_FAILED_PASSWORDS = 10


class DocumentShareLink(models.Model):
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='document_share_links')
    document = models.ForeignKey('docs.Document', on_delete=models.CASCADE, related_name='share_links')
    # Set: the link shows exactly that earlier version. Empty: the document as it reads now.
    version = models.ForeignKey('docs.DocumentVersion', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='share_links')
    label = models.CharField(max_length=120, blank=True, help_text='Who it was shared with or why (staff only).')
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token_prefix = models.CharField(max_length=8, editable=False)
    password_hash = models.CharField(max_length=255, blank=True, editable=False)
    expires_at = models.DateTimeField()
    max_views = models.PositiveIntegerField(null=True, blank=True, help_text='Empty: unlimited until it expires.')
    view_count = models.PositiveIntegerField(default=0)
    last_viewed_at = models.DateTimeField(null=True, blank=True)
    failed_attempts = models.PositiveIntegerField(default=0)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   related_name='document_share_links')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'document_share_links'
        ordering = ['-created_at']  # noqa: RUF012
        indexes = [models.Index(fields=['organization', 'document'])]  # noqa: RUF012

    def __str__(self):
        return f'Share link {self.token_prefix}… for {self.document_id}'

    @property
    def has_password(self) -> bool:
        return bool(self.password_hash)

    def status(self, now=None) -> str:
        """`revoked`, `expired`, `locked` (too many wrong passwords), `used_up` (view limit) or `active`."""
        now = now or timezone.now()
        if self.revoked_at:
            return 'revoked'
        if self.expires_at <= now:
            return 'expired'
        if self.failed_attempts >= MAX_FAILED_PASSWORDS:
            return 'locked'
        if self.max_views is not None and self.view_count >= self.max_views:
            return 'used_up'
        return 'active'

    @property
    def is_active(self) -> bool:
        return self.status() == 'active'
