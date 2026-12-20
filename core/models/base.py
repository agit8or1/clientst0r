"""Tags and badge colours, the abstract base model, relations, favorites and secure notes.

core.models.base: moved verbatim from core/models.py (roadmap 153.71).
"""
import re
from django.db import models
from vault.secret_fields import SealedTextField
from django.utils.text import slugify
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from .organization import Organization


_HEX_COLOUR = re.compile(r'^#[0-9a-fA-F]{6}$')


def badge_colours_for(colour, fallback='#6c757d'):
    """(fill, text) for a user-chosen hex colour: the text is #000 or #fff, whichever
    contrasts more; anything that is not #rrggbb uses the fallback. Templates set
    them with data-ui-bg / data-ui-color (no style attribute, roadmap 117.74)."""
    colour = colour if isinstance(colour, str) and _HEX_COLOUR.match(colour) else fallback
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    text = '#000' if (lum + 0.05) / 0.05 >= 1.05 / (lum + 0.05) else '#fff'
    return colour, text


def badge_style_for(colour, fallback='#6c757d'):
    """`background-color:<colour>;color:<#000 or #fff>` (see badge_colours_for)."""
    fill, text = badge_colours_for(colour, fallback)
    return f'background-color:{fill};color:{text};'


class Tag(models.Model):
    """
    Generic tagging model for various entities.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='tags')
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100)
    color = models.CharField(max_length=7, default='#6c757d')  # Hex color
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'tags'
        unique_together = [['organization', 'slug']]
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def badge_style(self):
        """Inline style for the tag's badge: its colour, with black or white
        text, whichever contrasts more (white on orange or yellow does not read)."""
        return badge_style_for(self.color)

    @property
    def badge_bg(self):
        return badge_colours_for(self.color)[0]

    @property
    def badge_fg(self):
        return badge_colours_for(self.color)[1]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class BaseModel(models.Model):
    """
    Abstract base model with common fields.
    """
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Relation(BaseModel):
    """
    Generic relationship model that can link any two objects.
    Links from 'source' to 'target' with a relationship type.

    Examples:
    - Asset -> Document (relation_type='documented_by')
    - Asset -> Password (relation_type='credentials')
    - Document -> Asset (relation_type='applies_to')
    - Contact -> Asset (relation_type='responsible_for')
    """
    RELATION_TYPES = [
        ('applies_to', 'Applies To'),
        ('contains', 'Contains'),
        ('credentials', 'Credentials'),
        ('depends_on', 'Depends On'),
        ('documented_by', 'Documented By'),
        ('related_to', 'Related To'),
        ('responsible_for', 'Responsible For'),
        ('used_by', 'Used By'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='relations')
    relation_type = models.CharField(max_length=50, choices=RELATION_TYPES, default='related_to')

    # Source object (what is linking)
    source_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='source_relations'
    )
    source_object_id = models.PositiveIntegerField()
    source_object = GenericForeignKey('source_content_type', 'source_object_id')

    # Target object (what is being linked to)
    target_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='target_relations'
    )
    target_object_id = models.PositiveIntegerField()
    target_object = GenericForeignKey('target_content_type', 'target_object_id')

    # Optional description/notes about the relationship
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'relations'
        indexes = [
            models.Index(fields=['organization', 'source_content_type', 'source_object_id']),
            models.Index(fields=['organization', 'target_content_type', 'target_object_id']),
            models.Index(fields=['relation_type']),
        ]

    def __str__(self):
        return f"{self.source_object} -> {self.get_relation_type_display()} -> {self.target_object}"

    def get_source_type(self):
        """Get human-readable source type."""
        return self.source_content_type.model

    def get_target_type(self):
        """Get human-readable target type."""
        return self.target_content_type.model


class Favorite(models.Model):
    """
    Generic favorites/bookmarks system.
    Users can favorite any object type (passwords, documents, assets, etc).
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favorites')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='favorites', null=True, blank=True)

    # Generic relation to any favoritable object
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')

    # Optional notes about why favorited
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'favorites'
        unique_together = [['user', 'content_type', 'object_id']]
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'content_type']),
            models.Index(fields=['user', '-created_at']),
        ]

    def __str__(self):
        return f"{self.user.username} favorited {self.content_object}"


