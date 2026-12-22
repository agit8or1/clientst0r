"""Outgoing webhooks, their outbox and deliveries.

core.models.webhooks: moved verbatim from core/models.py (roadmap 153.71).
"""
import uuid
from django.db import models
from vault.secret_fields import EncryptedTextField, EncryptedJSONField
from .organization import Organization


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

    Every event (vault events since 51.98, all others since 59.19) is written here in the same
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


class DeliveryOutbox(models.Model):
    """A stored background delivery other than a webhook (roadmap 59.19).

    Same shape and life cycle as `WebhookOutbox` (51.98): written in the same
    transaction as the change that caused it, tried right after commit and
    then by the scheduler (`delivery_outbox` task) until it is delivered,
    retried with backoff, `dead` after the last attempt, `cancelled` when the
    target went away. `kind` names the handler (`core.delivery_outbox.KINDS`):
    web push to one browser subscription, a mobile (Expo) push, or a vault
    security incident notification. `payload` holds ids and display text
    only: never a secret, a credential or a push token (devices and
    subscriptions are looked up again at send time). `progress` records the
    steps of a multi-step delivery that are already done, so a retry after a
    crash does not repeat them. `expires_at` drops a delivery that would
    arrive too late to be useful (a push older than its time to live)."""
    KIND_WEBPUSH = 'webpush'
    KIND_EXPO_PUSH = 'expo_push'
    KIND_VAULT_INCIDENT = 'vault_incident'
    KIND_CHOICES = [
        (KIND_WEBPUSH, 'Browser push notification'),
        (KIND_EXPO_PUSH, 'Mobile app push notification'),
        (KIND_VAULT_INCIDENT, 'Vault security incident notification'),
    ]
    STATUS_PENDING = WebhookOutbox.STATUS_PENDING
    STATUS_DELIVERED = WebhookOutbox.STATUS_DELIVERED
    STATUS_DEAD = WebhookOutbox.STATUS_DEAD
    STATUS_CANCELLED = WebhookOutbox.STATUS_CANCELLED
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Waiting for delivery'),
        (STATUS_DELIVERED, 'Delivered'),
        (STATUS_DEAD, 'Gave up after retries'),
        (STATUS_CANCELLED, 'Not sent (target removed or switched off)'),
    ]

    event_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    payload = models.JSONField(default=dict)
    progress = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    claimed_until = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'delivery_outbox'
        ordering = ['created_at']
        indexes = [models.Index(fields=['status', 'next_attempt_at'], name='delivery_outbox_due')]
        verbose_name_plural = 'Delivery outbox'

    def __str__(self):
        return f'{self.get_kind_display()} {self.event_id} ({self.status})'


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
