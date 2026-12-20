"""Organizations (customers), beta tester and consult requests, support ratings.

core.models.organization: moved verbatim from core/models.py (roadmap 153.71).
"""
from django.db import models
from vault.secret_fields import EncryptedTextField
from django.utils.text import slugify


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
