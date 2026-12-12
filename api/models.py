"""
API models - API keys with hashing
"""
import secrets
import hmac
import hashlib
from django.db import models
from django.contrib.auth.models import User
from django.conf import settings
from core.models import Organization, BaseModel
from accounts.models import Role


# Prefix for newly issued keys. Older keys start with the
# old product name (``itdocs_live_``) and keep working: a key is looked up by
# the HMAC of the whole plaintext, never by its prefix, so the prefix carries
# no meaning for verification.
API_KEY_PREFIX = 'cst_live_'
LEGACY_API_KEY_PREFIXES = ('itdocs_live_',)


def generate_api_key():
    """
    Generate a random API key.
    Format: cst_live_<32 random bytes hex>
    """
    random_part = secrets.token_hex(32)
    return f"{API_KEY_PREFIX}{random_part}"


def hash_api_key(api_key):
    """
    Hash API key using HMAC-SHA256 with server secret.
    """
    secret = settings.API_KEY_SECRET.encode('utf-8')
    key_bytes = api_key.encode('utf-8')
    return hmac.new(secret, key_bytes, hashlib.sha256).hexdigest()


def get_key_prefix(api_key):
    """
    Extract prefix from API key for identification.
    Returns first 12 characters.
    """
    return api_key[:12] if len(api_key) >= 12 else api_key


class APIKeyScope(models.TextChoices):
    """
    Multi-organization reach of an API key (issue #134).

    - SINGLE      (default, legacy): the key may only ever read/write its
      home `organization`. 100% backward-compatible — every key that
      existed before this field was added is SINGLE.
    - DESCENDANTS: the home organization plus any sub-location under it via
      the `Organization.parent` hierarchy (Phase 18).
    - ALL:         every organization the key's *owner* is entitled to —
      all active orgs for an MSP staff user / superuser, or the owner's
      active memberships for a regular org user. This is the
      single-pane-of-glass / multi-client mode.

    A key's effective reach is always bounded by what its owner can already
    access; the scope never grants access the user themselves lacks.
    """
    SINGLE = 'single', 'Single organization'
    DESCENDANTS = 'descendants', 'Organization + sub-locations'
    ALL = 'all', 'All accessible organizations'


