"""Distributor, accounting, payment, warranty and tax connections, with the accounting records and webhook events.

integrations.models.commerce: moved verbatim from integrations/models.py (roadmap 153.71).
"""
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from vault.secret_fields import SealedTextField, hash_token
from ..portal_links import portal_url_field
from .connections import ConnectionOwnership, OWNER_HELP


# ---------------------------------------------------------------------------
# Distributor connections (Workstream 8)
# ---------------------------------------------------------------------------

class DistributorConnection(ConnectionOwnership, BaseModel):
    """
    Distributor catalog/pricing connection per organization. Distinct
    from PSAConnection (different methods — distributors return product
    catalog, pricing, stock, orders; not tickets).
    """
    PROVIDER_TYPES = [
        ('ingram_xvantage', 'Ingram Micro Xvantage'),
        ('synnex', 'TD Synnex'),
        ('d_and_h', 'D&H Distributing'),
        ('scansource', 'ScanSource'),
        ('pax8', 'Pax8'),
        ('qbs', 'QBS Software'),
        ('westcoast', 'Westcoast'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name='distributor_connections',
                                     null=True, blank=True, help_text=OWNER_HELP)
    provider_type = models.CharField(max_length=50, choices=PROVIDER_TYPES)
    name = models.CharField(max_length=255)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()

    base_url = models.URLField(max_length=500, blank=True,
        help_text='Optional — defaults to the provider\'s production endpoint')
    # 73.3: which of the distributor's environments the API paths address.
    # Ingram Micro serves its sandbox under /sandbox on the same host; the
    # adapter used to call the sandbox paths whatever was configured.
    ENVIRONMENT_CHOICES = [
        ('production', 'Production'),
        ('sandbox', 'Sandbox'),
    ]
    api_environment = models.CharField(
        max_length=12, choices=ENVIRONMENT_CHOICES, default='production',
        help_text='Production places real orders; sandbox uses the distributor\'s test environment.')
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True,
        help_text='Encrypted JSON with API keys, customer IDs, etc.')

    # Webhook signing secret (separate from credentials so admins can rotate
    # without re-issuing API keys). Encrypted.
    encrypted_webhook_secret = SealedTextField(blank=True, legacy='v1_json_key:s')
    # HMAC of the inbound webhook URL token. The token is shown once, when
    # issued; only this hash is stored. See issue_webhook_token().
    webhook_token_hash = models.CharField(max_length=64, blank=True, db_index=True,
        help_text='HMAC-SHA256 of the per-connection webhook URL token.')

    sync_enabled = models.BooleanField(default=True)
    sync_catalog = models.BooleanField(default=False,
        help_text='Sync the full product catalog (large; opt-in)')
    sync_pricing = models.BooleanField(default=True,
        help_text='Pull pricing on-demand for SKUs in tickets')
    sync_interval_minutes = models.PositiveIntegerField(default=1440,
        help_text='How often the catalog sync runs (default daily)')

    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'distributor_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(
            self.encrypted_credentials)

    def set_webhook_secret(self, secret: str):
        if not secret:
            self.encrypted_webhook_secret = ''
            return
        self.encrypted_webhook_secret = self._meta.get_field(
            'encrypted_webhook_secret').seal(secret)

    def get_webhook_secret(self) -> str:
        if not self.encrypted_webhook_secret:
            return ''
        try:
            return self._meta.get_field('encrypted_webhook_secret').unseal_text(
                self.encrypted_webhook_secret)
        except Exception:
            return ''

    WEBHOOK_TOKEN_PURPOSE = 'integrations.distributor.webhook'

    @classmethod
    def hash_webhook_token(cls, raw_token: str) -> str:
        return hash_token(raw_token, cls.WEBHOOK_TOKEN_PURPOSE)

    @classmethod
    def lookup_by_webhook_token(cls, raw_token: str, **filters):
        if not raw_token:
            return None
        return cls.objects.filter(
            webhook_token_hash=cls.hash_webhook_token(raw_token), **filters).first()

    def issue_webhook_token(self) -> str:
        """Mint a new URL token, store its hash, return it (shown once)."""
        import secrets as _secrets
        raw = _secrets.token_urlsafe(32)
        self.webhook_token_hash = self.hash_webhook_token(raw)
        self.issued_webhook_token = raw
        return raw

    def save(self, *args, **kwargs):
        if not self.webhook_token_hash:
            self.issue_webhook_token()
        super().save(*args, **kwargs)


