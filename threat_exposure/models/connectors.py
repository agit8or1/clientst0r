"""Generic connectors and the import builder (Phase 119; tables by 119.2,
behaviour by 119.20 / 119.21 / 119.23; spec section 5).

A connector is read-only: it pulls or receives records and writes
append-only observations (inventory, advisories, news). Mapping is data
(field -> target with a transform chain from a fixed list, never code).
Credentials and webhook secrets are encrypted; a private endpoint needs an
explicit allowed host and the safe client's policy (119.4 / 119.21).
`organization` empty = MSP-wide connector (customer mapping rules decide each
record's customer); set = a customer-specific connector.
"""
from django.conf import settings
from django.db import models

from vault.secret_fields import EncryptedTextField

from .feeds import AUTH_MODES

CONNECTOR_KINDS = (('file', 'File import'), ('rest', 'REST pull'), ('webhook', 'Webhook receiver'),
                   ('rss', 'RSS / Atom'), ('taxii', 'TAXII'), ('api', 'Ingestion API'),   # api: 119.22
                   ('alerts', 'Existing security alert receivers'))   # alerts: 119.21 (connectors.alerts_source)
CONNECTOR_TARGETS = (('inventory', 'Technology inventory'), ('advisory', 'Advisories'),
                     ('news', 'News'), ('threat', 'Threat records'), ('scanner', 'Scanner findings'))
RUN_STATUSES = (('pending', 'Pending'), ('running', 'Running'), ('succeeded', 'Succeeded'),
                ('partial', 'Partly succeeded'), ('failed', 'Failed'))


class MappingTemplate(models.Model):
    key = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=8, choices=CONNECTOR_KINDS, default='file')
    target = models.CharField(max_length=10, choices=CONNECTOR_TARGETS, default='inventory')
    file_format = models.CharField(max_length=10, blank=True, help_text='csv, xlsx, json or xml.')
    mapping = models.JSONField(default=dict, blank=True)
    is_builtin = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ConnectorDefinition(models.Model):
    key = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=160)
    kind = models.CharField(max_length=8, choices=CONNECTOR_KINDS)
    target = models.CharField(max_length=10, choices=CONNECTOR_TARGETS, default='inventory')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Empty = MSP-wide connector.')
    auth_mode = models.CharField(max_length=10, choices=AUTH_MODES, default='none')
    credential = EncryptedTextField(blank=True, default='', help_text='Stored encrypted.')
    webhook_secret = EncryptedTextField(blank=True, default='', help_text='Signing secret (stored encrypted).')
    base_url = models.URLField(max_length=500, blank=True)
    allowed_host = models.CharField(max_length=255, blank=True,
                                    help_text='The only host requests may reach (private hosts need approval).')
    schedule_minutes = models.PositiveIntegerField(null=True, blank=True, help_text='Empty = manual only.')
    mapping_template = models.ForeignKey(MappingTemplate, on_delete=models.SET_NULL, null=True, blank=True,
                                         related_name='connectors')
    mapping = models.JSONField(default=dict, blank=True)
    customer_mapping = models.JSONField(default=dict, blank=True, help_text='Rules: record field -> customer.')
    asset_mapping = models.JSONField(default=dict, blank=True, help_text='Rules: record field -> asset.')
    enabled = models.BooleanField(default=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    checkpoint = models.JSONField(default=dict, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, help_text='Redacted.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # --- 119.21 REST pull and webhook receiver (migration 0015_connectors_rest) ---
    options = models.JSONField(default=dict, blank=True,
                               help_text='REST request / pagination / extraction or webhook verification settings '
                                         '(connectors.rest / connectors.webhook validate them).')
    consecutive_failures = models.PositiveIntegerField(default=0)
    webhook_token_hash = models.CharField(max_length=64, blank=True, db_index=True,
                                          help_text='SHA-256 of the receiver URL token (the token is shown once).')
    webhook_received_total = models.PositiveIntegerField(default=0)
    webhook_refused_total = models.PositiveIntegerField(default=0)
    webhook_last_received_at = models.DateTimeField(null=True, blank=True)
    webhook_last_refusal = models.CharField(max_length=200, blank=True,
                                            help_text='Time and reason of the last refused delivery (no payload).')

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['enabled', 'kind'], name='te_conn_enabled_kind')]

    def __str__(self):
        return self.name


