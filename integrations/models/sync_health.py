"""Integration sync health, network asset links, Rem0te identities and replay guard, integration strip preferences.

integrations.models.sync_health: moved verbatim from integrations/models.py (roadmap 153.71).
"""
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from core.models import Organization
from vault.secret_fields import EncryptedTextField


# ============================================================================
# Standard sync health (one row per connection, any integration type)
# ============================================================================

class IntegrationSyncHealth(models.Model):
    """
    Outcome of the most recent sync attempt for one integration connection.

    Written only through `integrations.health.record_sync()`, which redacts
    credentials from everything it stores. Connections that have never written
    a row are rendered from their legacy `last_sync_*` fields instead.
    """
    STATUS_CHOICES = [
        ('never', 'Never synced'),
        ('success', 'Success'),
        ('partial', 'Partial'),
        ('error', 'Error'),
    ]

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    connection = GenericForeignKey('content_type', 'object_id')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='integration_sync_health')
    kind = models.CharField(max_length=40, blank=True, help_text='unifi, omada, psa, rmm, m365, ...')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='never')
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)

    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)

    error = models.TextField(blank=True, help_text='Redacted error from the last attempt')
    issues = models.JSONField(default=list, blank=True,
                              help_text='Affected customers/sites: [{message, customer, site, action, kind}]')
    corrective_action = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Monitoring health contract 1.0.0 (events/source_health.py, docs/standards/
    # MONITORING_HEALTH_STANDARD.md). Four independent fields; the label shown
    # to people is derived, never stored.
    health = models.CharField(max_length=10, default='unknown',
                              choices=[(v, v) for v in ('healthy', 'degraded', 'failed', 'unknown')])
    collection_outcome = models.CharField(max_length=15, default='not_attempted',
                                          choices=[(v, v) for v in ('success', 'partial', 'failed',
                                                                    'not_attempted')])
    alert_status = models.CharField(max_length=15, default='unknown',
                                    choices=[(v, v) for v in ('no_alerts', 'active_alerts', 'unknown')])
    failure_reason = models.CharField(max_length=30, blank=True, default='')
    completeness = models.CharField(max_length=12, default='unverified')
    verification = models.CharField(max_length=20, blank=True, default='',
                                    help_text='How an empty window was verified (probe_passed, connection_test, ...)')
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    window_end_complete = models.DateTimeField(null=True, blank=True,
                                               help_text='End of the last completely collected window (the cursor)')
    retrieved_count = models.PositiveIntegerField(default=0)
    processed_count = models.PositiveIntegerField(default=0)
    committed_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)
    newest_event_at = models.DateTimeField(null=True, blank=True)
    newest_event_basis = models.CharField(max_length=24, blank=True, default='unknown')
    duration_ms = models.PositiveIntegerField(default=0)
    consecutive_failures = models.PositiveIntegerField(default=0)
    stale_after_minutes = models.PositiveIntegerField(null=True, blank=True,
                                                      help_text='Freshness threshold; empty = the source default')
    critical = models.BooleanField(default=True, help_text='Notify technicians when this source fails')
    next_attempt_at = models.DateTimeField(null=True, blank=True, help_text='Retry backoff: not before this time')
    display_state = models.CharField(max_length=24, blank=True, default='',
                                     help_text='Last derived display state, for transition tracking')
    state_changed_at = models.DateTimeField(null=True, blank=True)
    alerted_state = models.CharField(max_length=24, blank=True, default='',
                                     help_text='Failure state technicians were told about (deduplication)')
    last_collection_id = models.CharField(max_length=80, blank=True, default='',
                                          help_text='Idempotency key of the last recorded attempt')
    # Integration health view (63.21): the most recent failed attempt is kept
    # after a later success, so "last failure" stays answerable.
    last_failure_at = models.DateTimeField(null=True, blank=True)
    last_failure_error = models.TextField(blank=True, default='', help_text='Redacted error of the last failure')

    class Meta:
        db_table = 'integration_sync_health'
        # One row per (connection, kind): a connection's sync and its RMM
        # contract pairing (kind 'rem0te', integrations.rem0te.health) each
        # keep their own outcome.
        unique_together = [['content_type', 'object_id', 'kind']]

    def __str__(self):
        return f"{self.kind}#{self.object_id}: {self.status}"


# ============================================================================
# Network controller device → asset links (stable dedup key)
# ============================================================================

