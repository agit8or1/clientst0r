"""Snyk scans, firewall settings, rules and log, the secure note access log, Security Center exceptions.

core.models.security: moved verbatim from core/models.py (roadmap 153.71).
"""
from django.db import models
from django.utils import timezone
from .base import BaseModel, SecureNote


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
    # 59.19: scans started from the browser are queued rows (status pending)
    # that a worker claims with a lease (core.snyk_queue); a scan whose worker
    # died is run again once the lease ran out.
    claimed_until = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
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
        Compare this scan's vulnerabilities with the previous completed scan of the same type.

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
            scan_type=self.scan_type,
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

    # Only used while the local country database is missing (157.10).
    geoip_online_lookup = models.BooleanField(
        default=True,
        help_text='Ask DB-IP online (encrypted) for the country of a visitor while the local country database is missing'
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


class SecurityCheckException(models.Model):
    """An accepted Security Center result (core.security_center): one check, a
    reason, an owner who answers for it and an end date.

    It never changes what the check reports; the result only stops counting as
    open. It ends by itself at ``expires_at``, when an administrator ends it,
    or when the owner is no longer an active administrator. Rows are kept as
    history and never deleted by the application."""
    check_id = models.CharField(max_length=60, db_index=True)
    reason = models.TextField(max_length=500)
    owner = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='+')
    owner_name = models.CharField(max_length=150, help_text='Kept when the account is deleted')
    state_at_start = models.CharField(max_length=20)
    observed_at_start = models.CharField(max_length=600, blank=True)
    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='+')
    created_by_name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    ended_by_name = models.CharField(max_length=150, blank=True)

    class Meta:
        db_table = 'core_security_check_exceptions'
        ordering = ['-created_at', '-pk']

    def __str__(self):
        return f'{self.check_id} until {self.expires_at:%Y-%m-%d}'

    def status(self, now=None):
        """active, ended, expired or no_owner."""
        if self.ended_at:
            return 'ended'
        if self.expires_at <= (now or timezone.now()):
            return 'expired'
        if self.owner is None or not (self.owner.is_active and self.owner.is_superuser):
            return 'no_owner'
        return 'active'

    STATUS_LABELS = {'active': 'Active', 'ended': 'Ended', 'expired': 'Expired',  # noqa: RUF012
                     'no_owner': 'Not counted: the owner is no longer an active administrator'}

    @property
    def status_label(self):
        return self.STATUS_LABELS[self.status()]
