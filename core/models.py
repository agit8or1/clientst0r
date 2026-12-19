"""
Core models - Organization and Tags
"""
import re
import uuid

from django.db import models
from vault.secret_fields import EncryptedTextField, EncryptedJSONField, SealedTextField

from core.backgrounds import (
    DEFAULT_COLOR as DEFAULT_BACKGROUND_COLOR,
    DEFAULT_STARTING_PRESET as DEFAULT_BACKGROUND_STARTING_PRESET,
    PRESET_CHOICES as BACKGROUND_PRESET_CHOICES,
)
from django.utils.text import slugify
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey


class Organization(models.Model):
    """
    Multi-tenant organization/tenant model.
    All data is scoped to an organization.
    """
    # Organization Type Choices (common types, but allows custom values)
    TYPE_FULLY_MANAGED = 'fully_managed'
    TYPE_BREAK_FIX = 'break_fix'
    TYPE_COMANAGED = 'co_managed'
    TYPE_CONSULTING = 'consulting'
    TYPE_PROJECT_BASED = 'project_based'
    TYPE_INTERNAL = 'internal'
    TYPE_SUBCONTRACTOR = 'subcontractor'
    TYPE_OTHER = 'other'

    SUBCONTRACTOR_TYPE = TYPE_SUBCONTRACTOR  # alias used by Phase 7 outsourcing

    ORGANIZATION_TYPE_CHOICES = [
        ('', 'Not Specified'),
        (TYPE_FULLY_MANAGED, 'Fully Managed'),
        (TYPE_BREAK_FIX, 'Break/Fix'),
        (TYPE_COMANAGED, 'Co-Managed'),
        (TYPE_CONSULTING, 'Consulting Only'),
        (TYPE_PROJECT_BASED, 'Project-Based'),
        (TYPE_INTERNAL, 'Internal / Staff'),
        (TYPE_SUBCONTRACTOR, 'Subcontractor / Outsourcing Partner'),
        (TYPE_OTHER, 'Other'),
    ]

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True)
    organization_type = models.CharField(
        max_length=50,
        choices=ORGANIZATION_TYPE_CHOICES,
        blank=True,
        default='',
        help_text="Client service type"
    )
    description = models.TextField(blank=True)

    # Company Information
    legal_name = models.CharField(max_length=255, blank=True, help_text="Full legal business name")
    tax_id = models.CharField(max_length=50, blank=True, help_text="Tax ID / EIN")

    # Address
    street_address = models.CharField(max_length=255, blank=True)
    street_address_2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=50, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, default='United States', blank=True)

    # Contact Information
    phone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    website = models.URLField(blank=True)

    # Primary Contact Person
    primary_contact_name = models.CharField(max_length=255, blank=True)
    primary_contact_title = models.CharField(max_length=100, blank=True)
    primary_contact_email = models.EmailField(blank=True)
    primary_contact_phone = models.CharField(max_length=50, blank=True)

    # Branding
    logo = models.ImageField(upload_to='organizations/logos/', blank=True, null=True)
    portal_primary_color = models.CharField(
        max_length=20, blank=True,
        help_text='v3.17.233: hex color (e.g. #0d6efd) used as the primary '
                  'accent on this org\'s customer portal pages. Empty = '
                  'fall back to the system default.',
    )

    # --- Phase 7: Outsourcing partner fields --------------------------
    is_outsourcing_partner = models.BooleanField(
        default=False,
        help_text='When true, this org can receive outsourced tickets via the '
                  'share-ticket-to-partner endpoint. Requires partner_secret.',
    )
    partner_secret = EncryptedTextField(
        blank=True,
        help_text='HMAC shared secret for verifying inbound webhook payloads. '
                  'Auto-generated when is_outsourcing_partner flips to True.',
    )
    partner_endpoint_url = models.URLField(
        blank=True,
        help_text='Inbound webhook URL on the partner side that should '
                  'receive ticket-share notifications.',
    )
    # v3.17.717 (roadmap 81.5): set the first time this partner sends a valid
    # share-bound signature (X-CST0R-Signature-V2). From then on its posts must
    # carry one, so the older body-only signature cannot be used to replay.
    # Clear it here if the partner goes back to a version without it.
    partner_signs_v2_since = models.DateTimeField(
        null=True, blank=True,
        help_text='When set, posts from this partner must carry the share-bound signature '
                  '(X-CST0R-Signature-V2). Set automatically; clear it if the partner downgrades.',
    )
    billing_markup_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='Optional markup % applied to time entries logged by techs '
                  'from this partner org when billed back to the originating '
                  'client. 0 = no markup.',
    )

    # Phase 18 (v3.17.240): multi-location client hierarchy. A parent
    # organization (e.g. a holding company) sees its descendants' rows
    # via OrganizationManager.for_organization(); descendants stay
    # scoped to themselves. Set blank for top-level organizations.
    parent = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='children',
        help_text='Parent organization. Use for branch / division / '
                  'subsidiary structures. The parent\'s queries see '
                  'descendants\' rows; descendants stay scoped to themselves.',
    )

    # Phase 18 v9 (v3.17.282): regional grouping. Free-text tag — the
    # multi-location report groups child orgs under their region label.
    # Examples: "EMEA", "Northeast", "Bay Area".
    region = models.CharField(
        max_length=80, blank=True,
        help_text='Region / area tag — drives the multi-location report '
                  'grouping. Free-text, normalized to lowercase for grouping.',
    )

    # Phase 18 v7 (v3.17.282): site-level SLA overrides. JSON dict
    # keyed by priority code → {response_minutes, resolution_minutes}.
    # When set, the PSA SLA engine uses these instead of the contract
    # / queue defaults for tickets on this org.
    sla_overrides = models.JSONField(
        default=dict, blank=True,
        help_text='Per-priority SLA override map: '
                  '{"P1": {"response_minutes": 15, "resolution_minutes": 240}}. '
                  'Empty = inherit from contract / queue defaults.',
    )

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)

    # Phase 23 v3.17.339 — exposure score
    exposure_score = models.PositiveIntegerField(
        default=0,
        help_text='Cached rolling security exposure score (0–1000). Recomputed by '
                  '`manage.py recompute_exposure_scores`. Severity-weighted sum of '
                  'open SecurityAlerts + open Vulnerabilities, scaled by asset count.',
    )
    exposure_score_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'organizations'
        ordering = ['name']

    @property
    def ancestors(self):
        """v3.17.240: walk up the parent chain (closest first)."""
        out = []
        node = self.parent
        seen = {self.pk}
        while node and node.pk not in seen:
            out.append(node)
            seen.add(node.pk)
            node = node.parent
        return out

    @property
    def breadcrumb_label(self):
        """`Parent → Child` for templates."""
        chain = list(reversed(self.ancestors))
        chain.append(self)
        return ' → '.join(o.name for o in chain)

    SLA_OVERRIDE_TARGETS = ('response_minutes', 'resolution_minutes')

    def sla_override_sources(self, priority_code: str, *, include_self=True):
        """Per-target SLA override lookup (116.34), walking up the parent
        chain: ``{'response_minutes': (minutes, org), 'resolution_minutes':
        (minutes, org)}`` with only the targets some level sets.

        Each target is resolved on its own: this customer's value, else the
        nearest ancestor's value for that target. A child that overrides only
        the response still inherits its parent's resolution. At each level the
        exact priority code is read first, then its lower-case form. Only
        positive whole minutes count; blank or invalid values are skipped.
        `include_self=False` starts at the parent (the inherited value shown
        next to a customer's own override fields)."""
        out = {}
        if not priority_code:
            return out
        chain = ([self] if include_self else []) + self.ancestors
        codes = [priority_code] + ([priority_code.lower()] if priority_code.lower() != priority_code else [])
        for org in chain:
            data = org.sla_overrides if isinstance(org.sla_overrides, dict) else {}
            for code in codes:
                entry = data.get(code)
                if not isinstance(entry, dict):
                    continue
                for key in self.SLA_OVERRIDE_TARGETS:
                    if key in out:
                        continue
                    try:
                        value = int(entry.get(key) or 0)
                    except (TypeError, ValueError):
                        continue
                    if value > 0:
                        out[key] = (value, org)
            if len(out) == len(self.SLA_OVERRIDE_TARGETS):
                break
        return out

    def sla_override_for(self, priority_code: str):
        """Phase 18 v7 (v3.17.282): the effective per-priority SLA override
        of this customer, ``{"response_minutes": N, "resolution_minutes": M}``
        with only the targets set somewhere in the parent chain, or None when
        no level sets either. Per target since 116.34 follow-up: own value,
        else the nearest ancestor's value for that target
        (`sla_override_sources`)."""
        found = self.sla_override_sources(priority_code)
        return {key: value for key, (value, _org) in found.items()} or None

    @property
    def normalized_region(self) -> str:
        """Lowercased, stripped region tag for case-insensitive grouping."""
        return (self.region or '').strip().lower()

    def __str__(self):
        return self.name

    @property
    def full_address(self):
        """Get full formatted address."""
        parts = []
        if self.street_address:
            parts.append(self.street_address)
        if self.street_address_2:
            parts.append(self.street_address_2)
        if self.city and self.state and self.postal_code:
            parts.append(f"{self.city}, {self.state} {self.postal_code}")
        elif self.city:
            parts.append(self.city)
        if self.country and self.country != 'United States':
            parts.append(self.country)
        return ', '.join(parts) if parts else ''

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        # Phase 7: auto-generate HMAC partner secret when an org becomes an
        # outsourcing partner. Token is 64 hex chars (32 bytes).
        if self.is_outsourcing_partner and not self.partner_secret:
            import secrets
            self.partner_secret = secrets.token_hex(32)
        super().save(*args, **kwargs)


class BetaTesterRequest(models.Model):
    """
    v3.17.473 — anonymous sign-up to beta-test the mobile app.
    Submitted from a public form; superuser approves; the admin page
    shows the opt-in URL + the emails to paste into Play Console's
    Internal Testing tester list.
    """
    from django.conf import settings as _django_settings

    STATUS_CHOICES = [
        ('pending', 'Pending review'),
        ('approved', 'Approved (give me the URL)'),
        ('added_to_play', 'Added to Play Console'),
        ('rejected', 'Rejected'),
    ]

    name = models.CharField(max_length=200)
    google_account_email = models.EmailField(
        help_text='The Gmail address signed into Play Store on the device '
                  'that will install the beta.',
    )
    company = models.CharField(max_length=200, blank=True)
    role = models.CharField(max_length=200, blank=True)
    message = models.TextField(blank=True)
    heard_from = models.CharField(max_length=200, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    submitted_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        _django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='beta_tester_decisions',
    )
    decision_note = models.CharField(max_length=500, blank=True)

    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)

    # v3.17.488 — when this row was forwarded from a remote install via
    # /core/beta-test/upstream/, this holds the origin host (e.g.
    # "https://customer-msp.example.com") so the operator can tell
    # which install the signup came from. Empty = local signup.
    source_install = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = 'core_beta_tester_requests'
        ordering = ['-submitted_at']
        indexes = [
            models.Index(fields=['status', '-submitted_at']),
            models.Index(fields=['google_account_email']),
        ]

    def __str__(self):
        return f'{self.name} <{self.google_account_email}> [{self.status}]'


class ConsultRequest(models.Model):
    """
    Free consultation request submitted via the About / MSP Reboot page.
    """
    # Contact info
    name = models.CharField(max_length=255)
    email = models.EmailField()
    company = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=50, blank=True)

    # Areas of interest — stored as comma-separated keys
    areas_of_interest = models.TextField(blank=True, help_text="Comma-separated area keys")

    # Free-form details
    description = models.TextField(blank=True, help_text="Tell us about your situation")
    best_time = models.CharField(max_length=100, blank=True, help_text="Best time to reach you")
    heard_from = models.CharField(max_length=255, blank=True, help_text="How did you hear about us?")

    # Meta
    submitted_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)
    notes = models.TextField(blank=True, help_text="Internal notes")

    AREA_CHOICES = [
        ('sales', 'Sales & New Business'),
        ('growth', 'Business Growth'),
        ('technical', 'Technical Challenges'),
        ('margins', 'Margin Improvement'),
        ('efficiency', 'Operational Efficiency'),
        ('tools', 'Tool Consolidation / Stack'),
        ('security', 'Security & Compliance'),
        ('staff', 'Staff & HR'),
        ('processes', 'MSP Processes & Workflows'),
        ('pricing', 'Pricing Strategy'),
        ('other', 'Other'),
    ]

    class Meta:
        db_table = 'consult_requests'
        ordering = ['-submitted_at']

    def __str__(self):
        return f"{self.name} ({self.email}) — {self.submitted_at:%Y-%m-%d}"

    def get_areas_list(self):
        if not self.areas_of_interest:
            return []
        return [a.strip() for a in self.areas_of_interest.split(',') if a.strip()]

    def get_areas_display(self):
        area_map = dict(self.AREA_CHOICES)
        return [area_map.get(a, a) for a in self.get_areas_list()]