class APIKey(BaseModel):
    """
    API key for programmatic access.
    Key is hashed using HMAC-SHA256 and only prefix is stored in plaintext.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='api_keys')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='api_keys')
    name = models.CharField(max_length=100, help_text="Descriptive name for this API key")

    # Only store hashed key and prefix
    key_hash = models.CharField(max_length=64, unique=True, db_index=True)
    key_prefix = models.CharField(max_length=20)

    # Permissions
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.READONLY)

    # Multi-org reach (issue #134). Defaults to SINGLE so existing keys are
    # unchanged.
    scope = models.CharField(
        max_length=20, choices=APIKeyScope.choices, default=APIKeyScope.SINGLE,
        help_text="Which organizations this key can address",
    )

    # Per-resource scopes (roadmap 51.85, api/resources.py): None means
    # unrestricted, which every key made before keeps until its resources
    # are edited; otherwise {resource: 'read' | 'write'} and anything not
    # listed is refused. Narrows only: level and organization reach still apply.
    resource_scopes = models.JSONField(
        null=True, blank=True, default=None,
        help_text="Resources this key may use; empty means unrestricted (keys made before 51.85)")

    # Status
    is_active = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_used_ip = models.GenericIPAddressField(null=True, blank=True)

    # Lifecycle (v3.17.714, roadmap 81.4). No expiry and no own limit keep the
    # behaviour of keys made before.
    expires_at = models.DateTimeField(
        null=True, blank=True, help_text="The key stops working at this time")
    rate_limit_per_minute = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Requests per minute for this key; empty uses the standard API limits")
    rotated_from = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='rotated_to',
        help_text="The key this one replaced")
    rotated_at = models.DateTimeField(null=True, blank=True,
                                      help_text="When this key was replaced by a new one")
    # Mutual TLS (v3.17.718, roadmap 81.8): when set, requests with this key
    # must present this client certificate, verified by a trusted proxy.
    client_cert_sha256 = models.CharField(
        max_length=64, blank=True, default='',
        help_text="SHA-256 fingerprint of the client certificate this key requires")
    # Concurrency limit (v3.17.885, roadmap 81.4): at most this many requests
    # with this key in flight at once, counted across every worker through
    # APIKeyLease rows (api/concurrency.py). Empty means no own limit.
    max_concurrent_requests = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Requests with this key allowed in flight at once; empty means no limit")

    # Who switched the key off, and when (117.9). A key its owner switched
    # off may be switched on again by the owner; a key switched off by an
    # administrator, by offboarding or by any other path (no one recorded)
    # only by someone who manages the customer's keys.
    deactivated_at = models.DateTimeField(null=True, blank=True)
    deactivated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='+')

    # Review of a key left unrestricted (51.92, api/legacy_keys.py): an
    # administrator confirmed it should keep every resource for now. Due
    # again after APIKeyPolicy.review_days. Empty means never reviewed.
    scope_reviewed_at = models.DateTimeField(null=True, blank=True)
    scope_reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                          related_name='+')
    scope_review_note = models.CharField(max_length=500, blank=True, default='')

    class Meta:
        db_table = 'api_keys'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.key_prefix}...)"

    @property
    def is_expired(self):
        from django.utils import timezone
        return bool(self.expires_at and self.expires_at <= timezone.now())

    @property
    def resource_scope_summary(self):
        """[(label, access)] for a key limited to resources; [] when unrestricted."""
        from .resources import summary
        return summary(self.resource_scopes)

    @property
    def expires_soon(self):
        """Within 14 days of expiry (and not yet expired)."""
        from datetime import timedelta
        from django.utils import timezone
        return bool(self.expires_at and not self.is_expired
                    and self.expires_at <= timezone.now() + timedelta(days=14))

    @classmethod
    def create_key(cls, organization, user, name, role=Role.READONLY,
                   scope=APIKeyScope.SINGLE, resource_scopes=None):
        """
        Create new API key and return the plaintext key (only time it's available).
        Returns tuple: (api_key_object, plaintext_key)
        """
        plaintext_key = generate_api_key()
        key_hash = hash_api_key(plaintext_key)
        key_prefix = get_key_prefix(plaintext_key)

        api_key = cls.objects.create(
            organization=organization,
            user=user,
            name=name,
            key_hash=key_hash,
            key_prefix=key_prefix,
            role=role,
            scope=scope,
            resource_scopes=resource_scopes,
        )

        return api_key, plaintext_key

    @classmethod
    def verify_key(cls, plaintext_key):
        """
        Verify API key and return APIKey object if valid.
        Returns None if invalid. Uses timing-safe comparison to prevent
        timing-based enumeration of valid key hashes.
        """
        import hmac as _hmac
        key_hash = hash_api_key(plaintext_key)
        try:
            api_key = cls.objects.select_related('organization', 'user').get(
                key_hash=key_hash,
                is_active=True,
                user__is_active=True,
            )
            return api_key
        except cls.DoesNotExist:
            # Constant-time pad to prevent timing side-channel on hash lookup
            _hmac.compare_digest(key_hash, 'x' * len(key_hash))
            return None


class APIKeyUsage(models.Model):
    """What an unrestricted (legacy) key is used for (51.92): one row per
    key, route pattern and access (read / write), with a counter and the
    last caller's address and user agent. Route patterns only (never the
    query string, body, headers or the key), so the rows stay few and hold
    no secrets. Used to suggest resource scopes when the key is limited."""
    ACCESS_CHOICES = (('read', 'Read'), ('write', 'Write'))

    api_key = models.ForeignKey(APIKey, on_delete=models.CASCADE, related_name='usage')
    route = models.CharField(max_length=200)
    resource = models.CharField(max_length=40, blank=True, default='',
                                help_text='Resource the route declares; empty when it declares none')
    access = models.CharField(max_length=5, choices=ACCESS_CHOICES)
    count = models.PositiveBigIntegerField(default=0)
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    last_user_agent = models.CharField(max_length=200, blank=True, default='')

    class Meta:
        db_table = 'api_key_usage'
        constraints = [models.UniqueConstraint(fields=['api_key', 'route', 'access'],
                                               name='api_key_usage_unique_route')]
        ordering = ['-last_seen_at']

    def __str__(self):
        return f'{self.api_key_id} {self.access} {self.route}'


class APIKeyPolicy(models.Model):
    """Install-wide rules for unrestricted (legacy) API keys (51.92). One
    row (pk=1). Retirement is off by default: nothing is refused until an
    administrator chooses a date."""
    RETIRE_OFF = 'off'
    RETIRE_WARN = 'warn'
    RETIRE_SCHEDULED = 'retire'
    RETIRE_CHOICES = (
        (RETIRE_OFF, 'Off: unrestricted keys keep working'),
        (RETIRE_WARN, 'Warn only: keys keep working, every call carries a warning'),
        (RETIRE_SCHEDULED, 'Retire on a date: warn until then, refuse from that date'),
    )

    review_days = models.PositiveIntegerField(
        default=90, help_text='An unrestricted key needs a review this many days after the last one')
    retirement_mode = models.CharField(max_length=10, choices=RETIRE_CHOICES, default=RETIRE_OFF)
    retire_on = models.DateField(null=True, blank=True,
                                 help_text='From this day unrestricted keys are refused (retire mode)')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        db_table = 'api_key_policy'

    def __str__(self):
        return 'API key policy'

    @classmethod
    def get(cls):
        obj = cls.objects.filter(pk=1).first()
        return obj if obj is not None else cls(pk=1)


class APIKeyLease(models.Model):
    """One in-flight request with an API key that has a concurrency limit.

    Shared across application workers through the database because the
    default cache is per process. A row is deleted when the request ends;
    a worker that dies mid-request leaves a row that stops counting at
    ``expires_at`` (see api/concurrency.py for the trade-off)."""
    api_key = models.ForeignKey(APIKey, on_delete=models.CASCADE, related_name='leases')
    acquired_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'api_key_leases'
        indexes = [models.Index(fields=['api_key', 'expires_at'])]

    def __str__(self):
        return f'lease {self.pk} for key {self.api_key_id}'
