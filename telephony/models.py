"""Phone system integration (roadmap Phase 99, docs/TELEPHONY.md).

Clientst0r never carries call media and never routes calls: a provider (or a
PBX bridge) reports call events, Clientst0r matches the caller and keeps a
call log. Everything is off by default:

* ``TelephonySettings.enabled`` — the master switch (Administration →
  Integrations → Phone system);
* ``TelephonyConnection.is_active`` and ``click_to_call_enabled`` per
  connection;
* ``TelephonySettings.recording_links_enabled`` — recording *links* only
  (Clientst0r never stores audio), off until an administrator acknowledges
  the consent notice.

One MSP per install: connections are install-wide. Customer isolation applies
to calls, through the customer a call was matched to (telephony.access).
"""
import secrets
import uuid

from django.conf import settings
from django.db import models

from vault.secret_fields import EncryptedTextField, SealedTextField

PROVIDER_TWILIO = 'twilio'
PROVIDER_SIGNED = 'signed'
PROVIDERS = (
    (PROVIDER_TWILIO, 'Twilio Programmable Voice'),
    (PROVIDER_SIGNED, 'Signed event contract (PBX bridge or middleware)'),
)

DIRECTIONS = (('inbound', 'Inbound'), ('outbound', 'Outbound'), ('unknown', 'Unknown'))

# Call state. Ranked: a call never moves back to a lower rank, and the three
# terminal states are final (telephony.ingest). "connected" is only set from
# an event that reports a person answered; a request the provider has not
# confirmed is "requested" or "unconfirmed", never connected.
STATE_REQUESTED = 'requested'
STATE_UNCONFIRMED = 'unconfirmed'
STATE_DIALING = 'dialing'
STATE_RINGING = 'ringing'
STATE_CONNECTED = 'connected'
STATE_COMPLETED = 'completed'
STATE_MISSED = 'missed'
STATE_FAILED = 'failed'
STATES = (
    (STATE_REQUESTED, 'Requested — waiting for the provider'),
    (STATE_UNCONFIRMED, 'No confirmation from the provider'),
    (STATE_DIALING, 'Dialing'),
    (STATE_RINGING, 'Ringing'),
    (STATE_CONNECTED, 'Connected'),
    (STATE_COMPLETED, 'Completed'),
    (STATE_MISSED, 'Missed'),
    (STATE_FAILED, 'Failed'),
)
TERMINAL_STATES = frozenset({STATE_COMPLETED, STATE_MISSED, STATE_FAILED})
ACTIVE_STATES = frozenset({STATE_REQUESTED, STATE_DIALING, STATE_RINGING, STATE_CONNECTED})
STATE_RANK = {STATE_REQUESTED: 0, STATE_UNCONFIRMED: 0, STATE_DIALING: 1, STATE_RINGING: 2,
              STATE_CONNECTED: 3, STATE_COMPLETED: 4, STATE_MISSED: 4, STATE_FAILED: 4}

MATCH_NONE = 'none'
MATCH_SINGLE = 'single'
MATCH_AMBIGUOUS = 'ambiguous'
MATCH_CONFIRMED = 'confirmed'
MATCH_STATES = (
    (MATCH_NONE, 'No match'),
    (MATCH_SINGLE, 'Matched by number'),
    (MATCH_AMBIGUOUS, 'Several matches — choose one'),
    (MATCH_CONFIRMED, 'Confirmed by a technician'),
)