class SupportRating(models.Model):
    """
    Admin-assigned support difficulty ratings for an organization, broken down by category.
    One record per organization + category (upserted on save).
    """
    CATEGORY_APPLICATION = 'application'
    CATEGORY_NETWORK = 'network'
    CATEGORY_CUSTOMER = 'customer'
    CATEGORY_HARDWARE = 'hardware'
    CATEGORY_OVERALL = 'overall'

    CATEGORY_CHOICES = [
        (CATEGORY_APPLICATION, 'Application'),
        (CATEGORY_NETWORK, 'Network'),
        (CATEGORY_CUSTOMER, 'Customer / Users'),
        (CATEGORY_HARDWARE, 'Hardware'),
        (CATEGORY_OVERALL, 'Overall'),
    ]

    RATING_CHOICES = [
        (1, 'Low'),
        (2, 'Moderate'),
        (3, 'Elevated'),
        (4, 'High'),
        (5, 'Critical'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='support_ratings'
    )
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    rating = models.PositiveSmallIntegerField(choices=RATING_CHOICES)
    notes = models.CharField(max_length=255, blank=True)
    rated_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='+'
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'support_ratings'
        unique_together = [['organization', 'category']]
        ordering = ['category']

    def __str__(self):
        return f"{self.organization} — {self.get_category_display()}: {self.get_rating_display()}"

    @property
    def color_class(self):
        return {1: 'success', 2: 'info', 3: 'warning', 4: 'orange', 5: 'danger'}.get(self.rating, 'secondary')

    @property
    def badge_style(self):
        """Inline style for the orange level which Bootstrap doesn't have natively."""
        if self.rating == 4:
            return 'background-color:#fd7e14;color:#000;'
        return ''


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


class SystemSetting(models.Model):
    """
    Global system settings stored in database.
    Singleton pattern - only one instance should exist.
    """
    # General Settings
    site_name = models.CharField(max_length=255, default='Clientst0r')
    site_url = models.URLField(max_length=500, blank=True, help_text='Base URL for email links')
    # Optional dedicated host name for the customer portal (core/portal_surface.py).
    # Empty: portal and staff pages share one host and are told apart by path.
    # Set: the portal and customer-facing links are served only on this host,
    # staff pages there are a 404, and portal links on the staff host redirect
    # here. The PORTAL_HOSTNAME environment variable, when set, overrides it.
    portal_hostname = models.CharField(
        max_length=253, blank=True, default='',
        help_text='Dedicated host name for the customer portal, e.g. portal.example.com. '
                  'Leave empty to serve the portal at /portal/ on the main host.')

    # Customer portal branding and layout (Settings → General → Customer
    # portal, core/portal_settings_views.py; applied by
    # portal/templatetags/portal_theme.py). Every default reproduces the
    # portal as it looked before these existed.
    PORTAL_LOGIN_BACKGROUNDS = [
        ('none', 'Standard (soft accent glow)'),
        ('color', 'Solid colour'),
        ('image', 'Image'),
    ]
    PORTAL_NAVIGATION_CHOICES = [
        ('top', 'Top bar'),
        ('side', 'Side navigation on wide screens'),
    ]
    PORTAL_CONTENT_WIDTHS = [
        ('standard', 'Standard'),
        ('wide', 'Wide'),
    ]
    PORTAL_DEFAULT_THEMES = [
        ('system', "Follow the visitor's system setting"),
        ('light', 'Light'),
        ('dark', 'Dark'),
    ]
    PORTAL_LOGIN_MESSAGE_MAX = 500
    portal_name = models.CharField(
        max_length=100, blank=True, default='',
        help_text='Name shown on portal pages. Blank: the custom company name, else the site name.')
    portal_logo = models.ImageField(
        upload_to='branding/portal/', blank=True, null=True,
        help_text="Portal logo, used when the customer has no logo of its own.")
    portal_accent_color = models.CharField(
        max_length=7, blank=True, default='',
        help_text="Default portal accent colour (hex). A customer's own portal colour wins.")
    portal_login_background = models.CharField(
        max_length=10, default='none', choices=PORTAL_LOGIN_BACKGROUNDS,
        help_text='Background of the portal sign-in pages.')
    portal_login_background_color = models.CharField(max_length=7, blank=True, default='')
    portal_login_background_image = models.ImageField(
        upload_to='branding/portal/backgrounds/', blank=True, null=True)
    portal_login_message = models.TextField(
        max_length=PORTAL_LOGIN_MESSAGE_MAX, blank=True, default='',
        help_text='Plain-text welcome message on the portal sign-in page.')
    portal_support_email = models.EmailField(blank=True, default='')
    portal_support_phone = models.CharField(max_length=40, blank=True, default='')
    portal_support_url = models.URLField(max_length=500, blank=True, default='')
    portal_navigation = models.CharField(
        max_length=10, default='top', choices=PORTAL_NAVIGATION_CHOICES)
    portal_content_width = models.CharField(
        max_length=10, default='standard', choices=PORTAL_CONTENT_WIDTHS)
    portal_default_theme = models.CharField(
        max_length=10, default='system', choices=PORTAL_DEFAULT_THEMES,
        help_text="Used when a signed-in user has not picked a light or dark theme, and on the sign-in pages.")

    default_timezone =models.CharField(max_length=50, default='UTC', help_text='Default timezone for new users')

    # Whitelabeling Settings
    custom_company_name = models.CharField(max_length=255, blank=True, help_text='Custom company name (replaces Clientst0r branding)')
    custom_logo = models.ImageField(upload_to='branding/', blank=True, null=True, help_text='Custom logo (recommended: 200x40px PNG with transparent background)')

    # GeoIP map backdrop (v3.17.522) — styling for the click-to-select world
    # map on the firewall + vault access-rule screens. Purely cosmetic; it never
    # affects which countries are blocked.
    GEOIP_MAP_BACKGROUND_MODES = [
        ('pattern', 'Colour pattern'),
        ('random', 'Random (a different pattern each visit)'),
        ('image', 'Uploaded image'),
    ]
    GEOIP_MAP_PATTERNS = [
        ('slate', 'Slate'),
        ('ocean', 'Ocean'),
        ('midnight', 'Midnight'),
        ('terrain', 'Terrain'),
        ('sunset', 'Sunset'),
        ('mono', 'Mono'),
    ]
    geoip_map_background_mode = models.CharField(
        max_length=20, default='pattern', choices=GEOIP_MAP_BACKGROUND_MODES,
        help_text='Backdrop behind the GeoIP world map.')
    geoip_map_background_pattern = models.CharField(
        max_length=40, default='slate', choices=GEOIP_MAP_PATTERNS,
        help_text="Which colour pattern to use when the mode is 'pattern'.")
    geoip_map_background_image = models.ImageField(
        upload_to='branding/geoip/', blank=True, null=True,
        help_text="Backdrop image used when the mode is 'image'.")
    custom_logo_height = models.PositiveIntegerField(default=30, help_text='Logo height in pixels (default: 30px)')

    # App background policy (v3.17.527) — system-wide control over the page
    # backdrop. Shaped like the GeoIP backdrop above, but with one extra mode:
    # 'user' hands the decision back to each person's own profile settings,
    # which is what happened unconditionally before this existed and stays the
    # default so upgrades change nothing.
    #
    # Any other value is enforced: the profile controls are disabled and the
    # policy wins for everyone. Users still see their controls, greyed out with
    # an explanation — hiding them entirely just moves the confusion.
    BACKGROUND_POLICIES = [
        ('user', 'User controlled — each person picks their own'),
        ('image', 'Static image — one uploaded image for everyone'),
        ('color', 'Colour or pattern — one look for everyone'),
        ('random', 'Random images — a different image each page load'),
    ]
    BACKGROUND_COLOR_STYLES = [
        ('solid', 'Solid colour'),
        ('preset', 'Preset pattern'),
    ]
    # A class attribute, not just the module-level import, so the settings
    # template can iterate it the same way as the two lists above.
    BACKGROUND_PRESET_CHOICES = BACKGROUND_PRESET_CHOICES
    # Stays 'user': the Navy Space default (v3.17.551) is a starting point
    # people can change, not a house style enforced on them. Enforcing it here
    # would grey out everybody's own background controls, which is a different
    # decision an admin should make deliberately. The starting picture is set
    # on the profile instead — see `accounts.UserProfile.background_mode`.
    background_policy = models.CharField(
        max_length=20, default='user', choices=BACKGROUND_POLICIES,
        help_text='Who decides the app background. Anything other than '
                  "'user controlled' overrides every user's own setting.")
    background_image = models.ImageField(
        upload_to='branding/backgrounds/', blank=True, null=True,
        help_text="Background image used when the policy is 'static image'.")
    background_color_style = models.CharField(
        max_length=20, default='preset', choices=BACKGROUND_COLOR_STYLES,
        help_text="Solid colour or preset pattern, when the policy is 'colour'.")
    background_color = models.CharField(
        max_length=7, default=DEFAULT_BACKGROUND_COLOR, blank=True,
        help_text='Hex colour used when the colour style is solid.')
    background_preset = models.CharField(
        max_length=40, default=DEFAULT_BACKGROUND_STARTING_PRESET, blank=True,
        choices=BACKGROUND_PRESET_CHOICES,
        help_text='Which preset pattern to use when the colour style is preset.')

    # Security Settings
    # Read through core.security_policy (env override > these > defaults).
    session_timeout_minutes = models.PositiveIntegerField(default=480, help_text='Maximum session length in minutes, counted from sign-in (default: 8 hours)')
    session_idle_timeout_minutes = models.PositiveIntegerField(default=60, help_text='Sign out after this many minutes without activity (default: 60)')
    require_2fa = models.BooleanField(default=True, help_text='Require 2FA for all users')
    password_min_length = models.PositiveIntegerField(default=12, help_text='Minimum password length')
    password_require_special = models.BooleanField(default=True, help_text='Require special characters in passwords')
    failed_login_attempts = models.PositiveIntegerField(default=5, help_text='Max failed login attempts before lockout')
    lockout_duration_minutes = models.PositiveIntegerField(default=30, help_text='Account lockout duration')

    # SMTP/Email Settings
    smtp_enabled = models.BooleanField(default=False, help_text='Enable email notifications')
    smtp_host = models.CharField(max_length=255, blank=True, help_text='SMTP server hostname')
    smtp_port = models.PositiveIntegerField(default=587, help_text='SMTP server port')
    smtp_username = models.CharField(max_length=255, blank=True, help_text='SMTP username')
    smtp_password = EncryptedTextField(blank=True, legacy='auto', help_text='SMTP password (encrypted)')
    smtp_use_tls = models.BooleanField(default=True, help_text='Use TLS for SMTP')
    smtp_use_ssl = models.BooleanField(default=False, help_text='Use SSL for SMTP')
    smtp_from_email = models.EmailField(blank=True, help_text='From email address')
    smtp_from_name = models.CharField(max_length=255, default='Clientst0r', help_text='From name')

    # Notification Settings
    notify_on_user_created = models.BooleanField(default=True, help_text='Notify admins when users are created')
    notify_on_ssl_expiry = models.BooleanField(default=True, help_text='Send SSL expiration warnings')
    notify_on_domain_expiry = models.BooleanField(default=True, help_text='Send domain expiration warnings')
    notify_on_password_expiry = models.BooleanField(default=True, help_text='Send vault password expiration warnings')
    ssl_expiry_warning_days = models.PositiveIntegerField(default=30, help_text='Days before SSL expiry to warn')
    domain_expiry_warning_days = models.PositiveIntegerField(default=60, help_text='Days before domain expiry to warn')
    password_expiry_warning_days = models.PositiveIntegerField(default=14, help_text='Days before vault password expiry to warn')

    # LDAP/Active Directory Settings
    ldap_enabled = models.BooleanField(default=False, help_text='Enable LDAP/Active Directory authentication')
    ldap_server_uri = models.CharField(max_length=500, blank=True, help_text='LDAP server URI (e.g., ldap://dc.example.com:389)')
    ldap_bind_dn = models.CharField(max_length=500, blank=True, help_text='Bind DN for LDAP queries (e.g., CN=ServiceAccount,OU=Users,DC=example,DC=com)')
    ldap_bind_password = EncryptedTextField(blank=True, legacy='auto', help_text='Password for bind DN (encrypted)')
    ldap_user_search_base = models.CharField(max_length=500, blank=True, help_text='Base DN for user searches (e.g., OU=Users,DC=example,DC=com)')
    ldap_user_search_filter = models.CharField(max_length=255, default='(sAMAccountName=%(user)s)', help_text='LDAP filter for user lookups')
    ldap_group_search_base = models.CharField(max_length=500, blank=True, help_text='Base DN for group searches (optional)')
    ldap_require_group = models.CharField(max_length=500, blank=True, help_text='Require membership in this group (DN, optional)')
    ldap_start_tls = models.BooleanField(default=True, help_text='Use StartTLS for secure connection')
    ldap_verify_cert = models.BooleanField(
        default=True,
        help_text='Verify the LDAP server TLS certificate (StartTLS / ldaps://). '
                  'Only turn off for lab servers with self-signed certificates.')
    ldap_ca_cert_file = models.CharField(
        max_length=500, blank=True, default='',
        help_text='Optional path to a CA bundle (PEM) used to verify the LDAP server certificate')
    ldap_attr_username = models.CharField(
        max_length=100, blank=True, default='sAMAccountName',
        help_text='Directory attribute used as the local username (falls back to what the user typed)')
    ldap_attr_email = models.CharField(max_length=100, blank=True, default='mail',
                                       help_text='Directory attribute mapped to email')
    ldap_attr_first_name = models.CharField(max_length=100, blank=True, default='givenName',
                                            help_text='Directory attribute mapped to first name')
    ldap_attr_last_name = models.CharField(max_length=100, blank=True, default='sn',
                                           help_text='Directory attribute mapped to last name')
    ldap_group_type = models.CharField(
        max_length=30,
        choices=[
            ('active_directory', 'Active Directory (member, nested groups)'),
            ('group_of_names', 'groupOfNames (member)'),
            ('group_of_unique_names', 'groupOfUniqueNames (uniqueMember)'),
            ('posix', 'posixGroup (memberUid)'),
        ],
        default='active_directory',
        help_text='How group membership is checked for the required / staff groups')
    ldap_staff_group = models.CharField(
        max_length=500, blank=True, default='',
        help_text='Members of this group (DN) sign in as MSP staff; everyone else as organization users')

    # Azure AD / Microsoft Entra ID Settings
    azure_ad_enabled = models.BooleanField(default=False, help_text='Enable Azure AD / Microsoft Entra ID authentication')
    azure_ad_tenant_id = models.CharField(max_length=255, blank=True, help_text='Azure AD Tenant ID (GUID)')
    azure_ad_client_id = models.CharField(max_length=255, blank=True, help_text='Application (client) ID from Azure portal')
    azure_ad_client_secret = EncryptedTextField(blank=True, legacy='auto', help_text='Client secret (encrypted)')
    azure_ad_redirect_uri = models.CharField(max_length=500, blank=True, help_text='Redirect URI configured in Azure (e.g., https://yourapp.com/auth/callback)')
    azure_ad_auto_create_users = models.BooleanField(
        default=False,
        help_text='Create an account on first Microsoft sign-in for an identity no account is '
                  'linked to. Such accounts get no client access and no staff rights. Never '
                  'used when the e-mail address belongs to an existing account.')
    azure_ad_allowed_tenant_ids = models.TextField(
        blank=True, default='',
        help_text='Extra Microsoft Entra tenant IDs (GUIDs, one per line or comma-separated) '
                  'whose users may sign in. Empty: only the configured tenant. Required when '
                  'the tenant is "common" or "organizations".')
    azure_ad_sync_groups = models.BooleanField(default=False, help_text='Sync Azure AD groups to roles')

    # Snyk Security Scanning Settings
    snyk_enabled = models.BooleanField(default=False, help_text='Enable Snyk security scanning')
    snyk_api_token = EncryptedTextField(blank=True, help_text='Snyk API token for vulnerability scanning (encrypted)')
    snyk_org_id = models.CharField(max_length=255, blank=True, help_text='Snyk organization ID (optional)')
    snyk_severity_threshold = models.CharField(
        max_length=20,
        default='high',
        choices=[
            ('critical', 'Critical'),
            ('high', 'High'),
            ('low', 'Low'),
            ('medium', 'Medium'),
        ],
        help_text='Minimum severity level to report'
    )
    snyk_scan_frequency = models.CharField(
        max_length=20,
        default='daily',
        choices=[
            ('daily', 'Daily'),
            ('hourly', 'Every Hour'),
            ('manual', 'Manual Only'),
            ('weekly', 'Weekly'),
        ],
        help_text='How often to run automatic scans'
    )
    snyk_last_scan = models.DateTimeField(null=True, blank=True, help_text='Timestamp of last Snyk scan')

    # Snyk Product Selection
    snyk_test_open_source = models.BooleanField(default=True, help_text='Scan dependencies with Snyk Open Source (snyk test)')
    snyk_test_code = models.BooleanField(default=False, help_text='Scan source code with Snyk Code (snyk code test) - Requires Snyk Code enabled in dashboard')
    snyk_test_container = models.BooleanField(default=False, help_text='Scan Docker images with Snyk Container (snyk container test)')
    snyk_test_iac = models.BooleanField(default=False, help_text='Scan IaC files with Snyk IaC (snyk iac test)')

    # Snyk CLI update check (core.snyk_cli). Written by the daily scheduled
    # task and by the "Check for Updates" button; shown on Settings -> Snyk.
    snyk_cli_installed_version = models.CharField(max_length=50, blank=True, help_text='Snyk CLI version found on this server at the last check')
    snyk_cli_latest_version = models.CharField(max_length=50, blank=True, help_text='Newest Snyk CLI release at the last check')
    snyk_cli_checked_at = models.DateTimeField(null=True, blank=True, help_text='When the Snyk CLI version was last checked')
    snyk_cli_check_error = models.TextField(blank=True, help_text='Error from the last Snyk CLI version check, if any')
    snyk_cli_notified_version = models.CharField(max_length=50, blank=True, help_text='Latest Snyk CLI version superusers were already alerted about')

    @property
    def snyk_cli_update_available(self):
        from core.snyk_cli import is_newer
        return is_newer(self.snyk_cli_latest_version, self.snyk_cli_installed_version)

    # Bug Reporting
    github_pat = EncryptedTextField(blank=True, legacy='auto', help_text='GitHub Personal Access Token for bug reporting (encrypted)')

    # SMS Provider Settings
    sms_provider = models.CharField(
        max_length=20,
        default='twilio',
        choices=[
            ('twilio', 'Twilio'),
            ('plivo', 'Plivo'),
            ('sinch', 'Sinch'),
            ('vonage', 'Vonage/Nexmo'),
            ('aws_sns', 'AWS SNS'),
            ('telnyx', 'Telnyx'),
        ],
        help_text='SMS provider for sending navigation links and notifications'
    )
    sms_enabled = models.BooleanField(default=False, help_text='Enable SMS functionality')
    sms_account_sid = models.CharField(max_length=255, blank=True, help_text='SMS provider account SID/API key')
    sms_auth_token = EncryptedTextField(blank=True, legacy='auto', help_text='SMS provider auth token (encrypted)')
    sms_from_number = models.CharField(max_length=20, blank=True, help_text='From phone number (E.164 format, e.g., +15551234567)')

    # Feature Toggles
    monitoring_enabled = models.BooleanField(default=True, help_text='Enable Monitoring feature (Website & Service Monitoring)')
    global_kb_enabled = models.BooleanField(default=True, help_text='Enable Global Knowledge Base (Staff-only shared KB)')
    workflows_enabled = models.BooleanField(default=True, help_text='Enable Workflows & Automation feature')
    locations_map_enabled = models.BooleanField(default=True, help_text='Enable location maps and geocoding features')
    secure_notes_enabled = models.BooleanField(default=True, help_text='Enable secure ephemeral notes feature')
    reports_enabled = models.BooleanField(default=True, help_text='Enable Reports & Analytics feature')
    webhooks_enabled = models.BooleanField(default=True, help_text='Enable Webhooks for event notifications')
    vehicles_enabled = models.BooleanField(default=True, help_text='Enable service vehicle fleet management features')
    inventory_enabled = models.BooleanField(default=True, help_text='Enable Inventory management')
    scheduling_enabled = models.BooleanField(default=True, help_text='Enable Scheduling and Task Management')
    # On for a new install. Migration core 0125 changed these three defaults
    # from off; existing rows keep the value they had.
    psa_enabled = models.BooleanField(default=True, help_text='Enable native PSA / Service Desk feature')
    crm_enabled = models.BooleanField(default=True, help_text='Enable CRM / sales pipeline (leads, opportunities, campaigns, commissions)')
    pulse_enabled = models.BooleanField(default=True, help_text='Enable pulse checks: periodic service-feedback surveys sent to people at client organizations')
    # Module switches added in migration core 0125 for modules that used to
    # be always available: on by default, so an upgrade changes nothing.
    # core/feature_gates.py enforces them (routes 404, menus hide, jobs skip).
    projects_enabled = models.BooleanField(default=True, help_text='Projects, project templates and project tasks (PSA)')
    quotes_enabled = models.BooleanField(default=True, help_text='Quotes: drafting, sending and accepting (PSA)')
    change_management_enabled = models.BooleanField(default=True, help_text='Change requests, problems and releases (PSA)')
    procurement_enabled = models.BooleanField(default=True, help_text='Requisitions, purchase orders, back-orders and vendors (PSA)')
    security_alerts_enabled = models.BooleanField(default=True, help_text='Security alerts, incidents, SIEM endpoints and weekly digests')
    client_health_enabled = models.BooleanField(default=True, help_text='Client health scores')
    contracts_enabled = models.BooleanField(default=True, help_text='Contract documents: drafting, templates, clauses and signing')
    licensing_enabled = models.BooleanField(default=True, help_text='Software licensing: subscriptions, renewals and license sync')
    status_pages_enabled = models.BooleanField(default=True, help_text='Status pages (public and customer portal)')
    netconfig_enabled = models.BooleanField(default=True, help_text='Network device configuration backups')
    backup_monitoring_enabled = models.BooleanField(default=True, help_text='Customer backup monitoring, alerts and restore tests')
    mdm_enabled = models.BooleanField(default=True, help_text='Device management (MDM) integrations: managed-device inventory and compliance')
    field_ops_enabled = models.BooleanField(default=True, help_text='Field operations: timeclock, location sharing and geo-aware dispatch')
    onboarding_enabled = models.BooleanField(default=True, help_text='Customer onboarding wizard')
    # 21.1 offline pages and offline queues (core/offline_pages.py,
    # Settings -> Offline access). Off on new installs and on upgrade: saved
    # ticket copies and queued drafts on a device are an explicit choice.
    OFFLINE_MODES = [
        ('off', 'Off - nothing is kept on devices'),
        ('all', "On for technicians' browsers"),
        ('managed', 'On only for browsers an administrator approved (managed devices)'),
    ]
    offline_mode = models.CharField(
        max_length=10, choices=OFFLINE_MODES, default='off',
        help_text='Saved pages and the offline queue for MSP technicians.')
    offline_retention_hours = models.PositiveSmallIntegerField(
        default=24,
        help_text='Hours a saved page or queued draft is kept on a device before it is deleted '
                  '(and refused by the server). 1 to 72.')
    diagrams_enabled = models.BooleanField(default=True, help_text='Diagrams in documentation (drawings and floor plans)')
    readiness_enabled = models.BooleanField(default=True, help_text='Documentation readiness checks')
    # Phase 118: a new module, off by default (owner rule). Not one of the
    # always-on MODULE_SWITCHES: Settings -> Modules -> Optional modules
    # switches it; threat_exposure.access reads it.
    threat_exposure_enabled = models.BooleanField(
        default=False, help_text='Threat & Exposure Assessment (off by default; turning it off keeps the data)')
    psa_csat_enabled = models.BooleanField(
        default=False,
        help_text='Email a 1-5 star CSAT survey link to the requester when '
                  'a ticket is resolved/closed. Off by default — enable '
                  'after vetting your post-close email content.',
    )
    # Phase 12 feature toggles (v3.17.243). All default off so existing
    # installs don't suddenly expose new portal endpoints — admins flip
    # them on after they've been deliberate about each.
    psa_portal_announcements_enabled = models.BooleanField(
        default=False,
        help_text='Render portal announcements on the customer portal home '
                  'and expose the dismiss endpoint.',
    )
    # Roadmap 78.6: customers see their own health summary in the portal
    # (technical, security, backup and service delivery only). Off by default.
    portal_health_enabled = models.BooleanField(
        default=False,
        help_text='Show customers their health summary in the portal (needs Customer health on).',
    )
    psa_portal_voting_enabled = models.BooleanField(
        default=False,
        help_text='Let portal users "I\'m affected too" vote on tickets they '
                  'can see.',
    )
    psa_portal_escalation_enabled = models.BooleanField(
        default=False,
        help_text='Let portal users escalate one of their tickets directly '
                  '(stamps escalated_at/by/reason + posts a public comment).',
    )
    psa_portal_customer_approvals_enabled = models.BooleanField(
        default=False,
        help_text='Show pending PSAApproval rows flagged is_client_approval '
                  'to portal users + accept their decisions.',
    )
    # Ticket closeout: when on, a ticket can't move to a resolved/closed
    # status until at least one finished time entry is logged on it.
    psa_closeout_require_time = models.BooleanField(
        default=False,
        help_text='Refuse to resolve/close a PSA ticket that has no time '
                  'logged against it.',
    )
    # Phase 20 v2 (v3.17.259) — financial approval thresholds. When set,
    # a post-save signal auto-flags `Invoice.requires_approval=True` for
    # any invoice that crosses either threshold. 0 = disabled.
    invoice_approval_threshold_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Auto-flag invoices for manager approval when total >= '
                  'this dollar amount. 0 = disabled.',
    )
    invoice_approval_overage_pct = models.PositiveIntegerField(
        default=0,
        help_text='Auto-flag invoices when their source contract is at >= '
                  'this consumed-percent. 0 = disabled.',
    )
    # Phase 20 v5 (v3.17.273) — conditional approval routing on Quote.
    quote_approval_threshold_total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Auto-create a PSAApproval chain when a Quote\'s total '
                  '>= this dollar amount. 0 = disabled.',
    )
    # E-signature rule (psa.contract_terms): contracts that are not
    # month-to-month, and every quote, need the customer's e-signature before
    # activation / conversion / billing. Month-to-month is exempt by default.
    contracts_esign_exempt_month_to_month = models.BooleanField(
        default=True,
        help_text='Month-to-month contracts can be activated and billed without a customer e-signature. '
                  'Off: every contract needs one.',
    )

    # Phase 15 v7 (v3.17.294) — late fee automation. When both knobs
    # are non-zero, the `psa_apply_late_fees` cron applies a fee Charge
    # to every overdue invoice once per overdue period.
    late_fee_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='Late fee percent of overdue balance (e.g. 1.5 = 1.5%%). '
                  '0 = disabled.',
    )
    late_fee_min_days_overdue = models.PositiveIntegerField(
        default=15,
        help_text='Days past due_date before a late fee is applied.',
    )
    # Phase 102.12 / 102.16: the "review before posting" thresholds
    # (psa.billing.integrity). Reminders only: nothing is blocked by them.
    billing_stale_count_days = models.PositiveIntegerField(
        default=7,
        help_text='A device or seat count read longer ago than this many days is flagged as stale before billing.',
    )
    billing_unusual_change_pct = models.PositiveIntegerField(
        default=25,
        help_text='An agreement invoice whose total changed by this percent or more against the previous '
                  'invoice is flagged for review. 0 turns it off.',
    )

    # Phase 15 v11 (v3.17.299) — invoice automation: auto-push
    # contract-generated invoices to the configured AccountingConnection
    # the moment they're created. Off by default so installs that
    # want to review drafts first aren't surprised.
    psa_auto_push_recurring_invoices = models.BooleanField(
        default=False,
        help_text='When True, the recurring-invoice cron also pushes each '
                  'newly-generated draft Invoice to the org\'s configured '
                  'sync-enabled AccountingConnection. Off by default.',
    )

    # Billing defaults — used by the quote and invoice forms when the
    # specific row doesn't override.
    psa_default_tax_rate = models.DecimalField(
        max_digits=5, decimal_places=4, default=0,
        help_text='Default tax rate for new quotes / invoices (e.g. 0.0875 for 8.75%). Each quote/invoice can still override.',
    )
    psa_default_currency = models.CharField(
        max_length=8, default='USD',
        help_text='Default currency for new invoices (ISO 4217 code).',
    )
    # Phase 102.5: how invoices are laid out unless the customer, contract or
    # invoice says otherwise, and the text printed at the foot of every
    # invoice (payment instructions, thanks, registration numbers).
    invoice_presentation = models.CharField(
        max_length=20, default='itemized',
        choices=[('itemized', 'Itemized'), ('by_ticket', 'Grouped by ticket'),
                 ('monthly', 'Monthly summary'), ('service_report', 'Summary + service report')],
        help_text='Default invoice layout.')
    invoice_footer_text = models.TextField(
        blank=True, default='', help_text='Printed at the foot of invoices (payment instructions, etc.). Plain text.')

    # PSA AI Assist (Workstream 10) — admin-controlled at top level
    # API keys / provider / model selection live on the existing
    # /core/settings/ai/ page which writes to .env (ANTHROPIC_API_KEY,
    # CLAUDE_MODEL). The fields here are PSA-behavior-specific only.
    psa_ai_enabled = models.BooleanField(default=False, help_text='Enable AI Suggested Replies + Suggested Actions on PSA tickets (off by default)')
    psa_ai_min_confidence = models.DecimalField(max_digits=4, decimal_places=2, default=0.75, help_text='Suggestions below this confidence (0–1) are shown collapsed and cannot be one-click approved.')
    psa_ai_suggestion_ttl_minutes = models.PositiveIntegerField(default=60, help_text='Suggestions older than this auto-expire (cannot be applied).')
    psa_ai_daily_token_limit = models.PositiveIntegerField(default=200000, help_text='Per-organization daily token budget. AI generation stops for the day at this limit.')
    psa_ai_per_user_daily_limit = models.PositiveIntegerField(default=50000, help_text='Per-user daily token cap (anti-abuse — one user cannot drain the org pool).')
    psa_ai_per_user_rate_per_min = models.PositiveIntegerField(default=10, help_text='Max AI generations per user per minute (anti-abuse).')
    psa_ai_max_output_tokens = models.PositiveIntegerField(default=2000, help_text='Hard cap on a single AI response — prevents runaway costs / over-long replies.')
    psa_ai_voice = models.TextField(blank=True, default='Professional, concise, confident.', help_text='Free-form sentence injected into the system prompt — sets the MSP voice/tone.')
    psa_ai_blocked_subject_keywords = models.TextField(blank=True, help_text='Newline-separated; suggestions are skipped when the ticket subject matches any of these (case-insensitive substring match).')

    # Asset Health Features
    asset_age_warnings_enabled = models.BooleanField(default=False, help_text='Show warnings when assets approach or exceed their age threshold')
    asset_age_warning_years = models.PositiveIntegerField(default=3, help_text='Age (years) at which to show a yellow warning for assets without a lifespan set')
    asset_age_critical_years = models.PositiveIntegerField(default=5, help_text='Age (years) at which to show a red critical warning for assets without a lifespan set')
    firmware_checks_enabled = models.BooleanField(default=False, help_text='Enable automatic firmware update checks for network devices (Ubiquiti, TP-Link, Grandstream, etc.)')
    warranty_checks_enabled = models.BooleanField(default=False, help_text='Enable warranty expiry lookups for PCs and servers via vendor APIs (Dell, HP, Lenovo)')
    dell_api_key = EncryptedTextField(blank=True, help_text='Dell TechDirect API key for warranty lookups (encrypted)')
    hp_client_id = models.CharField(max_length=255, blank=True, help_text='HP API client ID for warranty lookups')
    hp_client_secret = EncryptedTextField(blank=True, help_text='HP API client secret for warranty lookups (encrypted)')
    lenovo_client_id = models.CharField(max_length=255, blank=True, help_text='Lenovo warranty API client ID')
    lenovo_client_secret = EncryptedTextField(blank=True, help_text='Lenovo warranty API client secret (encrypted)')

    # UI/UX Settings
    stay_on_page_after_org_switch = models.BooleanField(default=True, help_text='Stay on current page when switching organizations instead of redirecting to dashboard')

    # Map Settings (Issue #57)
    map_default_zoom = models.PositiveIntegerField(default=4, help_text='Default zoom level for dashboard maps (1-18)')
    map_dragging_enabled = models.BooleanField(default=True, help_text='Enable map dragging by default (can be toggled per-map)')
    global_locations_map_enabled = models.BooleanField(default=True, help_text='Enable global locations map for superusers and staff')

    # Latest release the update check saw (v3.17.649). Kept here rather than
    # in the cache: the cache is per process, and the navbar's "update
    # available" badge must see what the scheduler's check found.
    latest_release_version = models.CharField(max_length=32, blank=True, default='')
    latest_release_checked_at = models.DateTimeField(null=True, blank=True)
    # Newest release with security fixes (a "### Security" section in its
    # notes) the check saw (v3.17.682); the badge turns red while it is newer
    # than the running version.
    latest_security_release_version = models.CharField(max_length=32, blank=True, default='')

    # Release channel (core/upgrade/channels.py). Stable installs signed,
    # published releases only; Preview also offers unreleased commits on main.
    UPDATE_CHANNEL_CHOICES = [
        ('stable', 'Official release: latest signed published release'),
        ('preview', 'Preview / testing: newest commit on main (unreleased)'),
    ]
    update_channel = models.CharField(max_length=10, choices=UPDATE_CHANNEL_CHOICES, default='stable')

    # Pre-upgrade backup retention (core/upgrade/retention.py, v3.17.667).
    # Blank keep: UPGRADE_BACKUPS_KEEP from the environment (default 5).
    upgrade_backups_keep = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text='Verified pre-upgrade backups to keep (at least 1). Blank: UPGRADE_BACKUPS_KEEP, default 5.')
    upgrade_backups_max_age_days = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Also remove verified pre-upgrade backups older than this many days (the newest '
                  'is always kept). Blank: no age limit.')

    # Upgrade rehearsal (core/upgrade/rehearsal.py, 51.153): rehearse the
    # recommended update's migrations on a copy of the database as soon as
    # the scheduled update check finds it. Off by default.
    upgrade_auto_rehearse = models.BooleanField(
        default=False,
        help_text='Rehearse the migrations of a newly found update on a copy of the database '
                  '(Settings -> Updates shows the expected downtime).')

    # First-install Setup Assistant (Phase 96.2, core/setup_assistant.py).
    # A settings row created on a fresh install starts 'offered'; migration
    # core 0126 gives every row that already existed 'not_offered', so an
    # upgraded install is never sent to the assistant. The automatic offer
    # also re-checks that the install still looks new (setup_assistant.looks_fresh).
    SETUP_NOT_OFFERED = 'not_offered'
    SETUP_OFFERED = 'offered'
    SETUP_IN_PROGRESS = 'in_progress'
    SETUP_COMPLETED = 'completed'
    SETUP_DISMISSED = 'dismissed'
    SETUP_ASSISTANT_STATES = [
        (SETUP_NOT_OFFERED, 'Not offered automatically'),
        (SETUP_OFFERED, 'Offered (new install)'),
        (SETUP_IN_PROGRESS, 'In progress'),
        (SETUP_COMPLETED, 'Completed'),
        (SETUP_DISMISSED, 'Dismissed ("Later")'),
    ]
    setup_assistant_state = models.CharField(
        max_length=12, choices=SETUP_ASSISTANT_STATES, default=SETUP_OFFERED,
        help_text='First-install Setup Assistant. Only "offered" and "in progress" are offered '
                  'automatically after sign-in.')
    setup_assistant_completed_at = models.DateTimeField(null=True, blank=True)
    setup_assistant_completed_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    # Metadata
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='system_settings_updates')

    class Meta:
        db_table = 'system_settings'
        verbose_name = 'System Setting'
        verbose_name_plural = 'System Settings'

    def __str__(self):
        return f"System Settings (Updated: {self.updated_at})"

    @classmethod
    def get_settings(cls):
        """Get or create the singleton settings instance."""
        settings, created = cls.objects.get_or_create(pk=1)
        return settings

    @classmethod
    def get_settings_for_request(cls):
        """get_settings() read once per request (accounts.authz_cache's
        request memo), for the code every page runs: the context processors
        and the navigation. Each caller gets its own copy, so changing one
        never shows in another; a save drops the memo (accounts.signals), so
        the rest of the request reads the new row. Outside a request this is
        get_settings()."""
        import copy

        from accounts import authz_cache
        return copy.copy(authz_cache.memo(('system_settings',), cls.get_settings))

    @classmethod
    def forget_request_copy(cls):
        """After SystemSetting.objects.filter(...).update(...): the rest of
        this request reads the row again (get_settings_for_request)."""
        from accounts import authz_cache
        authz_cache.forget(('system_settings',))

    def save(self, *args, **kwargs):
        """Enforce singleton pattern."""
        self.pk = 1
        super().save(*args, **kwargs)

    # The secret fields above are EncryptedTextField: the attribute already
    # holds the plaintext. These accessors remain for existing callers.
    def get_smtp_password_decrypted(self):
        """SMTP password (plaintext)."""
        return self.smtp_password or ''

    def get_ldap_bind_password_decrypted(self):
        """LDAP bind password (plaintext)."""
        return self.ldap_bind_password or ''

    def get_azure_ad_client_secret_decrypted(self):
        """Azure AD client secret (plaintext)."""
        return self.azure_ad_client_secret or ''

    def delete(self, *args, **kwargs):
        """Prevent deletion of settings."""
        pass