class DistributorWebhookEvent(BaseModel):
    """
    Append-only log of every distributor webhook hit. Stores the raw
    payload (limited to 64KB) for forensics. Used by sync workers to
    update orders / ASNs.
    """
    connection = models.ForeignKey(DistributorConnection, on_delete=models.CASCADE,
                                   related_name='webhook_events')
    event_type = models.CharField(max_length=80, blank=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    signature_valid = models.BooleanField(default=False)
    body_truncated = models.TextField(blank=True)  # capped to 64KB upstream
    headers_summary = models.JSONField(default=dict, blank=True)
    processed = models.BooleanField(default=False)
    process_error = models.TextField(blank=True)

    class Meta:
        db_table = 'distributor_webhook_events'
        ordering = ['-received_at']
        indexes = [
            models.Index(fields=['connection', '-received_at']),
        ]

    def __str__(self):
        return f'{self.connection_id}/{self.event_type or "?"}@{self.received_at:%Y-%m-%d %H:%M}'


# ---------------------------------------------------------------------------
# Accounting integrations — push invoices to QuickBooks Online / Xero / etc.
# ---------------------------------------------------------------------------

class AccountingConnection(ConnectionOwnership, BaseModel):
    """
    Per-organization OAuth2 connection to an accounting system. Distinct
    from PSAConnection (third-party PSAs) and DistributorConnection
    (catalogs/orders). Stores client_id + client_secret + refresh_token
    encrypted; accessing the access_token refreshes it automatically when
    near expiry.
    """
    PROVIDER_TYPES = [
        ('quickbooks_online', 'QuickBooks Online'),
        ('xero', 'Xero'),
        ('freshbooks', 'FreshBooks'),
        ('wave', 'Wave Accounting'),
        ('zoho_books', 'Zoho Books'),
        ('sage_business_cloud', 'Sage Business Cloud'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=50, choices=PROVIDER_TYPES)
    name = models.CharField(max_length=255)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()

    base_url = models.URLField(max_length=500, blank=True,
        help_text='Defaults to provider production endpoint when blank')

    # All credentials (client_id, client_secret, refresh_token, access_token,
    # expires_at, realm_id for QBO, tenant_id for Xero, etc.) encrypted as
    # a single JSON blob.
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)

    # Default tax rate to apply when creating invoices on the provider side
    # (when our line items don't have an explicit tax rate already mapped).
    default_tax_rate = models.DecimalField(max_digits=5, decimal_places=4, default=0)

    # QuickBooks Online: the Item every invoice line is booked against when the
    # line's GL code has no AccountingItemMapping (and for lines with no GL code
    # at all). QBO's SalesItemLineDetail.ItemRef takes an Item id; the income
    # account comes from that Item. Blank = a line whose GL code has no mapping
    # is refused rather than sent with a guessed reference.
    default_item_id = models.CharField(
        max_length=120, blank=True,
        help_text='QuickBooks Online: Item id used for invoice lines without '
                  'a GL-code mapping.')
    # Xero: the bank account (its Code) a payment pushed from here is deposited
    # into. Required for record_payment; there is no safe default.
    payment_account_code = models.CharField(
        max_length=40, blank=True,
        help_text='Xero: code of the bank account payments are recorded '
                  'against. Payments are not pushed until this is set.')
    # 73.7: the expense account an approved vendor bill line is booked to
    # when the line carries no GL code of its own (QuickBooks Online: an
    # Account id; Xero: an account Code). Blank = such bills are refused,
    # never booked to a guessed account.
    bill_expense_account_code = models.CharField(
        max_length=40, blank=True,
        help_text='Expense account vendor bill lines without a GL code are booked to '
                  '(QuickBooks Online: account id; Xero: account code).')

    sync_enabled = models.BooleanField(default=False,
        help_text='Allow live invoice push (off by default — sandbox first)')
    is_active = models.BooleanField(default=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'accounting_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        """Merge new fields into the encrypted credentials blob."""
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


class AccountingAuditLog(BaseModel):
    """Phase 27 v2 (v3.17.260): one row per accounting-system interaction.

    Captures every push_invoice / record_payment call so reconciliation can
    explain *why* an invoice's status diverges from QBO/Xero. Stores small
    request/response summaries (truncated; never full payloads) — enough to
    debug without pulling secrets or PII into the table.
    """
    ACTION_CHOICES = [
        ('push_invoice', 'Push Invoice'),
        ('record_payment', 'Record Payment'),
        ('test_connection', 'Test Connection'),
        ('refresh_token', 'Refresh Token'),
        # v3.17.531: `poll_balance` had been written since v3.17.280 without
        # being registered here, so those rows rendered with a blank label.
        ('poll_balance', 'Poll Invoice Balance'),
        ('push_customer', 'Push Customer'),
        ('pull_customers', 'Pull Customers'),
        ('pull_payments', 'Pull Payments'),
        ('pull_invoices', 'Pull Invoice State'),
        ('reconcile_invoice', 'Reconcile Invoice Push'),
        ('push_refused', 'Push Refused'),
        # Phase 71 (accounting completion).
        ('update_invoice', 'Update Invoice'),
        ('void_invoice', 'Void Invoice'),
        ('push_credit_memo', 'Push Credit Memo'),
        ('record_refund', 'Record Refund'),
        ('webhook', 'Webhook Received'),
        # 73.7: approved vendor bills (accounts payable).
        ('push_vendor_bill', 'Push Vendor Bill'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_audit_logs',
        null=True, blank=True,
    )
    # Roadmap 117.78: the row outlives its connection. Deleting the
    # connection clears the link (SET_NULL); connection_name and
    # provider_type keep the history readable.
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.SET_NULL,
        related_name='audit_logs', null=True, blank=True,
    )
    connection_name = models.CharField(
        max_length=200, blank=True, default='',
        help_text="The accounting connection's name, kept after it is deleted.")
    provider_type = models.CharField(max_length=50)
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    resource_type = models.CharField(max_length=40, blank=True,
        help_text='e.g. invoice, payment')
    resource_id = models.CharField(max_length=120, blank=True,
        help_text='Local PK of the source row (Invoice.pk / Payment.pk)')
    external_id = models.CharField(max_length=120, blank=True,
        help_text='Provider-side ID returned on success')
    success = models.BooleanField(default=False)
    http_status = models.PositiveIntegerField(null=True, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    request_summary = models.CharField(max_length=500, blank=True)
    response_summary = models.CharField(max_length=500, blank=True)

    objects = OrganizationManager()

    def save(self, *args, **kwargs):
        if self._state.adding and self.connection_id and not self.connection_name:
            self.connection_name = (self.connection.name or '')[:200]
        super().save(*args, **kwargs)

    class Meta:
        db_table = 'accounting_audit_logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', '-created_at']),
            models.Index(fields=['connection', '-created_at']),
            models.Index(fields=['action', 'success']),
        ]

    def __str__(self):
        ok = 'ok' if self.success else 'fail'
        return f'{self.provider_type}:{self.action} ({ok}) #{self.pk}'