class TelephonySettings(models.Model):
    """Install-wide switches (a single row, pk=1)."""
    enabled = models.BooleanField(default=False, help_text='Phone system integration on or off.')
    recording_links_enabled = models.BooleanField(
        default=False,
        help_text='Keep links to recordings the provider holds. Clientst0r never stores audio.')
    recording_notice_acknowledged_at = models.DateTimeField(null=True, blank=True)
    recording_notice_acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    click_to_call_per_minute = models.PositiveSmallIntegerField(
        default=5, help_text='Click-to-call requests one technician may make per minute.')
    popup_poll_seconds = models.PositiveSmallIntegerField(default=5)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        verbose_name = 'Phone system settings'

    @classmethod
    def load(cls):
        row, _ = cls.objects.get_or_create(pk=1)
        return row

    @classmethod
    def is_enabled(cls):
        return cls.objects.filter(pk=1, enabled=True).exists()

    PAGE_CACHE_KEY = 'telephony:enabled'
    PAGE_CACHE_SECONDS = 30

    @classmethod
    def enabled_for_pages(cls):
        """``is_enabled`` cached briefly, for the template tags on every page
        (no query per page view while telephony is off). Endpoints and the
        webhook always read the database."""
        from django.core.cache import cache
        value = cache.get(cls.PAGE_CACHE_KEY)
        if value is None:
            value = cls.is_enabled()
            cache.set(cls.PAGE_CACHE_KEY, value, cls.PAGE_CACHE_SECONDS)
        return value

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from django.core.cache import cache
        cache.delete(self.PAGE_CACHE_KEY)


class TelephonyConnection(models.Model):
    """One provider account or PBX bridge. Credentials are sealed in
    ``encrypted_credentials`` (the integration credential pattern). The
    receiver URL carries only the connection id: every delivery is
    authenticated by the provider's signature, so no secret is in a URL."""
    name = models.CharField(max_length=120, unique=True)
    provider = models.CharField(max_length=20, choices=PROVIDERS)
    is_active = models.BooleanField(default=False)
    encrypted_credentials = SealedTextField(blank=True, help_text='Sealed JSON; never shown again after saving.')
    default_region = models.CharField(max_length=2, default='US',
                                      help_text='Country used to read numbers written without a country code.')
    caller_id_e164 = models.CharField(max_length=20, blank=True,
                                      help_text='Number shown to the person called (a number on the provider '
                                                'account). Click-to-call only.')
    click_to_call_enabled = models.BooleanField(default=False)
    last_event_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True, help_text='Redacted; no credentials or payloads.')
    received_count = models.PositiveIntegerField(default=0)
    refused_count = models.PositiveIntegerField(default=0)
    last_refusal = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def set_credentials(self, data):
        self.encrypted_credentials = self._meta.get_field('encrypted_credentials').seal_json(data or {})

    def get_credentials(self):
        if not self.encrypted_credentials:
            return {}
        return self._meta.get_field('encrypted_credentials').unseal_json(self.encrypted_credentials)

    def issue_signing_secret(self):
        """Signed-contract connections: a new HMAC secret, returned once for display."""
        secret = secrets.token_hex(32)
        creds = self.get_credentials()
        creds['hmac_secret'] = secret
        self.set_credentials(creds)
        return secret


class TelephonyExtension(models.Model):
    """Which technician answers at which provider address. Click-to-call
    always rings the requesting technician's own extension first; popups go
    to the technician whose extension rings."""
    connection = models.ForeignKey(TelephonyConnection, on_delete=models.CASCADE, related_name='extensions')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='telephony_extensions')
    address = models.CharField(max_length=120,
                               help_text='What the provider rings: an E.164 number, a PBX extension or a '
                                         'provider address such as sip:… or client:…')
    label = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['connection__name', 'address']
        constraints = [
            models.UniqueConstraint(fields=['connection', 'user'], name='tel_ext_one_per_user'),
            models.UniqueConstraint(fields=['connection', 'address'], name='tel_ext_unique_address'),
        ]

    def __str__(self):
        return f'{self.address} ({self.user})'