class ScheduledTask(models.Model):
    """
    Database-driven task scheduler.
    Defines recurring tasks with their schedules.
    """
    TASK_TYPES = [
        ('asset_age_check', 'Asset Age Warning Check'),
        ('cleanup_stuck_scans', 'Cleanup Stuck Security Scans'),
        ('domain_expiry_check', 'Domain Expiry Check'),
        ('equipment_catalog_update', 'Equipment Catalog Update'),
        ('firmware_check', 'Firmware Update Check'),
        ('password_breach_scan', 'Password Breach Scanning'),
        ('python_dep_scan', 'Python Dependency Vulnerability Scan'),
        ('system_warnings_digest', 'System Warnings Digest Email'),
        ('vault_password_expiry', 'Vault Password Expiry Notifications'),
        # Phase 40.1 (v3.17.538). Trims the website check history that uptime
        # percentages are computed from — the highest-volume table in the app.
        ('prune_monitor_checks', 'Prune Website and WAN Check History'),
        # Phase 34.2 (v3.17.545). Collects device configs over SSH; the
        # per-device cadence lives on the target, so running this hourly is
        # fine and each device is still only polled as often as configured.
        ('network_config_backup', 'Network Device Config Backup'),
        ('psa_sync', 'PSA Synchronization'),
        # Phase 44.3 (v3.17.531). A systemd timer is also shipped; this
        # entry is for installs that run the in-app scheduler instead.
        ('accounting_sync', 'Accounting Sync (QuickBooks Online / Xero)'),
        ('rmm_sync', 'RMM Synchronization'),
        ('scheduling_alerts', 'Scheduled Task Alerts'),
        ('security_scan', 'Automated Security Scan'),
        ('ssl_expiry_check', 'SSL Certificate Expiry Check'),
        ('update_check', 'System Update Check'),
        ('warranty_check', 'Warranty Expiry Check'),
        ('website_monitoring', 'Website Monitoring Checks'),
        # v3.17.599: periodic management commands that were scheduled only by
        # a crontab the update script installed (or by nothing at all). Each
        # one is dispatched by name through run_scheduler.COMMAND_TASKS, so
        # every install type — native, Docker, updated — runs them from this
        # one scheduler with no crontab.
        ('psa_generate_recurring_invoices', 'PSA Recurring Invoices (current period only)'),
        ('psa_advance_subscription_lifecycle', 'PSA Contract Lifecycle (resume / cancel / expire)'),
        ('psa_auto_renew_contracts', 'PSA Contract Auto-Renewal'),
        ('psa_sla_workflow_tick', 'PSA SLA Workflow Tick'),
        ('psa_escalate_idle_approvals', 'PSA Idle Approval Escalation'),
        ('psa_run_recurring_purchases', 'PSA Recurring Purchase Requisitions'),
        ('psa_generate_workflow_suggestions', 'PSA Workflow Suggestions (optional AI)'),
        ('psa_run_recurring_tickets', 'PSA Recurring Tickets'),
        ('psa_poll_email', 'PSA Email-to-Ticket Polling'),
        ('psa_send_outbound', 'PSA Outbound Email Retry Worker'),
        ('psa_auto_replenish_suggestions', 'Stock Minimum Scan'),
        ('psa_apply_late_fees', 'PSA Late Fees'),
        ('kb_review_reminders', 'KB Review Reminders'),
        ('auto_document_field_visits', 'Field Visit Auto-Documentation (GPS)'),
        ('prune_technician_locations', 'Prune Technician Location History'),
        ('sync_distributors', 'Distributor Health Probe'),
        ('run_scheduled_reports', 'Scheduled Reports'),
        ('poll_security_alerts', 'Security Alert Polling'),
        ('poll_backup_monitoring', 'Backup Monitoring Poll + Alerts'),
        ('mdm_sync', 'Device Management (MDM) Sync + Compliance Alerts'),
        ('check_incident_sla_breaches', 'Security Incident SLA Breach Check'),
        ('recompute_exposure_scores', 'Security Exposure Score Recompute'),
        ('assets_warranty_alerts', 'Asset Warranty Expiry Emails'),
        ('assets_capture_baselines', 'Asset Configuration Baselines'),
        ('assets_generate_remediation_suggestions', 'Asset Remediation Suggestions (optional AI)'),
        ('send_compliance_recertifications', 'Compliance Recertification Reminders'),
        ('sync_network_assets', 'Network Device Asset Sync'),
        ('update_geoip_db', 'GeoIP Country Database Refresh'),
        ('check_wans', 'WAN Connection Checks'),
        ('sync_licenses', 'Software License Sync (Microsoft 365 / Pax8)'),
        ('licensing_alerts', 'Software License Renewal and Utilization Alerts'),
        # v3.17.648: recovers missed rem0te callbacks for ticket analysis jobs
        # and expires stale ones (OPTIONAL AI; nothing to do when unused).
        ('poll_analysis_jobs', 'Ticket AI Analysis Job Recovery (optional AI)'),
        ('run_migration_rehearsals', 'IT Glue / Hudu Migration Rehearsal Worker'),
        # Phase 9.4: weekly digest of unresolved security alerts to opted-in
        # customer contacts; Phase 12: erase secure ticket replies past retention.
        ('send_security_digests', 'Security Alert Weekly Digest (customer contacts)'),
        ('psa_purge_secure_replies', 'Erase Expired Secure Ticket Replies'),
        ('agreement_reminders', 'Agreement Signature Reminders'),
        ('kb_link_check', 'KB Dead Link Check'),
        ('ldap_group_sync', 'LDAP Group Mapping Sync'),
        # Office documents: remove unaccepted editor saves past retention and
        # expired diagnostics files; close sessions nobody closed.
        ('office_purge_quarantine', 'Purge Office Quarantine'),
        # Managed Local ONLYOFFICE: advances the queued lifecycle operation
        # (drain, server operation, verification). Nothing to do when unused.
        ('office_managed_operations', 'Managed ONLYOFFICE Operations'),
        ('upgrade_backup_prune', 'Pre-upgrade Backup Cleanup'),
        ('snyk_cli_update_check', 'Snyk CLI Update Check'),
        # Contract documents: e-mail / finalization jobs, and hourly upkeep.
        ('contracts_jobs', 'Contract Jobs'),
        ('contracts_maintenance', 'Contract Reminders and Expirations'),
        # Edit in Microsoft 365: reminders and cleanup of idle sessions.
        ('m365_edit_sessions', 'Microsoft 365 Edit Sessions'),
        # Pulse checks: monthly / quarterly service-feedback sends.
        ('pulse_send_due', 'Pulse Check Scheduled Sends'),
        # Payments: charge due invoices against authorized default methods.
        ('run_autopay', 'Invoice Autopay (payment providers)'),
        # Agit8or Connect: signed event delivery queue and key rotation.
        # Both do nothing unless AGIT8OR_CONNECT_ENABLED and a connection exists.
        ('connect_deliver_events', 'Connected Applications: Event Delivery'),
        ('connect_rotate_keys', 'Connected Applications: Key Rotation'),
        # Health checks, automatic reconnection with backoff, ordered event
        # queue drain (Quick Connect increment D). Does nothing unless Connect is on.
        ('connect_monitor', 'Connected Applications: Health Monitor'),
        # Customer health score: nightly snapshot per client.
        ('compute_health_scores', 'Customer Health Score Snapshots'),
        # Pricing Advisor: nightly profitability facts and detectors (never changes prices).
        ('run_advisor', 'Pricing Advisor (profitability findings)'),
        # API Access Control: undo changes whose rollback window ended, prune old
        # refusals and expired webhook replay records (v3.17.717).
        ('api_access_tick', 'API Access Control Maintenance'),
        ('events_tick', 'Shared Event Layer Ingestion'),
        ('audit_chain', 'Audit Log Seal and Tamper Check'),
        ('psa_ticket_reminders', 'PSA Ticket Reminders'),
        ('vehicles_service_alerts', 'Vehicle Service Alerts'),
        # Phase 94.3 / SR-17: encrypted backups of this install to another
        # host, plus weekly restore verification. Does nothing until a
        # destination and backup key are set up in Settings -> Off-host Backups.
        ('offhost_backup', 'Off-host Backup and Restore Verification'),
        ('send_email_digests', 'Notification E-mail Digests'),
        # Phase 115.6 (OPTIONAL AI): queued automatic internal AI notes and
        # retention of unreviewed AI outputs. Idle unless AI and the switch are on.
        ('si_resolution_tick', 'Service Intelligence: Automatic AI Notes and Retention'),
        # Customer 360 (116.9): public DNS / RDAP / certificate discovery of the
        # domains a customer's register opts in, plus domain findings e-mails.
        ('customer360_domain_discovery', 'Customer Domain Discovery and Findings'),
        # Phase 116.22: tickets for missing critical documentation (opt-in per standard).
        ('readiness_missing_doc_tickets', 'Missing Documentation Tickets'),
        # Phase 71.6 / 71.8: the accounting outbox (updates, voids, credit
        # memos, gateway payments and refunds, webhook refreshes).
        ('accounting_queue', 'Accounting Sync Queue (QuickBooks Online / Xero)'),
        # Phase 36.3: recurring over- / under-servicing alerts on agreements.
        ('agreement_usage_alerts', 'Agreement Over- / Under-servicing Alerts'),
        ('identity_tick', 'Access Reviews and Break-glass Alerts'),
        # Uploaded import files and staged migration attachments past
        # retention (imports.retention); imported records stay.
        ('import_staging_cleanup', 'Import Staging File Cleanup'),
        # Phase 118.16: Threat & Exposure score recalculation (threat_exposure.jobs).
        # Does nothing while the module or "Automated scoring" is off.
        ('threat_exposure_recalc', 'Threat & Exposure: Recalculate Changed Customers'),
        ('threat_exposure_recalc_all', 'Threat & Exposure: Daily Recalculation'),
        # Phase 118.17 / 118.18: Threat & Exposure findings and snapshots. Both do
        # nothing while the module (off by default) or their switch is off.
        ('threat_exposure_findings', 'Threat & Exposure: Automated Findings'),
        ('threat_exposure_snapshots', 'Threat & Exposure: Scheduled Snapshots and Retention'),
        ('threat_exposure_ai_adjust', 'Threat & Exposure: AI Score Adjustments (optional AI)'),
        # Phase 118.22: risk decision expiry, expiry and review reminders, assessment expiry.
        ('threat_exposure_maintenance', 'Threat & Exposure: Risk Decision Expiry and Reminders'),
        # Phase 118.24: stored integration data into observations and conflicts (idle while the
        # module or the "Integration adapters" switch is off).
        ('threat_exposure_adapters', 'Threat & Exposure: Integration Adapters'),
        ('threat_exposure_intel', 'Threat & Exposure: Threat Intelligence Correlation'),
        # Phase 119 (119.2): threat intelligence tasks (threat_exposure.jobs.TI_TASKS). Seeded
        # disabled; each is idle while the module, "Threat intelligence" or its switch is off.
        ('ti_feeds_vuln', 'Threat Intelligence: Vulnerability Feeds'),
        ('ti_feeds_news', 'Threat Intelligence: Security Newsfeeds'),
        ('ti_inventory', 'Threat Intelligence: Technology Inventory'),
        ('ti_correlate', 'Threat Intelligence: Customer Impact Correlation'),
        ('ti_reconcile', 'Threat Intelligence: Daily Reconciliation'),
        ('ti_connectors', 'Threat Intelligence: Generic Connectors'),
        ('ti_alerts', 'Threat Intelligence: Alert Rules'),
        ('ti_briefings', 'Threat Intelligence: Watchlist Briefings'),
        ('ti_retention', 'Threat Intelligence: Retention'),
        # 151.12: expire vault approvals, access grants and checkouts.
        ('vault_grant_sweep', 'Vault Approval, Grant and Checkout Expiry'),
        # Roadmap 151.10: advances vault key rotation / re-encryption jobs that an
        # administrator started (vault.crypto.jobs). Does nothing when none is running.
        ('vault_rotation_tick', 'Vault Key Rotation Jobs'),
        # 151.13: suspicious vault access detection counters older than a day.
        ('vault_detection_prune', 'Vault Detection Counter Cleanup'),
        # 51.98: stored outbound webhook events (vault) delivered with retries.
        ('webhook_outbox', 'Webhook Outbox Delivery (vault events)'),
    ]

    task_type = models.CharField(max_length=50, choices=TASK_TYPES, unique=True)
    description = models.TextField(blank=True)

    # Schedule configuration
    enabled = models.BooleanField(default=True, help_text='Enable/disable this scheduled task')
    interval_minutes = models.PositiveIntegerField(
        default=5,
        help_text='How often to run this task (in minutes)'
    )

    # Execution tracking
    # Set when a run *starts*, not when it finishes — the stale-run reaper in
    # should_run() measures the age of the claim from it.
    last_run_at = models.DateTimeField(null=True, blank=True, help_text='When the last run started')
    next_run_at = models.DateTimeField(null=True, blank=True, help_text='Next scheduled execution time')
    last_status = models.CharField(
        max_length=20,
        choices=[
            ('failed', 'Failed'),
            ('pending', 'Pending'),
            ('running', 'Running'),
            ('success', 'Success'),
        ],
        default='pending'
    )
    last_error = models.TextField(blank=True, help_text='Last error message if failed')
    run_count = models.PositiveIntegerField(default=0, help_text='Total number of executions')

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'scheduled_tasks'
        ordering = ['task_type']

    # A run still flagged 'running' this long after it started is treated as
    # abandoned and may be re-claimed. Comfortably above the slowest shipped
    # task: the security scan's own stuck-scan cleanup gives Snyk 2 hours.
    STALE_RUN_MINUTES = 360

    def __str__(self):
        return f"{self.get_task_type_display()} (every {self.interval_minutes} min)"

    def is_stale_run(self):
        """True when this task is flagged 'running' but nothing is running it.

        Only a live scheduler process sets that flag, and it clears it in the
        same `handle()` call — so the flag can outlive the work in exactly one
        situation: the process died before it could clear it. A reboot, an OOM
        kill, `systemctl stop` mid-run, a deploy that restarts the box while the
        nightly breach scan is halfway through the vault.

        Nothing else clears the flag. There is no reaper elsewhere, and the
        Settings > Scheduler page offers no reset, so before this check a single
        badly-timed reboot took a task off the schedule permanently and
        silently — the row just sat at 'running' with its next_run_at receding
        into the past, and the only recovery was editing the database by hand.
        """
        if self.last_status != 'running':
            return False
        if not self.last_run_at:
            # Flagged running with no start time recorded: nothing can be
            # measured, and no live run can be in this state.
            return True
        from django.utils import timezone
        from datetime import timedelta
        return timezone.now() - self.last_run_at >= timedelta(minutes=self.STALE_RUN_MINUTES)

    def should_run(self):
        """Check if this task should run now based on schedule."""
        if not self.enabled:
            return False

        if self.last_status == 'running':
            # Don't overlap a live run. A dead one is a different matter: the
            # work it claimed never happened, so the task is due now regardless
            # of what next_run_at says (which, for a run interrupted on its
            # first execution, is still None).
            return self.is_stale_run()

        from django.utils import timezone
        now = timezone.now()

        # Never run: due now, unless a first run was deliberately put in the
        # future. Rows seeded by get_or_create_defaults() get a first run one
        # interval out, so a newly shipped task appears on Settings > Scheduler
        # (where it can be switched off) before it does anything.
        if not self.last_run_at:
            return self.next_run_at is None or now >= self.next_run_at

        # Check if next_run_at is in the past
        if self.next_run_at and now >= self.next_run_at:
            return True

        return False

    def claim(self):
        """Take the run lock, returning True only if this process won it.

        A conditional UPDATE rather than a read-then-write, because the timer
        fires every minute and plenty of tasks run longer than that: two
        scheduler processes can hold the same row, both having decided it is
        due. The database settles it — the second UPDATE re-evaluates its WHERE
        against the first one's committed write, matches nothing, and reports 0
        rows, so that process skips the task instead of running it twice.

        The same WHERE is what lets a stale claim be taken over: a 'running' row
        older than STALE_RUN_MINUTES is as claimable as an idle one.
        """
        from django.utils import timezone
        from datetime import timedelta

        now = timezone.now()
        stale_before = now - timedelta(minutes=self.STALE_RUN_MINUTES)
        claimable = (
            ~models.Q(last_status='running')
            | models.Q(last_status='running', last_run_at__isnull=True)
            | models.Q(last_status='running', last_run_at__lt=stale_before)
        )
        won = type(self).objects.filter(pk=self.pk, enabled=True).filter(claimable).update(
            last_status='running', last_run_at=now,
        )
        if won:
            self.last_status = 'running'
            self.last_run_at = now
        return bool(won)

    def calculate_next_run(self):
        """Calculate the next run time based on interval."""
        from django.utils import timezone
        from datetime import timedelta

        now = timezone.now()
        if self.last_run_at:
            self.next_run_at = self.last_run_at + timedelta(minutes=self.interval_minutes)
        else:
            self.next_run_at = now + timedelta(minutes=self.interval_minutes)

    def mark_completed(self, error=None):
        """Mark task as completed (success or failed)."""

        if error:
            self.last_status = 'failed'
            self.last_error = str(error)
        else:
            self.last_status = 'success'
            self.last_error = ''

        self.run_count += 1
        self.calculate_next_run()
        self.save(update_fields=['last_status', 'last_error', 'run_count', 'next_run_at'])

    @classmethod
    def get_or_create_defaults(cls):
        """Create default scheduled tasks if they don't exist."""
        defaults = [
            {
                'task_type': 'website_monitoring',
                'description': 'Check website monitor statuses and SSL certificates',
                'interval_minutes': 5,
                'enabled': True,
            },
            {
                'task_type': 'psa_sync',
                'description': 'Synchronize data from PSA integrations',
                'interval_minutes': 60,
                'enabled': False,
            },
            {
                # v3.17.533: appears on Settings > Scheduler with an enable
                # toggle, so an operator can turn the accounting sync on without
                # touching systemd. The shipped timer unit is the alternative,
                # not a prerequisite — both run the same command.
                'task_type': 'accounting_sync',
                'description': 'Two-way sync with QuickBooks Online / Xero '
                               '(customers, payments, invoice state)',
                'interval_minutes': 60,
                'enabled': False,
            },
            {
                'task_type': 'password_breach_scan',
                'description': 'Check all passwords against HaveIBeenPwned breach database',
                'interval_minutes': 1440,  # Once per day (24 hours)
                'enabled': True,
            },
            {
                'task_type': 'vault_password_expiry',
                'description': 'Send email notifications for vault passwords nearing or past their expiration date',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'ssl_expiry_check',
                'description': 'Check for expiring SSL certificates and send notifications',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'domain_expiry_check',
                'description': 'Check for expiring domains and send notifications',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'cleanup_stuck_scans',
                'description': 'Find and mark stuck security scans as timed out (scans running > 2 hours)',
                'interval_minutes': 60,  # Every hour
                'enabled': True,
            },
            {
                'task_type': 'scheduling_alerts',
                'description': 'Send email/SMS alerts for upcoming and overdue scheduled tasks',
                'interval_minutes': 60,  # Every hour
                'enabled': True,
            },
            {
                'task_type': 'security_scan',
                'description': 'Run automated security scan (OS packages + Snyk) and alert superusers if vulnerabilities are found',
                'interval_minutes': 1440,  # Once per day
                'enabled': False,  # Opt-in
            },
            {
                'task_type': 'python_dep_scan',
                'description': 'Scan installed Python packages with pip-audit for known CVEs',
                'interval_minutes': 1440,  # Once per day
                'enabled': True,
            },
            {
                'task_type': 'system_warnings_digest',
                'description': 'Email superusers a digest of unresolved system warnings (OS, Python deps, expiring certs, etc.) at most once per cycle per warning',
                'interval_minutes': 1440,  # Once per day
                'enabled': False,  # Opt-in (requires SMTP)
            },
            # Dispatched by run_scheduler for a long time but never seeded, so
            # none of them ran unless someone created the row by hand. Each is
            # a no-op until its feature is configured.
            {
                'task_type': 'prune_monitor_checks',
                'description': 'Trim website and WAN check history to the configured retention window',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                'task_type': 'network_config_backup',
                'description': 'Collect network device configs that are due (per-device cadence applies)',
                'interval_minutes': 60,
                'enabled': True,
            },
            {
                'task_type': 'asset_age_check',
                'description': 'Evaluate asset age warnings (only when asset age warnings are enabled)',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                'task_type': 'firmware_check',
                'description': 'Check network devices for firmware updates (only when firmware checks are enabled)',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                'task_type': 'warranty_check',
                'description': 'Look up warranty expiry via vendor APIs (only when warranty checks are enabled)',
                'interval_minutes': 1440,
                'enabled': True,
            },
            {
                # clientst0r-rmm-sync.timer is the usual route; this row lets
                # installs without it (Docker) run the sync from here.
                'task_type': 'rmm_sync',
                'description': 'Synchronize devices from RMM integrations',
                'interval_minutes': 60,
                'enabled': False,
            },
        ] + cls.PERIODIC_COMMAND_DEFAULTS

        # One query to find what is missing, instead of a get_or_create per
        # row: run_scheduler calls this every minute.
        existing = set(cls.objects.values_list('task_type', flat=True))
        from django.db import IntegrityError, transaction
        for task_data in defaults:
            if task_data['task_type'] in existing:
                continue
            task = cls(**task_data)
            # Saved, not just computed: an unsaved next_run_at left the first
            # run at "now" for every newly seeded task.
            task.calculate_next_run()
            try:
                with transaction.atomic():
                    task.save()
            except IntegrityError:
                # Another scheduler process or a settings page view seeded it
                # between our read and our write.
                pass

    # v3.17.599: periodic management commands owned by the scheduler. The
    # command each one runs (and its arguments) is in
    # run_scheduler.COMMAND_TASKS; intervals follow the crontab cadences these
    # used to have, or the cadence the command's own docstring asks for.
    PERIODIC_COMMAND_DEFAULTS = [
        {
            'task_type': 'psa_generate_recurring_invoices',
            'description': 'Create draft invoices for contracts whose billing date has come. '
                           'Bills the current period only: a contract more than one period '
                           'behind is skipped and reported here, never back-billed.',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_advance_subscription_lifecycle',
            'description': 'Resume paused contracts, cancel cancel-at-period-end contracts, '
                           'expire contracts past their end date',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_auto_renew_contracts',
            'description': 'Renew ended contracts that have auto-renew on (applies rollover)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_sla_workflow_tick',
            'description': 'Fire SLA-threshold workflow rules against open tickets',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_escalate_idle_approvals',
            'description': 'Email superusers about approvals pending past their escalation threshold',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'psa_run_recurring_purchases',
            'description': 'Create draft purchase requisitions from recurring purchase templates',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_generate_workflow_suggestions',
            'description': 'Suggest workflow rules from recurring ticket patterns (only when AI features are enabled)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'psa_run_recurring_tickets',
            'description': 'Create tickets from recurring ticket schedules',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'psa_poll_email',
            'description': 'Turn inbound email into tickets and replies',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_send_outbound',
            'description': 'Retry Microsoft Graph outbound emails left queued by a transient failure',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_auto_replenish_suggestions',
            'description': 'Log inventory items at or below their minimum stock level',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Opt-in. It has never run on most installs, and switching it on
            # charges a fee on every invoice already past the threshold in one
            # go. That should be an operator's decision, made on this page.
            'task_type': 'psa_apply_late_fees',
            'description': 'Apply late fees to overdue invoices (off by default: the first run '
                           'charges every invoice already past the threshold)',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            # Weekly: the command has no per-article de-duplication, so it
            # mails every owner of an overdue article on every run.
            'task_type': 'kb_review_reminders',
            'description': 'Email KB article owners a digest of articles overdue for review',
            'interval_minutes': 10080,
            'enabled': True,
        },
        {
            'task_type': 'auto_document_field_visits',
            'description': 'Start/stop technician time entries from geofence enter/exit',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'prune_technician_locations',
            'description': 'Delete technician GPS pings past their retention date',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'sync_distributors',
            'description': 'Probe distributor connections and record their health',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'run_scheduled_reports',
            'description': 'Generate and email scheduled reports that are due',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'mdm_sync',
            'description': 'Sync device management (MDM) connections that are due and evaluate compliance alerts',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'poll_backup_monitoring',
            'description': 'Poll backup provider connections and evaluate backup alert rules',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'poll_security_alerts',
            'description': 'Poll security vendor connections for new alerts',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'check_incident_sla_breaches',
            'description': 'Record SLA breaches on open security incidents',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'recompute_exposure_scores',
            'description': 'Recompute each organization\'s security exposure score',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'assets_warranty_alerts',
            'description': 'Email org owners about assets whose warranty expires soon',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'assets_capture_baselines',
            'description': 'Snapshot a configuration baseline for every config-monitored asset',
            'interval_minutes': 10080,
            'enabled': True,
        },
        {
            'task_type': 'assets_generate_remediation_suggestions',
            'description': 'Suggest asset remediations (only when AI features are enabled)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'send_compliance_recertifications',
            'description': 'Email compliance recertification reminders that are due',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'sync_network_assets',
            'description': 'Import devices from network controllers set to auto-sync '
                           '(per-connection interval applies)',
            'interval_minutes': 30,
            'enabled': True,
        },
        {
            'task_type': 'update_geoip_db',
            'description': 'Refresh the GeoIP country database when it is over 25 days old',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # v3.17.649: feeds the navbar's "update available" badge.
            'task_type': 'update_check',
            'description': 'Check GitHub for a newer Clientst0r release',
            # v3.17.678: every 15 minutes (was hourly) so the update pill
            # appears soon after a release.
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # v3.17.617: each WAN has its own interval; this only looks for due ones.
            'task_type': 'check_wans',
            'description': 'Ping monitored WAN connections that are due and alert on down / recovery',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'sync_licenses',
            'description': 'Pull Microsoft 365 and Pax8 license subscriptions into the licensing app '
                           '(does nothing without active connections)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'licensing_alerts',
            'description': 'Email org owners about license renewals within 30/60/90 days and unused or '
                           'over-allocated licenses (each condition is sent once)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'poll_analysis_jobs',
            'description': 'Ask rem0te about unfinished ticket analysis jobs and expire stale ones '
                           '(optional AI; does nothing when no jobs are open)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Fetch / build / apply / rollback of one-customer migration
            # rehearsals run here, never in the web request.
            'task_type': 'run_migration_rehearsals',
            'description': 'Run queued IT Glue / Hudu migration rehearsal work '
                           '(does nothing when nothing is queued)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Opt-in per contact; sends nothing without subscribers, open
            # alerts and SMTP. Contacts mailed in the last six days are skipped.
            'task_type': 'send_security_digests',
            'description': 'E-mail opted-in customer contacts a weekly digest of their unresolved '
                           'security alerts (nothing is sent without subscribers or open alerts)',
            'interval_minutes': 10080,
            'enabled': True,
        },
        {
            'task_type': 'psa_purge_secure_replies',
            'description': 'Erase the text of secure ticket replies whose retention period has ended',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Hourly so a new revision's first notice goes out promptly; each
            # person is still mailed at most once per the agreement's interval.
            'task_type': 'agreement_reminders',
            'description': 'Issue pending agreement revisions and e-mail outstanding signers '
                           '(throttled per person; respects e-mail opt-out)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            'task_type': 'kb_link_check',
            'description': 'Find dead links in published KB articles: internal links to missing or '
                           'archived documents, and external links (SSRF-safe HEAD check)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless LDAP sign-in and group mappings are set up.
            'task_type': 'ldap_group_sync',
            'description': 'Re-check mapped LDAP group membership for LDAP users who have not '
                           'signed in again (batch of 100, each user at most hourly; skips and '
                           'reports when the directory is unreachable)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # Retention is Settings -> Office Documents (default 30 days).
            'task_type': 'office_purge_quarantine',
            'description': 'Delete unaccepted Office editor saves past their retention period and '
                           'expired diagnostics documents; mark expired edit sessions closed',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless pulse checks are on and a repeated check is
            # due; one send per check per period however often it runs.
            'task_type': 'pulse_send_due',
            'description': 'Send repeated (monthly / quarterly) pulse checks that are due this period '
                           '(only while pulse checks are turned on)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Pricing Advisor (Phase 76): recompute findings nightly. Read-only
            # for contracts and prices; one open finding per customer, detector
            # and period, updated in place.
            'task_type': 'run_advisor',
            'description': 'Compute per-customer profitability facts and run the Pricing Advisor detectors '
                           '(creates and updates findings only; never changes contracts or prices)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless a payment connection has autopay turned on;
            # one attempt per invoice per due date and attempt number.
            'task_type': 'run_autopay',
            'description': 'Charge invoices that are due for customers who authorized autopay '
                           '(retries failed charges on the connection\'s schedule; e-mails on final failure)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and events are queued.
            'task_type': 'connect_deliver_events',
            'description': 'Deliver queued signed events to connected applications, retrying with '
                           'exponential backoff; give up into the failed list after 12 attempts',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and a connection is
            # active or being tested. Loops for at most 50 seconds per run so
            # the 10 s / 30 s reconnection steps happen inside one minute.
            'task_type': 'connect_monitor',
            'description': 'Check connected applications (network, certificate, authentication, permissions), '
                           'reconnect after outages with backoff from 10 seconds to 15 minutes, never after a '
                           'security failure, and deliver queued events in order once a peer is back',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Does nothing unless Agit8or Connect is on and a key is due.
            'task_type': 'connect_rotate_keys',
            'description': 'Rotate connected-application keys that are due (new key validated by the other '
                           'application before use; the old key stays active if it is refused) and retire '
                           'keys whose overlap ended',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Read-only over existing data; stores one snapshot per client per day.
            'task_type': 'compute_health_scores',
            'description': 'Compute and store each active client\'s customer health score snapshot '
                           '(unknown or stale data is never counted as healthy)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless Edit in Microsoft 365 is used. Never imports.
            'task_type': 'm365_edit_sessions',
            'description': 'End Edit in Microsoft 365 sessions whose user lost permission, delete '
                           'working copies the policy says to delete, and remind about (or end, '
                           'when nothing changed) idle sessions; never imports',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless Managed Local ONLYOFFICE is turned on and an
            # operation is queued (or a maintenance-window update is allowed).
            'task_type': 'office_managed_operations',
            'description': 'Advance the queued Managed ONLYOFFICE operation (drain, server '
                           'operation, verification) and start allowed maintenance-window updates',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # Every upgrade grooms its own backups; this is the fallback for
            # installs that rarely update.
            'task_type': 'upgrade_backup_prune',
            'description': 'Apply the pre-upgrade backup retention set in Settings -> Updates '
                           '(skipped while an upgrade is running or needs recovery)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing unless Snyk is enabled and the CLI is installed.
            # Alerts superusers once per new version; never installs anything.
            'task_type': 'snyk_cli_update_check',
            'description': 'Check whether a newer Snyk CLI is available and e-mail superusers once '
                           'per new version (only when Snyk is enabled and the CLI is installed; '
                           'upgrading stays manual in Settings → Snyk)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Sends queued contract e-mail and finalizes signed contracts,
            # with retries. Most jobs already ran inline when queued.
            'task_type': 'contracts_jobs',
            'description': 'Send queued contract invitation and reminder e-mails, finalize signed contracts '
                           '(signed PDF and audit certificate) and send signed copies, retrying failures',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'contracts_maintenance',
            'description': 'Expire contract links and acceptance deadlines, queue reminders, raise renewal and '
                           'expiration alerts, apply contract access-log retention',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Every minute so a rollback window ends on time even when nothing
            # calls the API (an API request also triggers it).
            'task_type': 'api_access_tick',
            'description': 'Undo API access changes whose rollback window ended unkept; delete refused-request '
                           'records past retention and expired webhook replay records',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'events_tick',
            'description': 'Copy security, RMM, Rem0te, backup and website-monitor alerts into the shared event '
                           'layer; apply event retention and the storage quota',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            # 151.12: expiry is enforced on every use anyway; the sweep records it
            # (status, revoke reason, check-in, rotation task for overdue checkouts).
            'task_type': 'vault_grant_sweep',
            'description': 'Expire vault reveal approvals, time-limited access grants and overdue checkouts, '
                           'and queue rotation for checkouts that asked for it',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'audit_chain',
            'description': 'Seal new audit log entries into the tamper-evident chain; verify the whole chain '
                           'once a day',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'psa_ticket_reminders',
            'description': 'Mark ticket reminders that have come due as fired, so they show in My Work and the bell',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'vehicles_service_alerts',
            'description': 'Create service alerts for fleet vehicles whose service schedule is coming due '
                           '(by mileage or date), without waiting for someone to open the vehicle',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Checks every 15 minutes whether a backup or verification is due
            # by the schedule set on Settings -> Off-host Backups (default:
            # backup daily, verify weekly). Off until configured there.
            'task_type': 'offhost_backup',
            'description': 'Encrypted backup of the database and uploaded files to the off-host destination, '
                           'and periodic restore verification (does nothing until set up in Settings -> '
                           'Off-host Backups)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'send_email_digests',
            'description': 'Send the hourly, daily and weekly notification digests people chose on their profile',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            'task_type': 'si_resolution_tick',
            'description': 'Write queued automatic internal AI notes (OPTIONAL AI) and delete unreviewed AI '
                           'outputs past the Service Intelligence retention period',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            # Each opted-in domain is re-checked once a day (--refresh-hours);
            # the hourly run spreads them out. Nothing to do without domains.
            'task_type': 'customer360_domain_discovery',
            'description': 'Public DNS, RDAP and certificate discovery for registered customer domains '
                           '(opt-in per domain) and DNS checks of their host names, and e-mails for new '
                           'domain / DNS findings',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Does nothing unless a standard has "open tickets" on and a critical requirement.
            'task_type': 'readiness_missing_doc_tickets',
            'description': 'Open a PSA ticket per customer when critical documentation required by a '
                           'documentation standard is missing (opt-in per standard)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # Does nothing until a connection has sync enabled and something
            # is queued; then posts it with bounded retries.
            'task_type': 'accounting_queue',
            'description': 'Send queued invoice updates, voids, credit memos, gateway payments and refunds '
                           'to QuickBooks Online / Xero, with retries',
            'interval_minutes': 5,
            'enabled': True,
        },
        {
            # Phase 36.3: one alert per agreement, pattern and month, so a
            # daily run is enough and re-runs never repeat an alert.
            'task_type': 'agreement_usage_alerts',
            'description': 'Alert account managers when an agreement used under 30% or over 130% of its '
                           'monthly included hours in each of the last 3 complete months',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            'task_type': 'identity_tick',
            'description': 'Open access reviews that are due, remind overdue reviews once, and retry '
                           'break-glass alert e-mails that could not be sent at the time of use',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'import_staging_cleanup',
            'description': 'Delete uploaded import files and staged migration attachments once the '
                           'import is finished or after the retention period (default 7 days); '
                           'imported records are kept',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # Phase 118.16: queued Threat & Exposure recalculations. Idle while the
            # module or its "Automated scoring" switch is off (threat_exposure.jobs).
            'task_type': 'threat_exposure_recalc',
            'description': 'Recalculate the Threat & Exposure risk score of customers whose answers changed '
                           '(does nothing while the module or Automated scoring is off)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            'task_type': 'threat_exposure_recalc_all',
            'description': 'Daily Threat & Exposure recalculation of every assessed customer, so evidence '
                           'ageing and review dates show (does nothing while the module or Automated scoring '
                           'is off)',
            'interval_minutes': 1440,
            'enabled': True,
        },
        {
            # 118.17: idle unless Threat & Exposure and "Automated findings" are on.
            'task_type': 'threat_exposure_findings',
            'description': 'Create, update, reopen and clear Threat & Exposure findings from stored '
                           'assessment data (automated tickets only with their own switch)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # 118.18: idle unless Threat & Exposure and "Historical snapshots" are on;
            # each kind is taken at most once a day, so a shorter interval is safe.
            'task_type': 'threat_exposure_snapshots',
            'description': 'Daily, weekly and monthly Threat & Exposure snapshots, then evidence retention',
            'interval_minutes': 360,
            'enabled': True,
        },
        {
            # 118.26 OPTIONAL AI: idle unless Threat & Exposure, psa_ai_enabled and
            # "AI assistance" are on and the adjustment mode is Suggest or Auto-apply.
            'task_type': 'threat_exposure_ai_adjust',
            'description': 'Request OPTIONAL AI score adjustments for new Threat & Exposure results and '
                           'stale adjustments (does nothing while AI or the module is off)',
            'interval_minutes': 60,
            'enabled': True,
        },
        {
            # 118.22: idle while Threat & Exposure is off. Expires risk decisions past their date
            # (reopening the finding), sends expiry and review reminders once per date.
            'task_type': 'threat_exposure_maintenance',
            'description': 'Expire Threat & Exposure risk decisions past their date, send expiry and overdue '
                           'review reminders, expire approved assessments (does nothing while the module is off)',
            'interval_minutes': 360,
            'enabled': True,
        },
        {
            # 118.24: idle unless Threat & Exposure and "Integration adapters" are on. Reads only
            # data the integrations already stored; no outside call.
            'task_type': 'threat_exposure_adapters',
            'description': 'Read stored integration data into Threat & Exposure observations, fill unanswered '
                           'controls and detect conflicts (does nothing while the module or Integration '
                           'adapters is off)',
            'interval_minutes': 180,
            'enabled': True,
        },
        {
            # 118.25: idle unless Threat & Exposure and "Threat intelligence" are on.
            'task_type': 'threat_exposure_intel',
            'description': 'Correlate the advisory store with customer inventory and queue Threat & Exposure '
                           'recalculations (local records only; does nothing while the module or Threat '
                           'intelligence is off)',
            'interval_minutes': 360,
            'enabled': True,
        },
        # 119.2: Phase 119 threat intelligence. Seeded disabled: an administrator enables each
        # task once its feature has shipped; every command is also idle while its switch is off.
        {
            'task_type': 'ti_feeds_vuln',
            'description': 'Fetch due vulnerability feeds (each enabled source keeps its own interval: KEV 6 h, NVD 2 h, EPSS daily) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 60,
            'enabled': False,
        },
        {
            'task_type': 'ti_feeds_news',
            'description': 'Fetch due security newsfeeds (headline, summary, date, link only) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 30,
            'enabled': False,
        },
        {
            'task_type': 'ti_inventory',
            'description': 'Refresh the unified technology inventory from stored integration data (incremental) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 60,
            'enabled': False,
        },
        {
            'task_type': 'ti_correlate',
            'description': 'Correlate changed threats and customers (queued, batched) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 15,
            'enabled': False,
        },
        {
            'task_type': 'ti_reconcile',
            'description': 'Daily full reconciliation of threat intelligence matches (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            'task_type': 'ti_connectors',
            'description': 'Run due generic REST connectors (each connector keeps its own schedule) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 15,
            'enabled': False,
        },
        {
            'task_type': 'ti_alerts',
            'description': 'Evaluate intelligence alert rules and deliver alerts (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 5,
            'enabled': False,
        },
        {
            'task_type': 'ti_briefings',
            'description': 'Send due watchlist briefings (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 60,
            'enabled': False,
        },
        {
            'task_type': 'ti_retention',
            'description': 'Apply threat intelligence retention (fetch runs, news, superseded observations) (does nothing while the module, Threat intelligence or its switch is off)',
            'interval_minutes': 1440,
            'enabled': False,
        },
        {
            # Roadmap 151.10: one bounded slice of work per running vault key
            # rotation job. Jobs run only after an administrator started them.
            'task_type': 'vault_rotation_tick',
            'description': 'Advance vault key rotation and re-encryption jobs an administrator started '
                           '(does nothing when no job is running)',
            'interval_minutes': 1,
            'enabled': True,
        },
        {
            'task_type': 'vault_detection_prune',
            'description': 'Delete vault access detection counters older than a day and send the digest of '
                           'repeated incidents (incidents and suspensions are kept)',
            'interval_minutes': 15,
            'enabled': True,
        },
        {
            # Roadmap 51.98: vault webhook events are stored with the change
            # and delivered from here when the first attempt did not land.
            'task_type': 'webhook_outbox',
            'description': 'Deliver stored vault webhook events that are due, retrying with backoff '
                           '(does nothing when none is waiting)',
            'interval_minutes': 1,
            'enabled': True,
        },
    ]


