"""Intelligence source registry, fetch runs and news metadata (Phase 119;
tables by 119.2, behaviour by 119.6 / 119.7 / 119.8, spec sections 8 and 24).

Install-wide (no customer): public intelligence is downloaded once and
matched locally; no customer inventory is ever sent to a provider. Every
source starts disabled (consent to outbound traffic, PROGRAM section 7), keeps
its own poll interval, rate limit and checkpoint, and records its last attempt
and last success so a failed or stale source never implies a secure customer.

News is metadata only (owner rule): headline, short sanitized summary, dates,
link and source; never a full article copy.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from vault.secret_fields import EncryptedTextField

SOURCE_KINDS = (
    ('vuln_catalog', 'Vulnerability catalog'), ('exploitation', 'Known exploitation'),
    ('scoring', 'Exploit prediction scoring'), ('ecosystem', 'Ecosystem advisories'),
    ('vendor', 'Vendor advisories'), ('cert', 'CERT / CSIRT advisories'), ('news', 'Security news'),
    ('lifecycle', 'Product lifecycle'), ('custom', 'Custom feed'), ('taxii', 'TAXII collection'),
)
AUTH_MODES = (('none', 'No authentication'), ('api_key', 'API key header'), ('bearer', 'Bearer token'),
              ('basic', 'Basic authentication'))
TRUST_LEVELS = (('authoritative', 'Authoritative'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low'))
FETCH_TRIGGERS = (('scheduler', 'Scheduler'), ('manual', 'Run now'), ('backfill', 'Backfill'))


class IntelSource(models.Model):
    key = models.SlugField(max_length=60, unique=True)
    label = models.CharField(max_length=160)
    kind = models.CharField(max_length=14, choices=SOURCE_KINDS)
    category = models.CharField(max_length=60, blank=True)
    url = models.URLField(max_length=500, help_text='Endpoint or feed URL (fetched through the safe client).')
    auth_mode = models.CharField(max_length=10, choices=AUTH_MODES, default='none')
    credential = EncryptedTextField(blank=True, default='', help_text='API key or token (stored encrypted).')
    enabled = models.BooleanField(default=False, help_text='Off until an administrator turns it on.')
    trust_level = models.CharField(max_length=14, choices=TRUST_LEVELS, default='medium')
    priority = models.SmallIntegerField(default=100, help_text='Lower wins when sources disagree (119.9).')
    poll_interval_minutes = models.PositiveIntegerField(
        default=360, validators=[MinValueValidator(5), MaxValueValidator(60 * 24 * 31)])
    rate_limit_per_minute = models.PositiveIntegerField(null=True, blank=True)
    terms_url = models.URLField(max_length=500, blank=True, help_text='Licence or terms of use.')
    licence = models.CharField(max_length=120, blank=True)
    attribution = models.CharField(max_length=300, blank=True, help_text='Attribution text shown with the data.')
    checkpoint = models.JSONField(default=dict, blank=True,
                                  help_text='Incremental position: cursor, last-modified, ETag.')
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, help_text='Redacted; never a credential.')
    consecutive_failures = models.PositiveIntegerField(default=0)
    rate_limited_until = models.DateTimeField(null=True, blank=True)
    imported_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    is_builtin = models.BooleanField(default=False)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['priority', 'label']
        indexes = [models.Index(fields=['enabled', 'kind'], name='te_isrc_enabled_kind')]

    def __str__(self):
        return self.label

    def is_stale(self, now=None):
        """No success within three poll intervals (or never) = stale."""
        from datetime import timedelta

        from django.utils import timezone
        if self.last_success_at is None:
            return True
        return self.last_success_at < (now or timezone.now()) - timedelta(minutes=3 * self.poll_interval_minutes)


class IntelFetchRun(models.Model):
    source = models.ForeignKey(IntelSource, on_delete=models.CASCADE, related_name='runs')
    trigger = models.CharField(max_length=10, choices=FETCH_TRIGGERS, default='scheduler')
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    ok = models.BooleanField(null=True, help_text='Empty while running.')
    records_in = models.PositiveIntegerField(default=0)
    records_new = models.PositiveIntegerField(default=0)
    records_updated = models.PositiveIntegerField(default=0)
    records_failed = models.PositiveIntegerField(default=0)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    rate_limited_until = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True, help_text='Redacted.')
    checkpoint_before = models.JSONField(default=dict, blank=True)
    checkpoint_after = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-started_at', '-pk']
        indexes = [models.Index(fields=['source', '-started_at'], name='te_ifr_source_time'),
                   models.Index(fields=['ok', '-started_at'], name='te_ifr_ok_time')]

    def __str__(self):
        return f'{self.source_id} {self.started_at:%Y-%m-%d %H:%M}'


class NewsItem(models.Model):
    source = models.ForeignKey(IntelSource, on_delete=models.CASCADE, related_name='news')
    guid = models.CharField(max_length=300, help_text='Feed item id (or a hash of its link).')
    url = models.URLField(max_length=1000)
    headline = models.CharField(max_length=500)
    summary = models.TextField(blank=True, help_text='As published in the feed: sanitized plain text, truncated.')
    published_at = models.DateTimeField(null=True, blank=True)
    source_updated_at = models.DateTimeField(null=True, blank=True)
    fetched_at = models.DateTimeField(auto_now_add=True)
    threat = models.ForeignKey('threat_exposure.Threat', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='news', help_text='Cluster: the threat this story is about.')
    cluster_key = models.CharField(max_length=64, blank=True, db_index=True,
                                   help_text='Duplicate stories share a key and never add risk twice.')
    cve_ids = models.JSONField(default=list, blank=True)
    tags = models.JSONField(default=list, blank=True)
    is_hidden = models.BooleanField(default=False)

    class Meta:
        ordering = ['-published_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['source', 'guid'], name='te_news_source_guid')]
        indexes = [models.Index(fields=['-published_at'], name='te_news_published'),
                   models.Index(fields=['threat', '-published_at'], name='te_news_threat'),
                   models.Index(fields=['fetched_at'], name='te_news_fetched')]  # 119.29 retention

    def __str__(self):
        return self.headline