class CallRecord(models.Model):
    """One call (all legs of it), as reported by the provider."""
    connection = models.ForeignKey(TelephonyConnection, on_delete=models.CASCADE, related_name='calls')
    provider_call_id = models.CharField(max_length=120, blank=True, default='')
    correlation = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    direction = models.CharField(max_length=10, choices=DIRECTIONS, default='unknown')
    state = models.CharField(max_length=12, choices=STATES, default=STATE_RINGING)
    outcome = models.CharField(max_length=40, blank=True, help_text='Provider status at the end, e.g. no-answer.')
    from_raw = models.CharField(max_length=120, blank=True)
    to_raw = models.CharField(max_length=120, blank=True)
    remote_e164 = models.CharField(max_length=20, blank=True, db_index=True,
                                   help_text='The external party (caller for inbound, callee for outbound).')
    extension = models.ForeignKey(TelephonyExtension, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='calls')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='telephony_calls', help_text='Technician on the call.')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', help_text='Click-to-call: who asked for the call.')
    match_state = models.CharField(max_length=10, choices=MATCH_STATES, default=MATCH_NONE)
    match_candidates = models.JSONField(default=list, blank=True,
                                        help_text='[{kind, id, org}] for every record with this number.')
    client_org = models.ForeignKey('core.Organization', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='telephony_calls')
    contact = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='telephony_calls')
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='telephony_calls')
    started_at = models.DateTimeField(null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    duration_s = models.PositiveIntegerField(null=True, blank=True)
    last_seq = models.IntegerField(default=-1)
    recording_url = EncryptedTextField(blank=True, default='',
                                       help_text='Link to a recording the provider holds (only when recording '
                                                 'links are on). Never audio.')
    notes = models.TextField(blank=True)
    error = models.CharField(max_length=300, blank=True, help_text='Redacted provider error (click-to-call).')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['connection', 'provider_call_id'], name='tel_call_unique_provider_id',
                                    condition=~models.Q(provider_call_id='')),
        ]
        indexes = [
            models.Index(fields=['user', 'state'], name='tel_call_user_state'),
            models.Index(fields=['client_org', '-created_at'], name='tel_call_org_time'),
            models.Index(fields=['contact', '-created_at'], name='tel_call_contact_time'),
            models.Index(fields=['ticket'], name='tel_call_ticket'),
        ]

    def __str__(self):
        return f'{self.get_direction_display()} call {self.remote_e164 or self.from_raw} ({self.state})'

    @property
    def is_terminal(self):
        return self.state in TERMINAL_STATES


class CallEvent(models.Model):
    """Each accepted provider event, kept for the call's timeline and for
    de-duplication (unique per connection)."""
    connection = models.ForeignKey(TelephonyConnection, on_delete=models.CASCADE, related_name='events')
    call = models.ForeignKey(CallRecord, on_delete=models.CASCADE, related_name='events', null=True, blank=True)
    event_key = models.CharField(max_length=200)
    status = models.CharField(max_length=40)
    leg = models.CharField(max_length=10, default='primary')
    seq = models.IntegerField(null=True, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    payload = models.JSONField(default=dict, blank=True, help_text='Allow-listed fields only; size-capped.')

    class Meta:
        ordering = ['occurred_at', 'pk']
        constraints = [models.UniqueConstraint(fields=['connection', 'event_key'], name='tel_event_unique_key')]


class PhoneIndex(models.Model):
    """E.164 number → contact or customer. Derived from the free-text phone
    fields (assets.Contact.phone, core.Organization.phone /
    primary_contact_phone); rebuilt with ``manage.py telephony_rebuild_index``
    and kept current by signals while telephony is on."""
    KIND_CONTACT = 'contact'
    KIND_ORGANIZATION = 'organization'
    KINDS = ((KIND_CONTACT, 'Contact'), (KIND_ORGANIZATION, 'Customer'))

    number_e164 = models.CharField(max_length=20, db_index=True)
    kind = models.CharField(max_length=15, choices=KINDS)
    object_id = models.PositiveBigIntegerField()
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    source_field = models.CharField(max_length=40)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['kind', 'object_id', 'source_field'],
                                               name='tel_index_unique_source')]