class AccountingCustomerLink(BaseModel):
    """Phase 44.1 (v3.17.531): which provider customer an organization maps to.

    This mapping used to live as a `customer_map` dict inside the connection's
    encrypted credentials blob. That made it invisible to queries, absent from
    the admin, impossible to report on, and — worst — collateral damage of a
    credentials reset, which would silently orphan every mapping and cause the
    next push to create duplicate customers provider-side.

    The unique constraints are the point of the model. One organization maps to
    at most one customer per connection, and one provider customer is claimed by
    at most one organization, so a mapping cannot silently fork.
    """
    SOURCES = [
        ('push', 'Created here, pushed to the provider'),
        ('matched', 'Matched an existing provider customer by name'),
        ('pull', 'Imported from the provider'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_customer_links',
        null=True, blank=True,
        help_text='The customer that owns the connection; empty for a platform-owned one.',
    )
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE,
        related_name='customer_links',
    )
    client_org = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='accounting_customer_mappings',
        help_text='The client this provider customer represents.',
    )
    provider_customer_id = models.CharField(
        max_length=120,
        help_text='Customer Id in the accounting system.')
    display_name = models.CharField(
        max_length=255, blank=True,
        help_text='Provider-side DisplayName, kept for reporting and matching.')
    source = models.CharField(max_length=20, choices=SOURCES, default='push')
    last_pushed_at = models.DateTimeField(null=True, blank=True)
    last_pulled_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'accounting_customer_links'
        ordering = ['display_name']
        constraints = [
            models.UniqueConstraint(
                fields=['connection', 'client_org'],
                name='uniq_accounting_link_per_client'),
            models.UniqueConstraint(
                fields=['connection', 'provider_customer_id'],
                name='uniq_accounting_link_per_customer'),
        ]
        indexes = [
            models.Index(fields=['organization', 'connection']),
        ]

    def __str__(self):
        return f'{self.client_org_id} -> {self.provider_customer_id}'


