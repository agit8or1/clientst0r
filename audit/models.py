"""
Audit models - Comprehensive audit logging
"""
from django.conf import settings
from django.db import models
from django.contrib.auth.models import User
from core.models import Organization, BaseModel
from vault.secret_fields import EncryptedTextField


class AuditLog(models.Model):
    """
    Audit log for all significant actions.
    Records who/what/when/where/how.
    """
    ACTION_TYPES = [
        ('create', 'Create'),
        ('read', 'Read'),
        ('update', 'Update'),
        ('delete', 'Delete'),
        ('login', 'Login'),
        ('logout', 'Logout'),
        ('login_failed', 'Login Failed'),
        ('api_call', 'API Call'),
        ('sync', 'PSA Sync'),
        ('export', 'Export'),
        ('import', 'Import'),
    ]

    # Who
    # Roadmap 117.75: like `organization` below, deleting a user leaves the
    # entry untouched (id kept, no database constraint): the row is sealed
    # into the hash chain, and SET NULL would make it read as altered.
    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_constraint=False,
                             null=True, blank=True, related_name='audit_logs')
    username = models.CharField(max_length=150, blank=True)  # Store username in case user is deleted

    # What
    action = models.CharField(max_length=50, choices=ACTION_TYPES)
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    object_repr = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)

    # Where
    # Roadmap 117.75: deleting a customer leaves its entries untouched, with
    # the customer's id still recorded (no database constraint, no SET NULL):
    # the entries are sealed into the hash chain below, and rewriting their
    # organization would make the chain report them as altered.
    organization = models.ForeignKey(Organization, on_delete=models.DO_NOTHING, db_constraint=False,
                                     null=True, blank=True, related_name='audit_logs')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    path = models.CharField(max_length=500, blank=True)

    # When
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    # Additional context
    extra_data = models.JSONField(default=dict, blank=True)
    success = models.BooleanField(default=True)

    # Tamper evidence (audit.chain, SR-07): set when the row is sealed into
    # the keyed hash chain, a few minutes after it is written. chain_mac is
    # HMAC(previous mac + canonical row) under a key derived from
    # APP_MASTER_KEY; chain_kid names that key.
    chain_seq = models.BigIntegerField(null=True, blank=True, unique=True)
    chain_mac = models.CharField(max_length=64, blank=True)
    chain_kid = models.CharField(max_length=16, blank=True)

    class Meta:
        db_table = 'audit_logs'
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['organization', '-timestamp']),
            models.Index(fields=['user', '-timestamp']),
            models.Index(fields=['action', '-timestamp']),
            models.Index(fields=['object_type', 'object_id']),
        ]

    def __str__(self):
        return f"{self.username} - {self.action} - {self.object_type}:{self.object_id} at {self.timestamp}"

    def save(self, *args, **kwargs):
        # New rows only: a sealed row's MAC covers its stored bytes (audit.chain).
        adding = self._state.adding and self.pk is None
        if adding:
            from .redaction import redact_entry
            redact_entry(self)
            if self.user_id and not self.username:
                self.username = getattr(self.user, 'username', '') or ''
            if isinstance(self.extra_data, dict) and 'correlation_id' not in self.extra_data:
                from .guard import correlation_id
                cid = correlation_id()
                if cid:
                    self.extra_data = dict(self.extra_data, correlation_id=cid)
        # Inside an audited change (audit.guard, 117.50) the write is required.
        from .guard import store_entry
        store_entry(lambda: super(AuditLog, self).save(*args, **kwargs), adding=adding)
        if adding:
            from .health import after_successful_write
            after_successful_write()

    def get_object_url(self):
        """
        Generate URL for the logged object based on object_type and object_id.
        Returns None if URL cannot be generated.
        """
        from django.urls import reverse, NoReverseMatch

        if not self.object_type or not self.object_id:
            return None

        # Map object types to URL patterns
        url_mapping = {
            'password': ('vault:password_detail', 'pk'),
            'asset': ('assets:asset_detail', 'pk'),
            'document': ('docs:document_detail', 'slug'),  # Note: documents use slug
            'websitemonitor': ('monitoring:website_monitor_detail', 'pk'),
            'expiration': ('monitoring:expiration_detail', 'pk'),
            'process': ('processes:process_detail', 'pk'),
            'diagram': ('docs:diagram_detail', 'pk'),
            'globalknowledge': ('docs:global_kb_detail', 'pk'),
        }

        obj_type_lower = self.object_type.lower()
        if obj_type_lower in url_mapping:
            url_name, param_name = url_mapping[obj_type_lower]
            try:
                return reverse(url_name, kwargs={param_name: self.object_id})
            except NoReverseMatch:
                return None

        return None

    @classmethod
    def log(cls, user, action, organization=None, object_type='', object_id=None, object_repr='',
            description='', ip_address=None, user_agent='', path='', extra_data=None, success=True):
        """
        Helper method to create audit log entry.
        """
        return cls.objects.create(
            user=user,
            username=user.username if user else '',
            action=action,
            object_type=object_type,
            object_id=object_id,
            object_repr=object_repr,
            description=description,
            organization=organization,
            ip_address=ip_address,
            user_agent=user_agent,
            path=path,
            extra_data=extra_data or {},
            success=success
        )