class NetworkAssetLink(models.Model):
    """
    Which asset a network-controller device was imported as.

    Keyed by (source, connection_id, device_key) where device_key is
    'mac:<normalised mac>' or 'serial:<serial>'. Lets repeated syncs (scheduled
    and manual) update the same asset instead of creating another, and lets the
    placement report tell which assets a controller produced.
    """
    source = models.CharField(max_length=20)  # unifi / omada / grandstream
    connection_id = models.PositiveIntegerField()
    device_key = models.CharField(max_length=300)
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, related_name='network_links')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='network_asset_links')
    site_id = models.CharField(max_length=255, blank=True)
    site_name = models.CharField(max_length=255, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'network_asset_links'
        unique_together = [['source', 'connection_id', 'device_key']]
        indexes = [models.Index(fields=['source', 'connection_id'])]

    def __str__(self):
        return f"{self.source}#{self.connection_id} {self.device_key} → asset {self.asset_id}"


# ===========================================================================
# Rem0te ticket-rmm-v1 (Ed25519). integrations/rem0te/ has the protocol.
# ===========================================================================

class Rem0teIdentity(models.Model):
    """Clientst0r's own identity towards Rem0te: one row per install.

    Rem0te lists Clientst0r once in its root-owned INTEGRATION_PEERS_FILE —
    a peer id, the audience Rem0te signs for (`peerAudience`), two public
    keys and two URLs — and maps each Clientst0r organization to a business.
    Every Rem0te connection here shares this identity.

    Two keys, as the contract requires: the *request* key signs requests to
    Rem0te and inference responses; the *delegation* key mints technician
    delegation tokens. A stolen request key alone cannot act as a
    technician. Private keys are encrypted at rest (enc2$ envelope, like
    every other integration secret) and are never shown, exported or sent.
    """
    peer_id = models.CharField(max_length=64, default='clientst0r',
                               help_text="Clientst0r's peer id in Rem0te's peers file (peers[].id).")
    audience = models.CharField(max_length=256, blank=True, default='',
                                help_text="Clientst0r's audience (peers[].peerAudience): what Rem0te signs "
                                          'its requests to Clientst0r for.')
    public_base_url = models.URLField(max_length=500, blank=True, default='',
                                      help_text='Where Rem0te reaches Clientst0r (https; http only for loopback).')
    request_kid = models.CharField(max_length=64, blank=True, default='')
    request_private_key = EncryptedTextField(blank=True, default='')
    delegation_kid = models.CharField(max_length=64, blank=True, default='')
    delegation_private_key = EncryptedTextField(blank=True, default='')
    # Overlapping rotation: the next key pair is staged here, listed in the
    # peers-file entry next to the current one, and only signs once an
    # administrator confirms Rem0te was restarted with it (promote).
    next_request_kid = models.CharField(max_length=64, blank=True, default='')
    next_request_private_key = EncryptedTextField(blank=True, default='')
    next_delegation_kid = models.CharField(max_length=64, blank=True, default='')
    next_delegation_private_key = EncryptedTextField(blank=True, default='')
    next_staged_at = models.DateTimeField(null=True, blank=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
    # 51.113: the revision-3 ticket-panel routes (handoff, read-only
    # diagnostics, remote launch) stay off until the cross-peer test with a
    # real Rem0te passes; off is the earlier behaviour exactly.
    revision3_routes = models.BooleanField(
        default=False, help_text='Use Rem0te revision-3 routes from the ticket panel (after the cross-peer test).')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integrations_rem0te_identity'

    def __str__(self):
        return f'Rem0te identity {self.peer_id}'


class Rem0teReplayGuard(models.Model):
    """Single-use markers for requests Rem0te signs to Clientst0r (request
    nonces). One INSERT is the test-and-set, so two concurrent replays cannot
    both win, and the rows outlive the clock-skew window and a restart."""
    key = models.CharField(max_length=200, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'integrations_rem0te_replay_guard'


class IntegrationRetry(models.Model):
    """59.24: one "Retry now" of a connection's sync, as a queued row.

    Written in the request's transaction and run by a web process thread or
    the scheduler (integrations.retry_queue has the claim and lease rules).
    `active_key` is '<source>:<connection pk>' until the retry finishes, then
    NULL: unique, so a connection has one unfinished retry at a time."""
    QUEUED, RUNNING, DONE, FAILED = 'queued', 'running', 'done', 'failed'
    STATUS_CHOICES = [(QUEUED, 'Queued'), (RUNNING, 'Running'), (DONE, 'Finished'), (FAILED, 'Failed')]

    source = models.CharField(max_length=40, help_text='Source key of integrations.health_overview')
    connection_id = models.PositiveBigIntegerField()
    connection_name = models.CharField(max_length=255, blank=True)
    active_key = models.CharField(max_length=80, null=True, blank=True, unique=True)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # The customer view the retry was asked from: the permission is checked
    # again in the same view before the run.
    in_customer_view = models.BooleanField(default=False)
    scope_organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                           related_name='+')

    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    claimed_by = models.CharField(max_length=255, blank=True, default='', help_text='host:pid:token of the worker')
    claimed_until = models.DateTimeField(null=True, blank=True)
    not_before = models.DateTimeField(null=True, blank=True)
    message = models.TextField(blank=True, default='', help_text='Redacted result')

    requested_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'integrations_retry'
        indexes = [models.Index(fields=['status', 'requested_at'], name='integ_retry_status_idx')]

    def __str__(self):
        return f'Retry of {self.source}:{self.connection_id} ({self.status})'


class IntegrationStripPreference(models.Model):
    """152.13: one user's choices for the dashboard integration status strip.

    Keys are '<health source>:<connection pk>' (integrations.health_overview).
    Lists are cleaned on save (integrations.status_strip.clean_prefs): only
    well-formed keys, bounded length. A key the user can no longer see is
    simply ignored when the strip is drawn."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='integration_strip_pref')
    visible = models.BooleanField(default=True, help_text='Show the strip on the dashboard.')
    icons_only = models.BooleanField(default=False, help_text='Icons without provider names.')
    problems_only = models.BooleanField(default=False, help_text='Only connections that are not healthy.')
    pinned = models.JSONField(default=list, blank=True, help_text='Keys always shown first, in this order.')
    order = models.JSONField(default=list, blank=True, help_text='Preferred order of the other keys.')
    hidden = models.JSONField(default=list, blank=True, help_text='Keys never shown on the strip.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'integrations_strip_preference'

    def __str__(self):
        return f'Integration strip preferences of {self.user_id}'


# ============================================================================
# 59.14 Integration validation register (append-only)
# ============================================================================

class AppendOnlyError(Exception):
    """A validation run was changed or deleted."""


class _AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AppendOnlyError('Validation runs cannot be changed.')

    def delete(self):
        raise AppendOnlyError('Validation runs cannot be deleted.')

    def bulk_update(self, *args, **kwargs):
        raise AppendOnlyError('Validation runs cannot be changed.')


class ValidationRun(models.Model):
    KIND_LIVE = 'live'
    KIND_SANDBOX = 'sandbox'
    KIND_CHOICES = [(KIND_LIVE, 'Live account'), (KIND_SANDBOX, 'Sandbox')]
    RESULT_PASSED = 'passed'
    RESULT_FAILED = 'failed'
    RESULT_PARTIAL = 'partial'
    RESULT_CHOICES = [(RESULT_PASSED, 'Passed'), (RESULT_PARTIAL, 'Partial'), (RESULT_FAILED, 'Failed')]

    # '<category key>:<provider key>' from integrations.validation.catalogue();
    # not a choices field so a retired provider's history stays readable.
    integration_key = models.CharField(max_length=120, db_index=True)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    run_date = models.DateField()
    recorded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    recorded_by_name = models.CharField(max_length=150, blank=True)
    provider_version = models.CharField(max_length=100)
    result = models.CharField(max_length=10, choices=RESULT_CHOICES)
    notes = models.TextField(blank=True)
    evidence_url = models.URLField(max_length=500, blank=True)
    evidence_reference = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    objects = _AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ['-run_date', '-created_at', '-pk']
        indexes = [models.Index(fields=['integration_key', '-run_date'])]

    def __str__(self):
        return f'{self.integration_key} {self.kind} {self.result} {self.run_date}'

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise AppendOnlyError('Validation runs cannot be changed; record a new run.')
        if self.recorded_by_id and not self.recorded_by_name:
            self.recorded_by_name = self.recorded_by.get_username()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AppendOnlyError('Validation runs cannot be deleted.')