class SnykScan(models.Model):
    """Track Snyk security scan results."""

    STATUS_CHOICES = [
        ('cancelled', 'Cancelled'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('timeout', 'Timed Out'),
    ]

    SEVERITY_CHOICES = [
        ('critical', 'Critical'),
        ('high', 'High'),
        ('low', 'Low'),
        ('medium', 'Medium'),
    ]

    SCAN_TYPE_CHOICES = [
        ('open_source', 'Open Source (Dependencies)'),
        ('code', 'Code (SAST)'),
        ('container', 'Container (Docker)'),
        ('iac', 'Infrastructure as Code'),
    ]

    # Scan metadata
    scan_id = models.CharField(max_length=100, unique=True, help_text="Unique scan identifier")
    scan_type = models.CharField(max_length=20, choices=SCAN_TYPE_CHOICES, default='open_source', help_text='Type of Snyk product used for this scan')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    cancel_requested = models.BooleanField(default=False, help_text="User requested cancellation")
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.IntegerField(null=True, blank=True, help_text="Scan duration in seconds")
    
    # Scan results
    total_vulnerabilities = models.IntegerField(default=0)
    critical_count = models.IntegerField(default=0)
    high_count = models.IntegerField(default=0)
    medium_count = models.IntegerField(default=0)
    low_count = models.IntegerField(default=0)
    
    # Raw scan output
    scan_output = models.TextField(blank=True, help_text="Full Snyk scan output")
    error_message = models.TextField(blank=True, help_text="Error message if scan failed")
    
    # Scan configuration
    severity_threshold = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='high')
    project_path = models.CharField(max_length=500, default='')  # Will use settings.BASE_DIR if empty
    
    # User who triggered the scan
    triggered_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='snyk_scans'
    )
    
    # JSON field for detailed vulnerability data
    vulnerabilities = models.JSONField(default=dict, blank=True, help_text="Detailed vulnerability information")

    # Vulnerability tracking
    new_vulnerabilities_count = models.IntegerField(default=0, help_text="New vulnerabilities not in previous scan")
    resolved_vulnerabilities_count = models.IntegerField(default=0, help_text="Vulnerabilities resolved since last scan")
    recurring_vulnerabilities_count = models.IntegerField(default=0, help_text="Vulnerabilities present in previous scan")

    class Meta:
        db_table = 'snyk_scans'
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['-started_at']),
            models.Index(fields=['status']),
            models.Index(fields=['critical_count', 'high_count']),
        ]
    
    def __str__(self):
        return f"Snyk Scan {self.scan_id} - {self.status} ({self.total_vulnerabilities} issues)"
    
    def get_severity_counts(self):
        """Return dict of severity counts."""
        return {
            'critical': self.critical_count,
            'high': self.high_count,
            'medium': self.medium_count,
            'low': self.low_count,
        }
    
    def has_critical_issues(self):
        """Check if scan found critical issues."""
        return self.critical_count > 0 or self.high_count > 0
    
    def get_status_badge_class(self):
        """Return Bootstrap badge class for status."""
        badge_map = {
            'pending': 'bg-secondary',
            'running': 'bg-info',
            'completed': 'bg-success' if not self.has_critical_issues() else 'bg-danger',
            'failed': 'bg-danger',
            'cancelled': 'bg-warning',
            'timeout': 'bg-warning',
        }
        return badge_map.get(self.status, 'bg-secondary')

    def compare_with_previous_scan(self):
        """
        Compare this scan's vulnerabilities with the previous completed scan.

        Returns:
            dict: {
                'new': list of new vulnerability IDs,
                'resolved': list of resolved vulnerability IDs,
                'recurring': list of recurring vulnerability IDs
            }
        """
        # Get the previous completed scan
        previous_scan = SnykScan.objects.filter(
            status='completed',
            completed_at__lt=self.started_at
        ).order_by('-completed_at').first()

        if not previous_scan:
            # No previous scan to compare with
            current_vulns = self.vulnerabilities.get('vulnerabilities', [])
            current_ids = {v.get('id') for v in current_vulns if v.get('id')}
            return {
                'new': list(current_ids),
                'resolved': [],
                'recurring': []
            }

        # Extract vulnerability IDs from both scans
        current_vulns = self.vulnerabilities.get('vulnerabilities', [])
        previous_vulns = previous_scan.vulnerabilities.get('vulnerabilities', [])

        current_ids = {v.get('id') for v in current_vulns if v.get('id')}
        previous_ids = {v.get('id') for v in previous_vulns if v.get('id')}

        # Calculate differences
        new_ids = current_ids - previous_ids
        resolved_ids = previous_ids - current_ids
        recurring_ids = current_ids & previous_ids

        return {
            'new': list(new_ids),
            'resolved': list(resolved_ids),
            'recurring': list(recurring_ids)
        }

    def update_vulnerability_tracking(self):
        """Update the new/resolved/recurring vulnerability counts based on comparison with previous scan."""
        comparison = self.compare_with_previous_scan()

        self.new_vulnerabilities_count = len(comparison['new'])
        self.resolved_vulnerabilities_count = len(comparison['resolved'])
        self.recurring_vulnerabilities_count = len(comparison['recurring'])

        self.save(update_fields=[
            'new_vulnerabilities_count',
            'resolved_vulnerabilities_count',
            'recurring_vulnerabilities_count'
        ])

    def is_stuck(self, timeout_hours=2):
        """
        Check if scan is stuck (running/pending for too long).

        Args:
            timeout_hours: Hours after which a scan is considered stuck (default: 2)

        Returns:
            bool: True if scan is stuck
        """
        from django.utils import timezone
        from datetime import timedelta

        # Only check scans in pending or running state
        if self.status not in ['pending', 'running']:
            return False

        # Check if started_at is more than timeout_hours ago
        now = timezone.now()
        timeout_threshold = now - timedelta(hours=timeout_hours)

        return self.started_at < timeout_threshold

    def mark_as_timeout(self):
        """Mark this scan as timed out."""
        from django.utils import timezone

        self.status = 'timeout'
        self.completed_at = timezone.now()
        self.error_message = 'Scan timed out - took longer than expected to complete'

        # Calculate duration if not already set
        if not self.duration_seconds and self.started_at:
            duration = timezone.now() - self.started_at
            self.duration_seconds = int(duration.total_seconds())

        self.save(update_fields=['status', 'completed_at', 'error_message', 'duration_seconds'])

    @classmethod
    def cleanup_stuck_scans(cls, timeout_hours=2):
        """
        Find and mark all stuck scans as timed out.

        Args:
            timeout_hours: Hours after which a scan is considered stuck (default: 2)

        Returns:
            int: Number of scans marked as timed out
        """
        from django.utils import timezone
        from datetime import timedelta

        now = timezone.now()
        timeout_threshold = now - timedelta(hours=timeout_hours)

        # Find all stuck scans
        stuck_scans = cls.objects.filter(
            status__in=['pending', 'running'],
            started_at__lt=timeout_threshold
        )

        count = 0
        for scan in stuck_scans:
            scan.mark_as_timeout()
            count += 1

        return count