class AccountingItemMapping(BaseModel):
    """Which provider Item a local GL account code is booked against.

    InvoiceLineItem.gl_account_code is our chart-of-accounts code. Xero takes
    that directly (LineItem.AccountCode). QuickBooks Online does not: a sales
    line references an Item (SalesItemLineDetail.ItemRef) and the Item carries
    the income account. Sending the account code as an ItemRef — what the
    adapter did before — references an Item that does not exist, or worse, an
    unrelated Item whose id happens to equal the code.
    """
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE,
        related_name='item_mappings',
    )
    gl_account_code = models.CharField(
        max_length=40, help_text='Local GL account code on invoice lines.')
    provider_item_id = models.CharField(
        max_length=120, help_text='Item id in the accounting system.')
    display_name = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = 'accounting_item_mappings'
        ordering = ['gl_account_code']
        constraints = [
            models.UniqueConstraint(
                fields=['connection', 'gl_account_code'],
                name='uniq_accounting_item_mapping'),
        ]

    def __str__(self):
        return f'{self.gl_account_code} -> item {self.provider_item_id}'


class InvoicePushAttempt(models.Model):
    """One logical push of an invoice to an accounting provider.

    Written (and committed) *before* the provider is called, so a push whose
    outcome we never learned — a timeout, a 5xx, a crashed worker — leaves a
    durable record that something may exist provider-side. A later push for
    the same invoice must reconcile against the provider before it may create
    anything.

    States:
      pending   — claimed; a request is (or was about to be) in flight
      succeeded — provider id known (created or adopted)
      failed    — the provider definitely did not create an invoice
      unknown   — the request may or may not have landed; reconcile first

    `open_slot` holds the invoice id while the attempt is pending or unknown
    and is NULL otherwise. It is unique, so the database itself allows at most
    one open attempt per invoice on every backend (a nullable unique column
    works on MariaDB, which ignores conditional unique constraints).
    """
    STATE_PENDING = 'pending'
    STATE_SUCCEEDED = 'succeeded'
    STATE_FAILED = 'failed'
    STATE_UNKNOWN = 'unknown'
    STATES = [
        (STATE_PENDING, 'Pending'),
        (STATE_SUCCEEDED, 'Succeeded'),
        (STATE_FAILED, 'Failed'),
        (STATE_UNKNOWN, 'Unknown — reconcile before retrying'),
    ]

    invoice = models.ForeignKey(
        'psa.Invoice', on_delete=models.CASCADE,
        related_name='push_attempts',
    )
    # Roadmap 117.78: an attempt is billing history and outlives its
    # connection (SET_NULL); connection_name and provider_type keep it
    # readable. Deleting the connection also releases an open attempt's
    # slot (integrations.signals), since it can no longer be reconciled.
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='push_attempts',
    )
    connection_name = models.CharField(
        max_length=200, blank=True, default='',
        help_text="The accounting connection's name, kept after it is deleted.")
    provider_type = models.CharField(max_length=50, blank=True, default='')
    idempotency_key = models.CharField(
        max_length=64, db_index=True,
        help_text='Stable per invoice + connection; written into the provider '
                  'invoice (QBO PrivateNote / Xero Reference) so it can be '
                  'found again.')
    request_id = models.CharField(
        max_length=64, unique=True,
        help_text='Per logical push; sent as QBO requestid / Xero '
                  'Idempotency-Key. Reused when retrying an unknown attempt.')
    state = models.CharField(max_length=20, choices=STATES,
                             default=STATE_PENDING, db_index=True)
    open_slot = models.CharField(max_length=32, null=True, blank=True,
                                 unique=True, editable=False)
    forced = models.BooleanField(default=False)
    tries = models.PositiveIntegerField(default=1)
    resolution = models.CharField(
        max_length=40, blank=True,
        help_text='created | adopted | confirmed_absent | ...')
    external_id = models.CharField(max_length=120, blank=True)
    error = models.TextField(blank=True)
    requested_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    requested_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'accounting_invoice_push_attempts'
        ordering = ['-requested_at']
        indexes = [
            models.Index(fields=['invoice', 'connection', 'state']),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and self.connection_id:
            if not self.connection_name:
                self.connection_name = (self.connection.name or '')[:200]
            if not self.provider_type:
                self.provider_type = (self.connection.provider_type or '')[:50]
        super().save(*args, **kwargs)

    def __str__(self):
        target = f'conn#{self.connection_id}' if self.connection_id else f'"{self.connection_name}" (deleted)'
        return f'invoice#{self.invoice_id} -> {target} [{self.state}]'


class AccountingSyncJob(models.Model):
    """Phase 71.8 / 71.10: the durable accounting outbox.

    Every write to an accounting provider that is not a direct, operator-
    clicked invoice push goes through a row here: invoice updates and voids,
    credit memos, payments and refunds posted from the payment gateways, and
    the refreshes a provider webhook asks for. The row is written (and
    committed) before the provider is called, so nothing is lost when a
    worker dies, and a failure is visible and retryable instead of a log line.

    `event_key` is the stable internal billing-event id ("void:invoice:12:3").
    It is unique, so enqueuing the same event twice is a no-op that only bumps
    `duplicate_hits` — the duplicate-detection report reads it.

    `request_id` is sent to the provider as QBO `requestid` / Xero
    `Idempotency-Key` and is kept across retries, so a retry of a write whose
    outcome was unknown is replayed by the provider rather than applied twice.

    States:
      queued     waiting for its first run
      running    claimed by a worker
      retry      failed transiently; runs again at `next_attempt_at`
      succeeded  done
      dead       gave up (non-retryable error or attempts exhausted) — review
      cancelled  withdrawn by an operator
      resolved   an operator fixed it by hand and closed it
    """
    KIND_PUSH_INVOICE = 'push_invoice'
    KIND_UPDATE_INVOICE = 'update_invoice'
    KIND_VOID_INVOICE = 'void_invoice'
    KIND_PUSH_CREDIT_MEMO = 'push_credit_memo'
    KIND_POST_PAYMENT = 'post_payment'
    KIND_POST_REFUND = 'post_refund'
    KIND_WEBHOOK_REFRESH = 'webhook_refresh'
    KIND_PUSH_VENDOR_BILL = 'push_vendor_bill'
    KINDS = [
        (KIND_PUSH_INVOICE, 'Push invoice'),
        (KIND_UPDATE_INVOICE, 'Update invoice'),
        (KIND_VOID_INVOICE, 'Void invoice'),
        (KIND_PUSH_CREDIT_MEMO, 'Push credit memo'),
        (KIND_POST_PAYMENT, 'Post payment'),
        (KIND_POST_REFUND, 'Post refund'),
        (KIND_WEBHOOK_REFRESH, 'Refresh from webhook'),
        (KIND_PUSH_VENDOR_BILL, 'Push vendor bill'),
    ]

    STATE_QUEUED = 'queued'
    STATE_RUNNING = 'running'
    STATE_RETRY = 'retry'
    STATE_SUCCEEDED = 'succeeded'
    STATE_DEAD = 'dead'
    STATE_CANCELLED = 'cancelled'
    STATE_RESOLVED = 'resolved'
    STATES = [
        (STATE_QUEUED, 'Queued'),
        (STATE_RUNNING, 'Running'),
        (STATE_RETRY, 'Waiting to retry'),
        (STATE_SUCCEEDED, 'Succeeded'),
        (STATE_DEAD, 'Needs review'),
        (STATE_CANCELLED, 'Cancelled'),
        (STATE_RESOLVED, 'Resolved by hand'),
    ]
    OPEN_STATES = (STATE_QUEUED, STATE_RUNNING, STATE_RETRY)

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, null=True, blank=True,
        related_name='accounting_sync_jobs',
        help_text='Owner of the connection; empty for a platform-owned one.')
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE, related_name='sync_jobs')
    kind = models.CharField(max_length=30, choices=KINDS, db_index=True)
    event_key = models.CharField(
        max_length=160, unique=True,
        help_text='Stable billing-event id; enqueuing the same event twice is a no-op.')
    request_id = models.CharField(
        max_length=64, unique=True,
        help_text='Sent as QBO requestid / Xero Idempotency-Key; kept across retries.')
    invoice = models.ForeignKey(
        'psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='accounting_sync_jobs')
    payment = models.ForeignKey(
        'psa.Payment', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='accounting_sync_jobs')
    # The record that caused a payment / refund job (payments.PaymentAttempt,
    # payments.Refund, payments.Dispute) — marked posted / failed when the job
    # finishes.
    source_type = models.CharField(max_length=40, blank=True)
    source_id = models.CharField(max_length=40, blank=True)
    # Kind-specific detail (webhook entity, intermediate provider ids of a
    # multi-step write so a retry continues rather than starting over).
    payload = models.JSONField(default=dict, blank=True)

    state = models.CharField(max_length=20, choices=STATES, default=STATE_QUEUED, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=6)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    last_http_status = models.PositiveIntegerField(null=True, blank=True)
    external_id = models.CharField(max_length=120, blank=True)
    duplicate_hits = models.PositiveIntegerField(
        default=0, help_text='Times the same billing event was enqueued again and refused.')
    resolution_note = models.CharField(max_length=500, blank=True)

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    resolved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'accounting_sync_jobs'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['state', 'next_attempt_at']),
            models.Index(fields=['connection', 'state']),
        ]

    def __str__(self):
        return f'{self.kind} #{self.pk} [{self.state}]'

    @property
    def is_open(self):
        return self.state in self.OPEN_STATES