class AuditChainState(models.Model):
    """The audit chain's bookkeeping (a single row, pk=1).

    ``base_*`` is where the chain starts: the last row removed by a
    retention clean-up (0 / '' before any). ``head_*`` is the last sealed
    row. Verification walks base -> head and must find every sequence number
    and every MAC."""
    base_seq = models.BigIntegerField(default=0)
    base_mac = models.CharField(max_length=64, blank=True)
    head_seq = models.BigIntegerField(default=0)
    head_mac = models.CharField(max_length=64, blank=True)
    sealed_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verify_ok = models.BooleanField(null=True)
    verify_detail = models.TextField(blank=True)
    # 151.8 (WP-11): the first sequence number the last check found broken,
    # what it checked (entries, per key), and whether the chain has started
    # using an audit key from the vault root key file (then sealing never
    # falls back to the APP_MASTER_KEY-derived key).
    first_broken_seq = models.BigIntegerField(null=True, blank=True)
    verify_summary = models.JSONField(default=dict, blank=True)
    root_key_required = models.BooleanField(default=False)

    class Meta:
        db_table = 'audit_chain_state'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class AuditShipTarget(models.Model):
    """An external copy of the audit chain (roadmap 94.1).

    Every sealed entry is sent, in chain order and with its sequence number
    and MAC, to a store Clientst0r can write to but not delete from: a syslog
    collector over TLS or an HTTPS log endpoint. The receiver can see a gap
    (a missing sequence number) and, with the chain key, check every MAC.
    Shipping runs from the scheduler (audit.shipping.tick), never on a page
    render; ``shipped_through_seq`` is the last sequence number the
    destination accepted."""
    SYSLOG, HTTPS = 'syslog_tls', 'https'
    KINDS = [(SYSLOG, 'Syslog over TLS (RFC 5424 / 5425)'), (HTTPS, 'HTTPS endpoint')]
    NDJSON, SPLUNK_HEC = 'ndjson', 'splunk_hec'
    FORMATS = [(NDJSON, 'JSON lines, Authorization: Bearer'), (SPLUNK_HEC, 'Splunk HTTP Event Collector')]

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=KINDS)
    host = models.CharField(max_length=255, blank=True, help_text='Syslog collector host name')
    port = models.PositiveIntegerField(default=6514)
    url = models.URLField(max_length=500, blank=True, help_text='HTTPS endpoint')
    http_format = models.CharField(max_length=20, choices=FORMATS, default=NDJSON)
    token = EncryptedTextField(blank=True, default='', help_text='Bearer / HEC token (stored encrypted)')
    ca_pem = models.TextField(blank=True, help_text='Extra CA certificate (PEM) for a private collector')
    enabled = models.BooleanField(default=True)

    shipped_through_seq = models.BigIntegerField(default=0)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    failures = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'audit_ship_targets'
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def destination(self):
        return f'{self.host}:{self.port}' if self.kind == self.SYSLOG else self.url


class AuditRetentionPolicy(models.Model):
    """How long one class of audit entry is kept at least (roadmap 151.8).

    A retention clean-up (audit.chain.prune_before, from Maintenance or
    ``manage.py audit_chain prune``) removes entries oldest-first and stops at
    the first entry still inside its class's period, so the chain keeps
    verifying. Classes and defaults are in audit.retention.CLASSES; a class
    without a row uses its default."""
    action_class = models.CharField(max_length=40, unique=True)
    keep_days = models.PositiveIntegerField()
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'audit_retention_policies'
        ordering = ['action_class']

    def __str__(self):
        return f'{self.action_class}: {self.keep_days} days'