class FirewallSettings(models.Model):
    """
    Global firewall settings (singleton).
    Controls IP-based and GeoIP-based access restrictions.
    """
    # IP Firewall
    ip_firewall_enabled = models.BooleanField(
        default=False,
        help_text='Enable IP-based firewall'
    )
    ip_firewall_mode = models.CharField(
        max_length=20,
        default='blocklist',
        choices=[
            ('allowlist', 'Allow List (block all except listed IPs)'),
            ('blocklist', 'Block List (allow all except listed IPs)'),
        ],
        help_text='Firewall operation mode'
    )

    # GeoIP Firewall
    geoip_firewall_enabled = models.BooleanField(
        default=False,
        help_text='Enable GeoIP country-based firewall'
    )
    geoip_firewall_mode = models.CharField(
        max_length=20,
        default='blocklist',
        choices=[
            ('allowlist', 'Allow List (block all except listed countries)'),
            ('blocklist', 'Block List (allow all except listed countries)'),
        ],
        help_text='GeoIP operation mode'
    )

    # Country policy for the customer portal surface (portal pages, the
    # portal sign-in and customer-facing links; core/portal_surface.py).
    # 'inherit' applies the settings above, so an upgrade changes nothing
    # until an administrator picks a separate policy. The fields above keep
    # governing the staff backend.
    PORTAL_GEOIP_INHERIT = 'inherit'
    PORTAL_GEOIP_OFF = 'off'
    PORTAL_GEOIP_MODES = [
        (PORTAL_GEOIP_INHERIT, 'Same as the staff backend'),
        (PORTAL_GEOIP_OFF, 'No country restriction'),
        ('allowlist', 'Allow List (block all except the portal countries)'),
        ('blocklist', 'Block List (allow all except the portal countries)'),
    ]
    portal_geoip_mode = models.CharField(
        max_length=20,
        default=PORTAL_GEOIP_INHERIT,
        choices=PORTAL_GEOIP_MODES,
        help_text='Country policy for the customer portal and customer-facing links'
    )

    # Bypass settings
    bypass_for_staff = models.BooleanField(
        default=True,
        help_text='Allow staff users to bypass firewall rules'
    )
    bypass_for_api = models.BooleanField(
        default=False,
        help_text='Allow API requests to bypass firewall rules'
    )

    # Logging
    log_blocked_requests = models.BooleanField(
        default=True,
        help_text='Log all blocked requests to audit log'
    )

    # Metadata
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='firewall_settings_updates'
    )

    class Meta:
        db_table = 'firewall_settings'
        verbose_name = 'Firewall Settings'
        verbose_name_plural = 'Firewall Settings'

    def __str__(self):
        return f"Firewall Settings (Updated: {self.updated_at})"

    @classmethod
    def get_settings(cls):
        """Get or create the singleton settings instance."""
        settings, created = cls.objects.get_or_create(pk=1)
        return settings

    def save(self, *args, **kwargs):
        """Enforce singleton pattern."""
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Prevent deletion of settings."""
        pass


class FirewallIPRule(models.Model):
    """
    IP address or IP range (CIDR) allow/block rule.
    """
    ip_address = models.CharField(
        max_length=50,
        help_text='IP address or CIDR range (e.g., 192.168.1.100 or 192.168.0.0/16)'
    )
    description = models.CharField(
        max_length=255,
        blank=True,
        help_text='Optional description (e.g., "Office Network", "VPN Gateway")'
    )
    is_active = models.BooleanField(
        default=True,
        help_text='Enable/disable this rule'
    )

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_ip_rules'
    )

    class Meta:
        db_table = 'firewall_ip_rules'
        ordering = ['ip_address']
        indexes = [
            models.Index(fields=['is_active', 'ip_address']),
        ]

    def __str__(self):
        status = "Active" if self.is_active else "Inactive"
        desc = f" - {self.description}" if self.description else ""
        return f"{self.ip_address}{desc} ({status})"

    @staticmethod
    def normalise_address(value):
        """Return ``value`` as a canonical IPv4/IPv6 address or CIDR network.

        Raises ``ValidationError`` for anything else. A network with host
        bits set is stored as its network (``10.0.0.5/24`` becomes
        ``10.0.0.0/24``), which is how the firewall has always matched it.
        """
        import ipaddress
        from django.core.exceptions import ValidationError
        text = (value or '').strip()
        if not text:
            raise ValidationError('Enter an IP address or CIDR range.')
        try:
            if '/' in text:
                return str(ipaddress.ip_network(text, strict=False))
            return str(ipaddress.ip_address(text))
        except ValueError:
            raise ValidationError(
                f'"{text[:60]}" is not an IP address or CIDR range. Use a single '
                'address such as 203.0.113.50 or 2001:db8::1, or a range such as '
                '192.168.1.0/24 or 2001:db8::/32.'
            )

    @property
    def is_valid_address(self):
        """False for rows saved before entries were checked: the firewall
        never matches them, so the list flags them for fixing."""
        from django.core.exceptions import ValidationError
        try:
            self.normalise_address(self.ip_address)
        except ValidationError:
            return False
        return True

    def clean(self):
        from django.core.exceptions import ValidationError
        super().clean()
        try:
            self.ip_address = self.normalise_address(self.ip_address)
        except ValidationError as exc:
            raise ValidationError({'ip_address': exc.messages})

    def matches_ip(self, ip_address):
        """
        Check if the given IP address matches this rule.
        Supports both single IPs and CIDR ranges (IPv4 and IPv6).
        """
        import ipaddress
        try:
            ip_obj = ipaddress.ip_address(ip_address)
            # Parse the rule (could be single IP or network)
            if '/' in self.ip_address:
                network = ipaddress.ip_network(self.ip_address, strict=False)
                return ip_obj in network
            return ipaddress.ip_address(self.ip_address.strip()) == ip_obj
        except (ValueError, ipaddress.AddressValueError):
            return False


class FirewallCountryRule(models.Model):
    """
    Country-based allow/block rule using GeoIP.
    """
    country_code = models.CharField(
        max_length=2,
        help_text='2-letter ISO country code (e.g., US, GB, CN)'
    )
    country_name = models.CharField(
        max_length=100,
        help_text='Country name for display'
    )
    SURFACE_STAFF = 'staff'
    SURFACE_PORTAL = 'portal'
    SURFACES = [
        (SURFACE_STAFF, 'Staff backend'),
        (SURFACE_PORTAL, 'Customer portal'),
    ]
    # Which country list the rule belongs to. Existing rules are the staff
    # list. Portal rules are read only when FirewallSettings.portal_geoip_mode
    # is an allow or block list of its own.
    surface = models.CharField(
        max_length=10,
        choices=SURFACES,
        default=SURFACE_STAFF,
        help_text='Staff backend or customer portal country list'
    )
    is_active = models.BooleanField(
        default=True,
        help_text='Enable/disable this rule'
    )

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_country_rules'
    )

    class Meta:
        db_table = 'firewall_country_rules'
        ordering = ['country_name']
        unique_together = [['country_code', 'surface']]
        indexes = [
            models.Index(fields=['is_active', 'country_code']),
        ]

    def __str__(self):
        status = "Active" if self.is_active else "Inactive"
        return f"{self.country_name} ({self.country_code}) - {status}"


class FirewallLog(models.Model):
    """
    Log of blocked firewall requests for audit trail.
    """
    BLOCK_REASON_CHOICES = [
        ('country_blocklist', 'Country in blocklist'),
        ('country_not_in_allowlist', 'Country not in allowlist'),
        ('geoip_lookup_failed', 'GeoIP lookup failed'),
        ('ip_blocklist', 'IP in blocklist'),
        ('ip_not_in_allowlist', 'IP not in allowlist'),
    ]

    ip_address = models.GenericIPAddressField()
    country_code = models.CharField(max_length=2, blank=True)
    country_name = models.CharField(max_length=100, blank=True)
    block_reason = models.CharField(max_length=50, choices=BLOCK_REASON_CHOICES)
    request_path = models.CharField(max_length=500)
    request_method = models.CharField(max_length=10)
    user_agent = models.TextField(blank=True)
    # 'staff' or 'portal': which country policy the request was judged by.
    # Empty on entries logged before the portal policy existed.
    surface = models.CharField(max_length=10, blank=True, default='')
    timestamp = models.DateTimeField(auto_now_add=True)

    # Optional user if authenticated
    user = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='firewall_blocks'
    )

    class Meta:
        db_table = 'firewall_logs'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['-timestamp']),
            models.Index(fields=['ip_address', '-timestamp']),
            models.Index(fields=['country_code', '-timestamp']),
        ]

    def __str__(self):
        return f"Blocked {self.ip_address} ({self.get_block_reason_display()}) at {self.timestamp}"


class SecureNoteAccessLog(BaseModel):
    """
    Access log for secure notes (Issue #47 Phase 3).
    Tracks who accessed link-only notes, when, and from where.
    """
    secure_note = models.ForeignKey(
        SecureNote,
        on_delete=models.CASCADE,
        related_name='access_logs'
    )
    
    # Access details
    accessed_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    
    # Geographic info (optional, can be populated via IP lookup)
    country = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    
    # User info (if authenticated)
    user = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='secure_note_accesses'
    )
    
    class Meta:
        db_table = 'secure_note_access_logs'
        ordering = ['-accessed_at']
        indexes = [
            models.Index(fields=['secure_note', '-accessed_at']),
            models.Index(fields=['-accessed_at']),
        ]
    
    def __str__(self):
        return f"Access to {self.secure_note.title} at {self.accessed_at}"


class Webhook(models.Model):
    """
    Webhook configuration for sending HTTP notifications on events.
    """
    # Event types - Assets
    EVENT_ASSET_CREATED = 'asset.created'
    EVENT_ASSET_UPDATED = 'asset.updated'
    EVENT_ASSET_DELETED = 'asset.deleted'

    # Documents
    EVENT_DOCUMENT_CREATED = 'document.created'
    EVENT_DOCUMENT_UPDATED = 'document.updated'
    EVENT_DOCUMENT_DELETED = 'document.deleted'

    # Passwords/Vault
    EVENT_PASSWORD_CREATED = 'password.created'
    EVENT_PASSWORD_UPDATED = 'password.updated'
    EVENT_PASSWORD_DELETED = 'password.deleted'
    EVENT_PASSWORD_ACCESSED = 'password.accessed'
    EVENT_PASSWORD_SHARED = 'password.shared'

    # Users
    EVENT_USER_CREATED = 'user.created'
    EVENT_USER_UPDATED = 'user.updated'
    EVENT_USER_DELETED = 'user.deleted'
    EVENT_USER_LOGIN = 'user.login'
    EVENT_USER_LOGOUT = 'user.logout'
    EVENT_USER_LOGIN_FAILED = 'user.login_failed'
    EVENT_USER_PASSWORD_CHANGED = 'user.password_changed'

    # Organizations
    EVENT_ORGANIZATION_CREATED = 'organization.created'
    EVENT_ORGANIZATION_UPDATED = 'organization.updated'
    EVENT_ORGANIZATION_DELETED = 'organization.deleted'

    # Locations
    EVENT_LOCATION_CREATED = 'location.created'
    EVENT_LOCATION_UPDATED = 'location.updated'
    EVENT_LOCATION_DELETED = 'location.deleted'

    # Monitoring
    EVENT_MONITOR_UP = 'monitor.up'
    EVENT_MONITOR_DOWN = 'monitor.down'
    EVENT_MONITOR_SSL_EXPIRING = 'monitor.ssl_expiring'
    EVENT_MONITOR_CHECK_FAILED = 'monitor.check_failed'
    EVENT_WAN_UP = 'wan.up'
    EVENT_WAN_DOWN = 'wan.down'
    EVENT_WAN_CHECK_FAILED = 'wan.check_failed'

    # Workflows
    EVENT_WORKFLOW_STARTED = 'workflow.started'
    EVENT_WORKFLOW_COMPLETED = 'workflow.completed'
    EVENT_WORKFLOW_FAILED = 'workflow.failed'

    # Integrations
    EVENT_INTEGRATION_SYNCED = 'integration.synced'
    EVENT_INTEGRATION_FAILED = 'integration.failed'
    EVENT_CONNECTED_APP_STATUS = 'connected_app.status_changed'

    # Tickets, contacts, invoices
    EVENT_TICKET_CREATED = 'ticket.created'
    EVENT_TICKET_UPDATED = 'ticket.updated'
    EVENT_TICKET_STATUS_CHANGED = 'ticket.status_changed'
    EVENT_CONTACT_CREATED = 'contact.created'
    EVENT_CONTACT_UPDATED = 'contact.updated'
    EVENT_INVOICE_CREATED = 'invoice.created'
    EVENT_INVOICE_UPDATED = 'invoice.updated'
    EVENT_INVOICE_STATUS_CHANGED = 'invoice.status_changed'

    # System
    EVENT_SYSTEM_UPDATE_AVAILABLE = 'system.update_available'
    EVENT_SYSTEM_UPDATE_APPLIED = 'system.update_applied'
    EVENT_BACKUP_COMPLETED = 'backup.completed'
    EVENT_BACKUP_FAILED = 'backup.failed'
    EVENT_THREAT_INTEL_ALERT = 'threat_intel.alert'  # 119.17

    EVENT_CHOICES = [
        # Assets
        (EVENT_ASSET_CREATED, 'Asset Created'),
        (EVENT_ASSET_UPDATED, 'Asset Updated'),
        (EVENT_ASSET_DELETED, 'Asset Deleted'),

        # Documents
        (EVENT_DOCUMENT_CREATED, 'Document Created'),
        (EVENT_DOCUMENT_UPDATED, 'Document Updated'),
        (EVENT_DOCUMENT_DELETED, 'Document Deleted'),

        # Passwords/Vault
        (EVENT_PASSWORD_CREATED, 'Password Created'),
        (EVENT_PASSWORD_UPDATED, 'Password Updated'),
        (EVENT_PASSWORD_DELETED, 'Password Deleted'),
        (EVENT_PASSWORD_ACCESSED, 'Password Accessed'),
        (EVENT_PASSWORD_SHARED, 'Password Shared'),

        # Users
        (EVENT_USER_CREATED, 'User Created'),
        (EVENT_USER_UPDATED, 'User Updated'),
        (EVENT_USER_DELETED, 'User Deleted'),
        (EVENT_USER_LOGIN, 'User Login'),
        (EVENT_USER_LOGOUT, 'User Logout'),
        (EVENT_USER_LOGIN_FAILED, 'User Login Failed'),
        (EVENT_USER_PASSWORD_CHANGED, 'User Password Changed'),

        # Organizations
        (EVENT_ORGANIZATION_CREATED, 'Organization Created'),
        (EVENT_ORGANIZATION_UPDATED, 'Organization Updated'),
        (EVENT_ORGANIZATION_DELETED, 'Organization Deleted'),

        # Locations
        (EVENT_LOCATION_CREATED, 'Location Created'),
        (EVENT_LOCATION_UPDATED, 'Location Updated'),
        (EVENT_LOCATION_DELETED, 'Location Deleted'),

        # Monitoring
        (EVENT_MONITOR_UP, 'Monitor Up'),
        (EVENT_MONITOR_DOWN, 'Monitor Down'),
        (EVENT_MONITOR_SSL_EXPIRING, 'Monitor SSL Certificate Expiring'),
        (EVENT_MONITOR_CHECK_FAILED, 'Monitor Check Failed'),
        (EVENT_WAN_UP, 'WAN Connection Up'),
        (EVENT_WAN_DOWN, 'WAN Connection Down'),
        (EVENT_WAN_CHECK_FAILED, 'WAN Check Failed'),

        # Workflows
        (EVENT_WORKFLOW_STARTED, 'Workflow Started'),
        (EVENT_WORKFLOW_COMPLETED, 'Workflow Completed'),
        (EVENT_WORKFLOW_FAILED, 'Workflow Failed'),

        # Integrations
        (EVENT_INTEGRATION_SYNCED, 'Integration Synced'),
        (EVENT_INTEGRATION_FAILED, 'Integration Failed'),
        (EVENT_CONNECTED_APP_STATUS, 'Connected Application Status Changed'),

        # Tickets (shared with the customer), contacts, invoices (issued)
        (EVENT_TICKET_CREATED, 'Ticket Created'),
        (EVENT_TICKET_UPDATED, 'Ticket Updated'),
        (EVENT_TICKET_STATUS_CHANGED, 'Ticket Status Changed'),
        (EVENT_CONTACT_CREATED, 'Contact Created'),
        (EVENT_CONTACT_UPDATED, 'Contact Updated'),
        (EVENT_INVOICE_CREATED, 'Invoice Issued'),
        (EVENT_INVOICE_UPDATED, 'Invoice Updated'),
        (EVENT_INVOICE_STATUS_CHANGED, 'Invoice Status Changed'),
        ('quote.viewed', 'Quote Viewed by Customer'),
        ('invoice.viewed', 'Invoice Viewed by Customer'),
        ('contract.viewed', 'Contract Viewed by Customer'),
        # Customer 360 records (116.28): identifiers and changed field names only.
        ('customer360.record.created', 'Customer 360 Record Created'),
        ('customer360.record.updated', 'Customer 360 Record Updated'),
        ('customer360.record.deleted', 'Customer 360 Record Deleted'),
        ('customer360.record.restored', 'Customer 360 Record Restored'),
        # Vault security incidents of this customer (151.13): ids, rule and severity only.
        ('vault.incident.opened', 'Vault Security Incident Opened'),
        ('vault.incident.resolved', 'Vault Security Incident Resolved'),

        # System
        (EVENT_SYSTEM_UPDATE_AVAILABLE, 'System Update Available'),
        (EVENT_SYSTEM_UPDATE_APPLIED, 'System Update Applied'),
        (EVENT_BACKUP_COMPLETED, 'Backup Completed'),
        (EVENT_BACKUP_FAILED, 'Backup Failed'),
        (EVENT_THREAT_INTEL_ALERT, 'Threat Intelligence Alert'),  # 119.17
    ]

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='webhooks',
        help_text='Organization this webhook belongs to'
    )
    name = models.CharField(max_length=255, help_text='Descriptive name for this webhook')
    url = models.URLField(max_length=500, help_text='URL to send webhook POST requests to')
    events = models.JSONField(
        default=list,
        help_text='List of event types to trigger this webhook'
    )
    secret = EncryptedTextField(
        blank=True,
        help_text='Secret key for signing webhook payloads (optional, encrypted)'
    )
    is_active = models.BooleanField(default=True, help_text='Enable/disable this webhook')
    custom_headers = EncryptedJSONField(
        default=dict,
        blank=True,
        help_text='Custom HTTP headers to include in requests (e.g., Authorization). Encrypted at rest.'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_webhooks'
    )

    class Meta:
        db_table = 'webhooks'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'is_active']),
        ]

    def __str__(self):
        return f"{self.name} ({self.url})"


class WebhookOutbox(models.Model):
    """A stored outbound webhook event, one per subscribed webhook (51.98).

    Vault events (`password.*`, `vault.*`) are written here in the same
    transaction as the change that caused them, so a restart between the
    commit and the delivery loses nothing. `core.webhook_outbox` delivers a
    row right after commit and again from the scheduler until the receiver
    accepts it (exponential backoff, then `dead`). `event_id` is sent with
    every attempt (`event_id` in the body, `X-Webhook-Event-Id` header) so a
    receiver can drop a repeat. `data` is the same metadata-only payload the
    event always carried: never a secret value."""
    STATUS_PENDING = 'pending'
    STATUS_DELIVERED = 'delivered'
    STATUS_DEAD = 'dead'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Waiting for delivery'),
        (STATUS_DELIVERED, 'Delivered'),
        (STATUS_DEAD, 'Gave up after retries'),
        (STATUS_CANCELLED, 'Not sent (webhook switched off)'),
    ]

    event_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    webhook = models.ForeignKey(Webhook, on_delete=models.CASCADE, related_name='outbox')
    event_type = models.CharField(max_length=50)
    data = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    claimed_until = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'webhook_outbox'
        ordering = ['created_at']
        indexes = [models.Index(fields=['status', 'next_attempt_at'], name='webhook_outbox_due')]

    def __str__(self):
        return f'{self.event_type} → webhook {self.webhook_id} ({self.status})'


class WebhookDelivery(models.Model):
    """
    Log of webhook delivery attempts.
    """
    STATUS_PENDING = 'pending'
    STATUS_SUCCESS = 'success'
    STATUS_FAILED = 'failed'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_SUCCESS, 'Success'),
        (STATUS_FAILED, 'Failed'),
    ]

    webhook = models.ForeignKey(
        Webhook,
        on_delete=models.CASCADE,
        related_name='deliveries'
    )
    event_type = models.CharField(max_length=50)
    payload = models.JSONField(help_text='The JSON payload sent to the webhook')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    response_code = models.IntegerField(null=True, blank=True)
    response_body = models.TextField(blank=True)
    error_message = models.TextField(blank=True)
    delivered_at = models.DateTimeField(auto_now_add=True)
    duration_ms = models.IntegerField(null=True, blank=True, help_text='Request duration in milliseconds')

    class Meta:
        db_table = 'webhook_deliveries'
        ordering = ['-delivered_at']
        indexes = [
            models.Index(fields=['webhook', '-delivered_at']),
            models.Index(fields=['status']),
        ]
        verbose_name_plural = 'Webhook deliveries'

    def __str__(self):
        return f"{self.webhook.name} - {self.event_type} ({self.status})"


# ============================================================================
# System Package Scanning
# ============================================================================

class SystemPackageScan(models.Model):
    """
    Store results from system package vulnerability scans.
    Tracks OS package updates and security vulnerabilities.
    """
    scan_date = models.DateTimeField(auto_now_add=True)
    package_manager = models.CharField(
        max_length=50,
        help_text="Package manager used (apt, yum, dnf, pacman)"
    )
    total_packages = models.IntegerField(default=0)
    upgradeable_packages = models.IntegerField(default=0)
    security_updates = models.IntegerField(default=0)
    scan_data = models.JSONField(
        default=dict,
        help_text="Full scan results including package details"
    )

    class Meta:
        db_table = 'system_package_scans'
        ordering = ['-scan_date']
        indexes = [
            models.Index(fields=['-scan_date']),
        ]

    def __str__(self):
        return f"Scan {self.scan_date.strftime('%Y-%m-%d %H:%M')} - {self.security_updates} security updates"

    @property
    def has_security_updates(self):
        """Check if security updates are available"""
        return self.security_updates > 0

    @property
    def security_status(self):
        """Get security status as color/label"""
        if self.security_updates == 0:
            return 'success', 'Secure'
        elif self.security_updates < 5:
            return 'warning', 'Low Risk'
        elif self.security_updates < 20:
            return 'danger', 'Medium Risk'
        else:
            return 'danger', 'High Risk'


class PythonPackageScan(models.Model):
    """
    Store results from Python dependency vulnerability scans (pip-audit).
    Tracks installed Python packages and known CVEs.
    """
    scan_date = models.DateTimeField(auto_now_add=True)
    total_packages = models.IntegerField(default=0)
    vulnerable_packages = models.IntegerField(default=0, help_text='Distinct packages with at least one vuln')
    total_vulnerabilities = models.IntegerField(default=0, help_text='Total vuln findings (a package can have multiple)')
    critical_count = models.IntegerField(default=0)
    high_count = models.IntegerField(default=0)
    medium_count = models.IntegerField(default=0)
    low_count = models.IntegerField(default=0)
    unknown_count = models.IntegerField(default=0)
    scan_succeeded = models.BooleanField(default=True)
    scan_error = models.TextField(blank=True)
    scan_data = models.JSONField(
        default=dict,
        help_text='Full pip-audit results: list of {name, version, vulns: [{id, fix_versions, severity, summary}]}'
    )

    class Meta:
        db_table = 'python_package_scans'
        ordering = ['-scan_date']
        indexes = [
            models.Index(fields=['-scan_date']),
        ]

    def __str__(self):
        return f"Python scan {self.scan_date.strftime('%Y-%m-%d %H:%M')} — {self.total_vulnerabilities} vulns"

    @property
    def has_vulnerabilities(self):
        return self.total_vulnerabilities > 0

    @property
    def security_status(self):
        """Return (severity_class, label) tuple — same shape as SystemPackageScan."""
        if not self.scan_succeeded:
            return 'secondary', 'Scan failed'
        if self.critical_count > 0:
            return 'danger', 'Critical'
        if self.high_count > 0:
            return 'danger', 'High Risk'
        if self.medium_count > 0:
            return 'warning', 'Medium Risk'
        if self.low_count > 0 or self.unknown_count > 0:
            return 'warning', 'Low Risk'
        return 'success', 'Secure'

    @property
    def worst_severity(self):
        """Return the most severe severity present, or None."""
        if self.critical_count:
            return 'critical'
        if self.high_count:
            return 'high'
        if self.medium_count:
            return 'medium'
        if self.low_count:
            return 'low'
        if self.unknown_count:
            return 'unknown'
        return None


class SystemWarningNotification(models.Model):
    """
    Per-warning notification record. Used by the system_warnings_digest task
    to avoid emailing the same warning twice. Cleared/superseded when the
    underlying warning ID rotates (e.g. a new scan ID).
    """
    warning_id = models.CharField(
        max_length=200,
        unique=True,
        help_text='Stable warning id from system_warnings.collect_system_warnings()',
    )
    severity = models.CharField(max_length=20)
    title = models.TextField()
    notified_at = models.DateTimeField(auto_now_add=True)
    recipients_count = models.IntegerField(default=0)

    class Meta:
        db_table = 'system_warning_notifications'
        ordering = ['-notified_at']
        indexes = [
            models.Index(fields=['-notified_at']),
        ]

    def __str__(self):
        return f"{self.severity}: {self.warning_id}"


class RecentClient(models.Model):
    """
    A client a user switched to, for the "Recent" list in the client switcher.

    One row per (user, client); switching again bumps `switched_at`. Rows are
    never trusted for access: the switcher filters them against the user's
    current access on every request, so a revoked membership drops the client
    from the list without touching this table. See core/client_switcher.py.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_clients')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    switched_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_recent_clients'
        unique_together = [['user', 'organization']]
        ordering = ['-switched_at']
        indexes = [
            models.Index(fields=['user', '-switched_at']),
        ]

    def __str__(self):
        return f"{self.user_id} -> {self.organization_id} @ {self.switched_at}"


class RecentDevice(models.Model):
    """
    A device page a user opened, for "Recent devices" on My Work and in the
    global search box.

    One row per (user, kind, object); opening it again bumps `opened_at`.
    Written by core.workspace.RecentDeviceMiddleware only after the device's
    own view answered 200, so a row never records something the user could
    not open. Rows are still never trusted for access: core.workspace
    re-reads each device through the same customer and role scoping on every
    render, so a revoked membership or a device moved to another customer
    drops out of the list without touching this table.
    """
    from django.contrib.auth.models import User

    KIND_ASSET = 'asset'
    KIND_RMM = 'rmm_device'
    KIND_HARDWARE = 'hardware'
    KIND_CHOICES = [
        (KIND_ASSET, 'Asset'),
        (KIND_RMM, 'RMM device'),
        (KIND_HARDWARE, 'Hardware device'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_devices')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    object_id = models.PositiveIntegerField()
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    opened_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_recent_devices'
        unique_together = [['user', 'kind', 'object_id']]
        ordering = ['-opened_at']
        indexes = [models.Index(fields=['user', '-opened_at'])]

    def __str__(self):
        return f"{self.user_id} -> {self.kind}:{self.object_id} @ {self.opened_at}"


class PageFavorite(models.Model):
    """A page the user starred from the top bar's Favorites menu or the
    command palette: a navigation destination (a module or settings page)
    or a record page (ticket, project, document, report, device).

    Records that already have a content-type favorite (passwords, assets,
    clients) keep using `Favorite`; this table holds the rest by path only.
    No label is stored: core.palette resolves every path again on each read,
    against the user's current navigation and the record's own scoping, so a
    revoked permission, a disabled module or a deleted record drops the entry
    without touching this table.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='page_favorites')
    path = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'core_page_favorites'
        unique_together = [['user', 'path']]
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user_id} * {self.path}"


class RecentPage(models.Model):
    """A page the user opened, for the top bar's Recent menu and the command
    palette. Path only (never a query string), one row per (user, path),
    capped per user by core.palette.record_recent_page. Written only after
    the page answered 200; re-checked on every read like PageFavorite.
    Devices and clients keep their own tables (RecentDevice, RecentClient).
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_pages')
    path = models.CharField(max_length=255)
    visited_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_recent_pages'
        unique_together = [['user', 'path']]
        ordering = ['-visited_at']
        indexes = [models.Index(fields=['user', '-visited_at'])]

    def __str__(self):
        return f"{self.user_id} -> {self.path} @ {self.visited_at}"


class SavedView(models.Model):
    """
    A technician's named filter set for a dense list (tickets, devices).

    `list_key` names a list in core.workspace.SAVED_VIEW_LISTS; `query` is the
    list's own query string, re-validated against that list's allowed
    parameters when saved and again when applied. A saved view is only ever a
    URL the user could type themselves: it carries no access of its own, and
    the list view scopes the rows exactly as it would for that URL.

    `is_default` (at most one per user and list) opens the list with that
    view when the user arrives with no filters of their own.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_views')
    list_key = models.CharField(max_length=40)
    name = models.CharField(max_length=60)
    query = models.CharField(max_length=1000, blank=True)
    is_default = models.BooleanField(default=False)
    # 113.19: a shared queue. Saved by someone allowed to manage shared
    # queues (core.workspace.may_manage_shared); visible to the access group
    # below, or to every MSP technician when it is empty. Sharing shares the
    # filters only: each viewer's rows and counts come from their own scope.
    shared = models.BooleanField(default=False)
    shared_group = models.ForeignKey(
        'tech_access.TechnicianGroup', on_delete=models.CASCADE, null=True, blank=True,
        related_name='shared_views',
        help_text='Shared with this access group only; empty = every technician with ticket access.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_saved_views'
        ordering = ['list_key', 'name']
        unique_together = [['user', 'list_key', 'name']]
        indexes = [models.Index(fields=['user', 'list_key'])]

    def __str__(self):
        return f"{self.user_id} {self.list_key}: {self.name}"


class DashboardRoleDefault(models.Model):
    """Phase 67: an administrator's default dashboard layout for one built-in
    role preset (core.dashboard_widgets.PRESET_KEYS). Applied to users of
    that preset who have no layout of their own. Installation-wide, so only
    superusers and MSP staff whose global role grants `roles_manage` save
    it. The layout orders and hides widgets only; every widget's own
    permission check still runs."""
    from django.conf import settings as _settings

    SIDEBAR_CHOICES = [('', 'No preference'), ('expanded', 'Expanded'), ('rail', 'Icon rail')]

    preset = models.CharField(max_length=20, unique=True)
    layout = models.JSONField(default=dict, blank=True)
    # v3.17.681 role configuration. Every one of these only narrows what the
    # widget gates and view checks already allow; none grants anything.
    disabled_widgets = models.JSONField(default=list, blank=True,
        help_text='Widget keys users of this role may not show or add.')
    disabled_actions = models.JSONField(default=list, blank=True,
        help_text='Header and quick-action keys removed for this role.')
    landing = models.CharField(max_length=300, blank=True, default='',
        help_text='Page opened after sign-in instead of the dashboard (a local path). '
                  'Used only when the user may open it.')
    sidebar_mode = models.CharField(max_length=10, blank=True, default='', choices=SIDEBAR_CHOICES,
        help_text="Default sidebar mode; a user's own choice wins.")
    updated_by = models.ForeignKey(_settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_dashboard_role_defaults'
        ordering = ['preset']

    def __str__(self):
        return f'Dashboard default: {self.preset}'


class DashboardRoleMapping(models.Model):
    """v3.17.681: which dashboard preset an MSP role uses, chosen by an
    administrator instead of the built-in seed-key rules
    (core.dashboard_widgets.preset_for_user). A role an administrator adds
    later (a dispatcher role, say) is mapped here without a code change.
    Mapping decides the default layout only; it never grants a permission,
    and customer users always get the customer preset."""
    from django.conf import settings as _settings

    role_template = models.OneToOneField('accounts.RoleTemplate', on_delete=models.CASCADE,
                                         related_name='dashboard_mapping')
    preset = models.CharField(max_length=20)
    updated_by = models.ForeignKey(_settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_dashboard_role_mappings'

    def __str__(self):
        return f'Dashboard mapping: {self.role_template_id} -> {self.preset}'


class ReadinessResult(models.Model):
    """The latest result of a slow install check (core.readiness), one row per
    key, so pages show the stored result instead of re-running the check.

    Keys: ``install`` (the composite readiness list) and
    ``default_password:<user id>`` (whether that superuser still signs in
    with the installer's password, tied to a fingerprint of the stored hash
    so a password change invalidates it). Never holds a password or secret.
    """
    key = models.CharField(max_length=100, unique=True)
    data = models.JSONField(default=dict)
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_readiness_result'

    def __str__(self):
        return f'{self.key} @ {self.checked_at:%Y-%m-%d %H:%M}'


class OffhostBackupConfig(models.Model):
    """Scheduled, encrypted backups of this install to another host
    (Phase 94.3, SR-17). One row, pk=1; see core.offhost_backup.

    Off until an administrator configures a destination, generates the backup
    key, confirms it is escrowed and switches it on. The host-key fields use
    the names netconfig.hostkeys expects, so SFTP destinations get the same
    approve-before-use pinning as network device collection.
    """
    DEST_SFTP = 'sftp'
    DEST_LOCAL = 'local'
    DESTINATION_CHOICES = [
        (DEST_SFTP, 'SFTP server'),
        (DEST_LOCAL, 'Mounted directory (NFS / SMB / removable disk)'),
    ]

    enabled = models.BooleanField(default=False)
    destination_type = models.CharField(max_length=10, choices=DESTINATION_CHOICES, default=DEST_SFTP)

    sftp_host = models.CharField(max_length=255, blank=True)
    sftp_port = models.PositiveIntegerField(default=22)
    sftp_username = models.CharField(max_length=150, blank=True)
    sftp_password = EncryptedTextField(blank=True)
    sftp_private_key = EncryptedTextField(blank=True, help_text='OpenSSH private key (encrypted)')
    sftp_path = models.CharField(max_length=500, blank=True, help_text='Remote directory')
    allow_legacy_ssh_rsa = models.BooleanField(default=False)
    host_key_type = models.CharField(max_length=40, blank=True)
    host_key = models.TextField(blank=True)
    host_key_fingerprint = models.CharField(max_length=80, blank=True)
    host_key_approved_at = models.DateTimeField(null=True, blank=True)
    host_key_approved_by = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    pending_host_key_type = models.CharField(max_length=40, blank=True)
    pending_host_key = models.TextField(blank=True)
    pending_host_key_fingerprint = models.CharField(max_length=80, blank=True)
    pending_host_key_seen_at = models.DateTimeField(null=True, blank=True)

    local_path = models.CharField(max_length=500, blank=True,
                                  help_text='A directory on another disk or a network mount')

    backup_interval_hours = models.PositiveIntegerField(default=24)
    verify_interval_days = models.PositiveIntegerField(default=7)
    keep_daily = models.PositiveIntegerField(default=7)
    keep_weekly = models.PositiveIntegerField(default=4)
    alert_after_days = models.PositiveIntegerField(default=2)

    backup_key = EncryptedTextField(blank=True, help_text='Backup encryption key (sealed with the app secret key)')
    backup_key_fingerprint = models.CharField(max_length=40, blank=True)
    backup_key_created_at = models.DateTimeField(null=True, blank=True)
    backup_key_acknowledged_at = models.DateTimeField(null=True, blank=True)
    backup_key_acknowledged_by = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    last_backup_at = models.DateTimeField(null=True, blank=True)
    last_backup_status = models.CharField(max_length=10, blank=True)
    last_backup_detail = models.TextField(blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_success_name = models.CharField(max_length=255, blank=True)
    last_verify_at = models.DateTimeField(null=True, blank=True)
    last_verify_status = models.CharField(max_length=10, blank=True)
    last_verify_detail = models.TextField(blank=True)
    last_verified_name = models.CharField(max_length=255, blank=True,
                                          help_text='Newest archive that passed verification; never pruned')
    last_verified_ok_at = models.DateTimeField(null=True, blank=True)
    backup_requested_at = models.DateTimeField(null=True, blank=True)
    verify_requested_at = models.DateTimeField(null=True, blank=True)

    # An administrator's statement that backups are made outside Clientst0r
    # (another backup product, host snapshots, ...). While off-host backups
    # are not configured or switched off, the readiness check shows this
    # statement instead of a warning; Clientst0r does not check those backups.
    external_backup_note = models.CharField(max_length=300, blank=True)
    external_backup_acknowledged_at = models.DateTimeField(null=True, blank=True)
    external_backup_acknowledged_by = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    updated_at = models.DateTimeField(auto_now=True)

    # netconfig.hostkeys audit hooks
    organization = None
    audit_object_type = 'offhost_backup'

    class Meta:
        db_table = 'core_offhost_backup_config'

    def __str__(self):
        return f'Off-host backup ({self.destination_label()})'

    @property
    def host(self):
        return self.sftp_host

    @property
    def port(self):
        return self.sftp_port

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def destination_label(self):
        if self.destination_type == self.DEST_SFTP:
            if not self.sftp_host:
                return 'SFTP, not configured'
            return f'sftp://{self.sftp_username}@{self.sftp_host}:{self.sftp_port}/{self.sftp_path.lstrip("/")}'
        return self.local_path or 'directory, not configured'

    def destination_configured(self):
        if self.destination_type == self.DEST_SFTP:
            return bool(self.sftp_host and self.sftp_username and (self.sftp_password or self.sftp_private_key))
        return bool(self.local_path)


class OffhostBackupRun(models.Model):
    """One off-host backup or restore-verification run. Never holds a secret."""
    KIND_CHOICES = [('backup', 'Backup'), ('verify', 'Restore verification')]
    STATUS_CHOICES = [('running', 'Running'), ('success', 'Success'), ('failed', 'Failed')]

    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    trigger = models.CharField(max_length=20, default='scheduler')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='running')
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    remote_name = models.CharField(max_length=255, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    key_fingerprint = models.CharField(max_length=40, blank=True)
    destination = models.CharField(max_length=600, blank=True)
    detail = models.TextField(blank=True)
    checks = models.JSONField(default=list, blank=True)
    requested_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')

    class Meta:
        db_table = 'core_offhost_backup_run'
        ordering = ['-started_at', '-id']

    def __str__(self):
        return f'{self.get_kind_display()} {self.status} @ {self.started_at:%Y-%m-%d %H:%M}'


class TrainingStepProgress(models.Model):
    """
    One step of a training path (core.training_paths, roadmap 113.11) that a
    user has ticked as done. Paths and steps are defined in code; a row whose
    step no longer exists is ignored. A user's own progress only: it grants
    nothing and nobody else reads it.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='training_progress')
    path_key = models.CharField(max_length=40)
    step_key = models.CharField(max_length=40)
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'core_training_step_progress'
        unique_together = [['user', 'path_key', 'step_key']]
        indexes = [models.Index(fields=['user', 'path_key'])]

    def __str__(self):
        return f"{self.user_id} {self.path_key}/{self.step_key}"


class OfflineDevice(models.Model):
    """A browser enrolled for offline access (roadmap 21.1).

    "Managed device" for offline pages and the offline queue: a browser that
    holds the random enrolment token (an HttpOnly cookie, only its SHA-256
    is stored here) of a row an administrator approved for that technician.
    The technician requests enrolment from Field Mode on that browser;
    a superuser approves or revokes it in Settings -> Offline access. With
    the offline mode set to "managed" only approved browsers keep pages and
    queue drafts. One enrolment per browser: a new request replaces the
    browser's token.
    """
    PENDING, APPROVED, REVOKED = 'pending', 'approved', 'revoked'
    STATUS_CHOICES = [(PENDING, 'Pending approval'), (APPROVED, 'Approved'), (REVOKED, 'Revoked')]

    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='offline_devices')
    label = models.CharField(max_length=80)
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    user_agent = models.CharField(max_length=255, blank=True, default='')
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-requested_at']

    def __str__(self):
        return f'{self.label} ({self.user}, {self.status})'


class CustomMenuLink(models.Model):
    """A link an administrator adds to the left sidebar (roadmap 113.37).

    Install-global (one MSP per install): Settings → General → Menu Links.
    The sidebar draws the enabled links the user may see in a "Links" group
    (core.menu_links); the customer portal never shows them. The URL is an
    absolute http(s) address or a path on this site starting with one "/"
    (core.menu_links.validate_menu_url); the icon is a Font Awesome class.
    Hiding a link is presentation: the target page keeps its own checks.
    """
    EVERYONE, STAFF, SUPERUSERS = 'everyone', 'staff', 'superusers'
    VISIBILITY_CHOICES = [
        (EVERYONE, 'Everyone signed in'),
        (STAFF, 'MSP staff only'),
        (SUPERUSERS, 'Superusers only'),
    ]

    name = models.CharField(max_length=60)
    url = models.CharField(max_length=2000)
    icon = models.CharField(max_length=60, default='fa-link')
    visibility = models.CharField(max_length=12, choices=VISIBILITY_CHOICES, default=STAFF)
    open_in_new_tab = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'name', 'pk']

    def __str__(self):
        return self.name

    def clean(self):
        from core.menu_links import validate_icon, validate_menu_url
        from django.core.exceptions import ValidationError
        errors = {}
        for field, check in (('url', validate_menu_url), ('icon', validate_icon)):
            try:
                setattr(self, field, check(getattr(self, field)))
            except ValidationError as exc:
                errors[field] = exc.messages
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from core.menu_links import changed
        changed()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        from core.menu_links import changed
        changed()
        return result