class AccountingWebhookEvent(models.Model):
    """Phase 71.7: one signed notification from QuickBooks Online or Xero.

    Only deliveries whose signature verified are stored; a forged or unsigned
    post is refused (401) and leaves nothing behind. The receiver never calls
    the provider itself — each entity named in the event becomes an
    AccountingSyncJob (webhook_refresh) the queue worker runs.
    """
    connection = models.ForeignKey(
        AccountingConnection, on_delete=models.CASCADE, related_name='webhook_events')
    provider_type = models.CharField(max_length=50)
    received_at = models.DateTimeField(default=timezone.now, db_index=True)
    entity_count = models.PositiveIntegerField(default=0)
    jobs_created = models.PositiveIntegerField(default=0)
    ignored = models.PositiveIntegerField(
        default=0, help_text='Entities for another company / tenant or of a type not synced.')
    summary = models.CharField(max_length=500, blank=True)
    body_sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        db_table = 'accounting_webhook_events'
        ordering = ['-received_at']

    def __str__(self):
        return f'{self.provider_type} webhook #{self.pk} ({self.entity_count} entities)'


# ---------------------------------------------------------------------------
# Phase 15 v8 (v3.17.296) — ACH / payment processor connections.
# ---------------------------------------------------------------------------

class PaymentConnection(ConnectionOwnership, BaseModel):
    """Per-organization OAuth2 / API-key connection to an ACH / card
    processor. Adapter stubs for Stripe + GoCardless ship today;
    completing the OAuth dance + live `charge()` calls happens when
    an MSP connects a real account.
    """
    PROVIDER_TYPES = [
        ('stripe', 'Stripe (cards + ACH)'),
        ('gocardless', 'GoCardless (Direct Debit / ACH)'),
        ('manual', 'Manual / external (no automation)'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='payment_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=40, choices=PROVIDER_TYPES,
                                      default='manual')
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    base_url = models.URLField(max_length=500, blank=True)
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)
    is_active = models.BooleanField(default=True)
    sync_enabled = models.BooleanField(default=False,
        help_text='Allow live charges (off by default — sandbox first).')
    last_charge_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'payment_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