class SecureNote(BaseModel):
    """
    Encrypted notes that can be sent securely between users.
    Notes are encrypted and can have expiration/read-once behavior.
    """
    from django.contrib.auth.models import User

    # Sender
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_secure_notes')

    # Recipients (many-to-many for group sharing)
    recipients = models.ManyToManyField(User, related_name='received_secure_notes')

    # Organization context (optional)
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='secure_notes', null=True, blank=True)

    # Content
    title = models.CharField(max_length=255)
    encrypted_content = SealedTextField(legacy='v1')  # Encrypted message body (enc2$ envelope)
    label = models.CharField(max_length=255, blank=True, help_text='Optional label for tracking/organizing secret links')

    # Link-only mode (Issue #47)
    link_only = models.BooleanField(default=False, help_text='Link-only mode: no recipients, share via URL')
    # Only the HMAC of the link token is stored (vault.secret_fields.hash_token);
    # the link is shown to the sender once, when it is created or regenerated.
    access_token_hash = models.CharField(
        max_length=64, unique=True, null=True, blank=True,
        help_text='HMAC-SHA256 of the link-only access token (the token is shown once)')
    link_issued_at = models.DateTimeField(
        null=True, blank=True, help_text='When the current secret link was created')

    # Security settings
    expires_at = models.DateTimeField(null=True, blank=True, help_text='Auto-delete after this time')
    read_once = models.BooleanField(default=False, help_text='Delete after first read')
    require_password = models.BooleanField(default=False, help_text='Require password to decrypt')
    access_password = models.CharField(max_length=255, blank=True, help_text='Hashed password for access')

    # Phase 3: Advanced features (Issue #47)
    max_views = models.PositiveIntegerField(null=True, blank=True, help_text='Maximum number of views before auto-expiring')

    # Tracking
    read_by = models.ManyToManyField(User, related_name='read_secure_notes', blank=True)
    read_count = models.PositiveIntegerField(default=0)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        db_table = 'secure_notes'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['sender', '-created_at']),
            models.Index(fields=['-created_at']),
        ]

    def __str__(self):
        return f"SecureNote from {self.sender.username}: {self.title}"

    def set_content(self, plaintext_content):
        """Encrypt and store content."""
        field = self._meta.get_field('encrypted_content')
        self.encrypted_content = field.seal(plaintext_content) if plaintext_content else ''

    def get_content(self):
        """Decrypt and return content (pre-envelope v1 values still read)."""
        if not self.encrypted_content:
            return ''
        return self._meta.get_field('encrypted_content').unseal_text(self.encrypted_content)

    ACCESS_TOKEN_PURPOSE = 'core.securenote.link'

    @classmethod
    def hash_access_token(cls, raw):
        from vault.secret_fields import hash_token
        return hash_token(raw, cls.ACCESS_TOKEN_PURPOSE)

    @classmethod
    def lookup_link(cls, raw):
        """Link-only note for a presented token, or None."""
        if not raw:
            return None
        return cls.objects.filter(access_token_hash=cls.hash_access_token(raw),
                                  link_only=True).first()

    def generate_access_token(self):
        """Issue a new link token (replacing any previous link).

        Returns the raw token, which is also kept on this instance until it
        is garbage-collected so the creating view can show it once. Only its
        hash is saved.
        """
        import secrets
        from django.utils import timezone
        raw = secrets.token_urlsafe(48)
        self.access_token_hash = self.hash_access_token(raw)
        self.link_issued_at = timezone.now()
        self._raw_access_token = raw
        return raw

    def get_share_url(self, request=None, token=None):
        """The shareable URL — only available right after the token was
        generated on this instance (or when the caller supplies it)."""
        token = token or getattr(self, '_raw_access_token', None)
        if not self.link_only or not token:
            return None
        from django.urls import reverse
        path = reverse('core:secure_note_view_link', kwargs={'token': token})
        if request:
            # Recipients open it on the customer portal surface (its own
            # host name when one is configured).
            from core.portal_surface import portal_absolute_url
            return portal_absolute_url(path, request)
        return path

    def mark_as_read(self, user):
        """Mark note as read by user."""
        if user not in self.read_by.all():
            self.read_by.add(user)
            self.read_count += 1
            self.save(update_fields=['read_count'])

            # Delete if read_once is enabled
            if self.read_once:
                self.is_deleted = True
                self.save(update_fields=['is_deleted'])

    def can_be_read_by(self, user):
        """Check if user can read this note."""
        if self.is_deleted:
            return False
        if self.sender == user:
            return True
        # Link-only notes are read through their secret link
        # (`secure_note_view_link`), never by primary key: until this release
        # any signed-in user could open one at /core/secure-notes/<pk>/,
        # bypassing the token, max_views and the customer boundary (ticket
        # secure messages are link-only notes).
        return self.recipients.filter(pk=getattr(user, 'pk', None)).exists()

    @property
    def is_expired(self):
        """Check if note has expired."""
        if not self.expires_at:
            return False
        from django.utils import timezone
        return timezone.now() > self.expires_at
