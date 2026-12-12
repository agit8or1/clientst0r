"""Category detail for identity, endpoint, email and cloud (118.7, 118.8,
118.10, 118.11).

The answers themselves are ``ControlAssessment`` rows (state, coverage,
enforcement, protection ladder, evidence). The models here hold only what a
control row cannot:

* ``EndpointProtectionState`` - the 10-step protection ladder of one security
  product on one asset (or RMM device), with agent check-in, definition and
  engine age and patch facts, and the "finding candidate" marker that 118.17
  turns into findings;
* ``EndpointFreshnessPolicy`` - install-wide freshness thresholds and
  escalation periods for the endpoint ladder;
* ``EmailSecurityProfile`` - the customer's e-mail provider and e-mail
  security provider (section 10 lists them as items, not controls);
* ``SecureScoreRecord`` - Microsoft Secure Score as synced, kept and shown
  separately; it never substitutes for the Threat & Exposure risk score;
* ``CategoryNotApplicable`` - a request to treat a whole category as not
  applicable, which counts only once approved (SCORING.md, "Not applicable").
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from .. import vocab
from .base import CustomerScoped, Provenanced

PRODUCT_KINDS = (('edr', 'EDR'), ('av', 'Antivirus'), ('other', 'Other security agent'))


class EndpointFreshnessPolicy(models.Model):
    """Singleton (pk=1): how old endpoint evidence may get before it stops
    counting, and how long a finding candidate may persist before it is
    escalated. Read with ``EndpointFreshnessPolicy.get()``."""
    workstation_checkin_hours = models.PositiveIntegerField(
        default=72, validators=[MinValueValidator(1), MaxValueValidator(24 * 90)],
        help_text='A workstation agent silent for longer is not reporting.')
    server_checkin_hours = models.PositiveIntegerField(
        default=24, validators=[MinValueValidator(1), MaxValueValidator(24 * 90)],
        help_text='A server agent silent for longer is not reporting.')
    definitions_max_age_days = models.PositiveIntegerField(
        default=3, validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text='Security intelligence (definitions) older than this is out of date.')
    engine_max_age_days = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(730)],
        help_text='A security engine older than this is out of date.')
    stalled_patch_days = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text='Pending patches with no install for longer than this count as stalled.')
    pending_reboot_days = models.PositiveIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text='A pending restart older than this is overdue (when the source reports its age).')
    escalation_days = models.PositiveIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text='A finding candidate still present after this many days is escalated one severity level.')
    flag_workstations = models.BooleanField(
        default=False, help_text='Also raise finding candidates for workstations (servers always do).')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    class Meta:
        verbose_name = 'endpoint freshness policy'
        verbose_name_plural = 'endpoint freshness policy'

    def __str__(self):
        return 'Endpoint freshness policy'

    @classmethod
    def get(cls):
        obj = cls.objects.filter(pk=1).first()
        return obj if obj is not None else cls(pk=1)

    def checkin_hours(self, is_server):
        return self.server_checkin_hours if is_server else self.workstation_checkin_hours


class EndpointProtectionState(CustomerScoped, Provenanced):
    """One security product on one endpoint, on the protection ladder
    (section 8). Installing alone never gives full credit: the engine credits
    only the highest rung reached without a gap from *installed* upward."""
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    rmm_device = models.ForeignKey('integrations.RMMDevice', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    endpoint_key = models.CharField(max_length=40, editable=False,
                                    help_text='asset:<id> or rmm:<id>; one row per endpoint and product.')
    endpoint_name = models.CharField(max_length=255, blank=True)
    is_server = models.BooleanField(default=False)
    product = models.CharField(max_length=120, help_text='e.g. "Microsoft Defender for Endpoint".')
    product_kind = models.CharField(max_length=8, choices=PRODUCT_KINDS, default='av')
    protection_states = models.JSONField(default=list, blank=True,
                                         help_text='Ladder steps reached (vocab.PROTECTION_STATE_KEYS).')
    observed_states = models.JSONField(default=list, blank=True, editable=False,
                                       help_text='The steps the last sync observed (the rest are technician-set).')
    agent_last_seen = models.DateTimeField(null=True, blank=True, help_text='Last successful agent check-in.')
    definitions_updated_at = models.DateTimeField(null=True, blank=True)
    definitions_out_of_date = models.BooleanField(null=True, blank=True,
                                                  help_text='The product itself reports out-of-date definitions.')
    engine_updated_at = models.DateTimeField(null=True, blank=True)
    failed_updates = models.PositiveIntegerField(null=True, blank=True)
    stalled_updates = models.BooleanField(null=True, blank=True)
    pending_reboot = models.BooleanField(null=True, blank=True)
    observed_at = models.DateTimeField(null=True, blank=True, help_text='When the source last returned this data.')
    source_connected = models.BooleanField(null=True, blank=True,
                                           help_text='Off = the integration is disconnected or its sync failed.')
    finding_candidate = models.BooleanField(default=False, db_index=True,
                                            help_text='118.17 turns candidates into findings.')
    candidate_reasons = models.JSONField(default=list, blank=True)
    candidate_severity = models.CharField(max_length=10, choices=vocab.SEVERITIES, blank=True)
    first_flagged_at = models.DateTimeField(null=True, blank=True)
    escalated = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', '-is_server', 'endpoint_name', 'product']
        indexes = [models.Index(fields=['organization', 'finding_candidate'], name='te_eps_org_cand')]
        constraints = [models.UniqueConstraint(fields=['organization', 'endpoint_key', 'product'],
                                               name='te_eps_unique')]

    def __str__(self):
        return f'{self.product} on {self.endpoint_name or self.endpoint_key}'

    def save(self, *args, **kwargs):
        if self.asset_id:
            self.endpoint_key = f'asset:{self.asset_id}'
        elif self.rmm_device_id:
            self.endpoint_key = f'rmm:{self.rmm_device_id}'
        super().save(*args, **kwargs)

    def clean(self):
        self.clean_provenance()
        if not self.asset_id and not self.rmm_device_id:
            raise ValidationError('Pick the asset or RMM device.')
        bad = [k for k in (self.protection_states or []) if k not in vocab.PROTECTION_STATE_KEYS]
        if bad:
            raise ValidationError({'protection_states': f'Unknown protection states: {", ".join(map(str, bad))}'})
        self.check_same_customer(asset=self.asset, rmm_device=self.rmm_device)

    @property
    def ladder(self):
        """[(key, label, reached)] in ladder order, for display."""
        reached = set(self.protection_states or [])
        return [(k, label, k in reached) for k, label in vocab.PROTECTION_STATES]


class EmailSecurityProfile(CustomerScoped, Provenanced):
    """E-mail provider and e-mail security provider (section 10). One per
    customer; pre-filled from documented domains and a linked Microsoft 365
    tenant, never from a live lookup."""
    email_provider = models.CharField(max_length=200, blank=True, help_text='e.g. Microsoft 365, Google Workspace.')
    email_security_provider = models.CharField(max_length=200, blank=True,
                                               help_text='Filtering / security gateway, if any.')
    notes = models.TextField(blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization'], name='te_email_profile_unique')]

    def __str__(self):
        return f'E-mail profile of {self.organization_id}'


class SecureScoreRecord(CustomerScoped):
    """Microsoft Secure Score as the last Microsoft 365 sync stored it
    (section 11). Kept and shown separately: it is Microsoft's measure of
    configured Microsoft controls (higher is better) and never replaces or
    feeds the Threat & Exposure risk score (higher is riskier)."""
    connection = models.ForeignKey('integrations.M365Connection', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    connection_name = models.CharField(max_length=255, blank=True)
    current_score = models.FloatField()
    max_score = models.FloatField(null=True, blank=True)
    percentage = models.FloatField(null=True, blank=True)
    score_date = models.DateField(null=True, blank=True, help_text="Microsoft's date of the score.")
    synced_at = models.DateTimeField(null=True, blank=True, help_text='Last successful sync of the connection.')
    source_connected = models.BooleanField(default=True)

    class Meta:
        ordering = ['-score_date', '-pk']
        indexes = [models.Index(fields=['organization', '-score_date'], name='te_ss_org_date')]
        constraints = [models.UniqueConstraint(fields=['organization', 'connection', 'score_date'],
                                               name='te_ss_unique_day')]

    def __str__(self):
        return f'Secure Score {self.current_score:g}/{self.max_score or 0:g} ({self.score_date})'

    def is_stale(self, now=None, max_age_days=7):
        if not self.source_connected or self.synced_at is None:
            return True
        return ((now or timezone.now()) - self.synced_at).days > max_age_days


class CategoryNotApplicable(CustomerScoped):
    """A whole category marked not applicable for a customer. It needs a
    justification and counts only once approved by a holder of
    ``threat_approve_exceptions``; revoking keeps the row."""
    category = models.CharField(max_length=24, choices=vocab.CATEGORY_CHOICES)
    justification = models.TextField()
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     related_name='+')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'category'], name='te_catna_org_cat')]

    def __str__(self):
        return f'{vocab.CATEGORY_LABELS.get(self.category, self.category)} not applicable'

    @property
    def is_active(self):
        return self.approved_at is not None and self.revoked_at is None

    @property
    def is_pending(self):
        return self.approved_at is None and self.revoked_at is None

    def clean(self):
        if not (self.justification or '').strip():
            raise ValidationError({'justification': 'Not applicable needs a documented justification.'})