# ---------------------------------------------------------------------------
# Phase 17 v5 (v3.17.309) — Vendor warranty lookup connections.
# ---------------------------------------------------------------------------

class WarrantyConnection(ConnectionOwnership, BaseModel):
    """Connection to a hardware vendor's warranty-lookup API: the single
    credential store for warranty lookups (73.5). Platform-owned (no
    organization) connections serve every customer; a customer's own
    connection takes precedence for that customer's assets. All lookups go
    through `integrations.warranty_lookup`."""
    PROVIDER_TYPES = [
        ('dell', 'Dell TechDirect Warranty'),
        ('hp', 'HP Inc. Warranty'),
        ('hpe', 'HPE (no lookup API; manual dates)'),
        ('lenovo', 'Lenovo Support Warranty'),
        ('manual', 'Manual / external (no automation)'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='warranty_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=40, choices=PROVIDER_TYPES,
                                      default='manual')
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    base_url = models.URLField(max_length=500, blank=True)
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)
    is_active = models.BooleanField(default=True)
    last_lookup_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'warranty_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)


# ---------------------------------------------------------------------------
# Phase 15 v12 (v3.17.297) — Tax compute connections (Avalara / TaxJar).
# ---------------------------------------------------------------------------

class TaxConnection(ConnectionOwnership, BaseModel):
    """Per-organization connection to a sales-tax compute service.
    Adapter stubs for Avalara + TaxJar ship today; live `compute_tax()`
    lands when an MSP wires up a real account."""
    PROVIDER_TYPES = [
        ('avalara', 'Avalara AvaTax'),
        ('taxjar', 'TaxJar'),
        ('manual', 'Manual / external (use invoice tax_rate)'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE,
        related_name='tax_connections',
        null=True, blank=True, help_text=OWNER_HELP,
    )
    provider_type = models.CharField(max_length=40, choices=PROVIDER_TYPES,
                                      default='manual')
    name = models.CharField(max_length=200)
    # 152.14: where "Open portal" links go (the web console, not the API).
    management_portal_url = portal_url_field()
    base_url = models.URLField(max_length=500, blank=True)
    encrypted_credentials = SealedTextField(legacy='v1_json', blank=True)
    is_active = models.BooleanField(default=True)
    last_lookup_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'tax_connections'
        unique_together = [['organization', 'name']]
        ordering = ['name']

    def __str__(self):
        return f'{self.owner_slug}:{self.name} ({self.get_provider_type_display()})'

    def set_credentials(self, credentials_dict):
        self.encrypted_credentials = self._meta.get_field(
            'encrypted_credentials').seal_json(credentials_dict or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        try:
            return self._meta.get_field('encrypted_credentials').unseal_json(
                self.encrypted_credentials)
        except Exception:
            return {}

    def update_credentials(self, **kwargs):
        creds = self.get_credentials()
        creds.update(kwargs)
        self.set_credentials(creds)