class ImportRun(models.Model):
    connector = models.ForeignKey(ConnectorDefinition, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='runs')
    template = models.ForeignKey(MappingTemplate, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Set for a customer-specific run.')
    kind = models.CharField(max_length=8, choices=CONNECTOR_KINDS, default='file')
    file_name = models.CharField(max_length=255, blank=True)
    file_sha256 = models.CharField(max_length=64, blank=True)
    dry_run = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=RUN_STATUSES, default='pending')
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    rows_total = models.PositiveIntegerField(default=0)
    rows_created = models.PositiveIntegerField(default=0)
    rows_updated = models.PositiveIntegerField(default=0)
    rows_skipped = models.PositiveIntegerField(default=0)
    rows_duplicate = models.PositiveIntegerField(default=0)
    rows_failed = models.PositiveIntegerField(default=0)
    checkpoint = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True, help_text='Redacted.')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['connector', '-created_at'], name='te_imprun_conn_time'),
                   models.Index(fields=['file_sha256'], name='te_imprun_sha'),
                   models.Index(fields=['status', 'created_at'], name='te_imprun_status_time')]  # 119.29

    def __str__(self):
        return f'{self.kind} {self.file_name or self.connector_id} {self.status}'


class ImportRowError(models.Model):
    run = models.ForeignKey(ImportRun, on_delete=models.CASCADE, related_name='row_errors')
    row_number = models.PositiveIntegerField()
    field = models.CharField(max_length=120, blank=True)
    message = models.CharField(max_length=500)
    raw_excerpt = models.CharField(max_length=500, blank=True, help_text='Redacted and truncated.')

    class Meta:
        ordering = ['run', 'row_number', 'pk']
        indexes = [models.Index(fields=['run', 'row_number'], name='te_imperr_run_row')]

    def __str__(self):
        return f'row {self.row_number}: {self.message}'


# --- 119.22 ingestion API and 119.23 scanner findings (migration 0019_ti_ingest) -------------------------

class IngestionRequest(models.Model):
    """One accepted ingestion API call, kept for idempotency (119.22): the
    same `Idempotency-Key` on the same source returns the stored response
    (the same body) or is refused (a different body). Never the body itself:
    only its SHA-256 and the response counts. Rows older than the retention
    are removed by `prune_ingestion_requests` (ti_connectors runner)."""
    connector = models.ForeignKey(ConnectorDefinition, on_delete=models.CASCADE, related_name='ingestion_requests')
    api_key_id_ref = models.PositiveIntegerField(null=True, blank=True, help_text='The API key (id only).')
    idempotency_key = models.CharField(max_length=100)
    body_sha256 = models.CharField(max_length=64)
    endpoint = models.CharField(max_length=20)
    status_code = models.PositiveSmallIntegerField(default=200)
    response = models.JSONField(default=dict, blank=True)
    run = models.ForeignKey(ImportRun, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['connector', 'idempotency_key'],
                                               name='te_ingest_conn_idem')]
        indexes = [models.Index(fields=['created_at'], name='te_ingest_created')]

    def __str__(self):
        return f'{self.connector_id} {self.idempotency_key}'


FINDING_SEVERITIES = (('critical', 'Critical'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low'),
                      ('info', 'Informational'))
FINDING_STATES = (('open', 'Open'), ('resolved', 'No longer reported'))


class ScannerFinding(models.Model):
    """A vulnerability a scanner reported on one host of one customer
    (119.23), imported from a scanner export file. Keyed per customer,
    import source, host, check id and port; a later complete export of the
    same source marks findings it no longer contains as no longer reported
    (kept, never deleted). Open findings naming a CVE are correlation
    evidence (ti_impact, 119.23): potentially affected at most, never a
    confirmation by themselves."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    connector = models.ForeignKey(ConnectorDefinition, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='scanner_findings')
    source_key = models.CharField(max_length=60, help_text='Import source key (findings of one source).')
    scanner = models.CharField(max_length=40, blank=True, help_text='Export format, e.g. nessus, greenbone.')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    host = models.CharField(max_length=255, help_text='Host name or address as the scanner reported it.')
    ip_address = models.CharField(max_length=64, blank=True)
    port = models.CharField(max_length=40, blank=True)
    check_id = models.CharField(max_length=120, help_text='Plugin / QID / NVT / vulnerability id.')
    title = models.CharField(max_length=500)
    severity = models.CharField(max_length=10, choices=FINDING_SEVERITIES, default='info')
    cvss_score = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    cve_ids = models.JSONField(default=list, blank=True)
    solution = models.TextField(blank=True)
    operating_system = models.CharField(max_length=300, blank=True)
    state = models.CharField(max_length=10, choices=FINDING_STATES, default='open')
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    run = models.ForeignKey(ImportRun, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['organization', 'state', '-cvss_score', 'host']
        constraints = [models.UniqueConstraint(fields=['organization', 'source_key', 'host', 'check_id', 'port'],
                                               name='te_scanfind_key')]
        indexes = [models.Index(fields=['organization', 'state', 'severity'], name='te_scanfind_org_state')]

    def __str__(self):
        return f'{self.host}: {self.title}'
