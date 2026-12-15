"""Findings (section 19) and risk exceptions / customer decisions
(section 21). 118.2 holds the records; 118.17 builds the lifecycle and the
ticket / project / quote actions, 118.22 the decision workflow
(threat_exposure.acceptance)."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .. import vocab
from .base import CustomerScoped


# Where a finding came from (118.17). Findings that mirror a condition the
# engine already scores through control rows or incidents (a control gap, a
# critical override, a remote-tool or backup detection that also drives a
# control) are tracking records: they are not engine inputs, so nothing is
# scored twice. Findings recorded by a person and endpoint finding candidates
# are engine inputs (threat_exposure.inputs).
FINDING_ORIGINS = (
    ('manual', 'Recorded by a person'), ('control_gap', 'Control gap'), ('override', 'Critical override'),
    ('candidate', 'Finding candidate'), ('detection', 'Detection'),
)
MIRROR_ORIGINS = frozenset({'control_gap', 'override', 'detection'})


class Finding(CustomerScoped):
    """One actionable finding. `dedup_key` is unique per customer: the same
    condition found again (by any category or integration) updates or reopens
    this row instead of adding a duplicate. Closing a linked ticket never
    marks it remediated; only verification does (118.17)."""
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='findings')
    dedup_key = models.CharField(max_length=200)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=24, choices=vocab.CATEGORY_CHOICES)
    severity = models.CharField(max_length=10, choices=vocab.SEVERITIES, default='medium', db_index=True)
    risk_contribution = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                                            help_text='Points of residual risk attributed by the engine.')
    control = models.ForeignKey('threat_exposure.ControlDefinition', on_delete=models.SET_NULL, null=True,
                                blank=True, related_name='+')
    control_assessment = models.ForeignKey('threat_exposure.ControlAssessment', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='findings')
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='findings')
    override_rule = models.ForeignKey('threat_exposure.CriticalOverrideRule', on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='+')
    affected_assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+')
    affected_locations = models.ManyToManyField('locations.Location', blank=True, related_name='+')
    business_impact = models.TextField(blank=True)
    evidence = models.TextField(blank=True)
    observations = models.ManyToManyField('threat_exposure.Observation', blank=True, related_name='findings')
    detection_source = models.CharField(max_length=16, choices=vocab.DETECTION_SOURCES, default='manual')
    first_identified_at = models.DateTimeField(auto_now_add=True)
    last_observed_at = models.DateTimeField(null=True, blank=True)
    responsible_technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                               blank=True, related_name='+')
    responsible_party = models.CharField(max_length=10, choices=vocab.RESPONSIBILITY_CHOICES, default='unknown')
    recommended_remediation = models.TextField(blank=True)
    estimated_labor_hours = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    estimated_one_time_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    estimated_monthly_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    project = models.ForeignKey('psa.Project', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    quote = models.ForeignKey('psa.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    status = models.CharField(max_length=20, choices=vocab.FINDING_STATUSES, default='new', db_index=True)
    resolution_evidence = models.TextField(blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    reopened_count = models.PositiveSmallIntegerField(default=0)
    # 118.17 lifecycle
    origin = models.CharField(max_length=12, choices=FINDING_ORIGINS, default='manual')
    source_ref = models.CharField(max_length=200, blank=True,
                                  help_text='The record that raised it (control@scope, observation, detection).')
    condition_cleared_at = models.DateTimeField(
        null=True, blank=True, help_text='When the source last stopped showing the condition (not a verification).')
    review_on = models.DateField(null=True, blank=True)
    customer_approval_requested_at = models.DateTimeField(null=True, blank=True)
    customer_approval_requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                                       null=True, blank=True, related_name='+')
    customer_approval_note = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', '-first_identified_at']
        indexes = [models.Index(fields=['organization', 'status', 'severity'], name='te_find_org_st_sev'),
                   models.Index(fields=['organization', 'category'], name='te_find_org_cat'),
                   models.Index(fields=['organization', 'origin'], name='te_find_org_origin')]
        constraints = [models.UniqueConstraint(fields=['organization', 'dedup_key'], name='te_find_dedup')]

    def __str__(self):
        return self.title

    @property
    def is_open(self):
        return self.status in vocab.OPEN_FINDING_STATUSES

    @property
    def is_mirror(self):
        """Tracks a condition the engine scores elsewhere (not an engine input)."""
        return self.origin in MIRROR_ORIGINS

    def clean(self):
        if self.status == 'remediated' and not self.verified_at:
            raise ValidationError({'status': 'A finding is remediated only once the remediation is verified.'})
        self.check_same_customer(control_assessment=self.control_assessment,
                                 external_service=self.external_service)


class RiskException(CustomerScoped):
    """A formal risk exception, acceptance or customer decision. Accepting a
    risk is an administrative decision: it never lowers the technical score
    and never suppresses a critical override. Rows are never deleted;
    revoking or expiring keeps them, and every change is audited."""
    finding = models.ForeignKey(Finding, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='exceptions')
    legacy_security_exception = models.ForeignKey(
        'customer360.SecurityException', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='The Customer 360 security exception this formalizes, when one exists.')
    identified_risk = models.CharField(max_length=255)
    affected_assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+')
    business_impact = models.TextField(blank=True)
    recommended_remediation = models.TextField(blank=True)
    estimated_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    decision = models.CharField(max_length=20, choices=vocab.DECISION_STATUSES, default='pending_approval',
                                db_index=True)
    decline_reason = models.TextField(blank=True)
    compensating_controls = models.TextField(blank=True)
    customer_representative = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True,
                                                blank=True, related_name='+')
    customer_representative_name = models.CharField(max_length=200, blank=True)
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    approved_on = models.DateField(null=True, blank=True)
    accepted_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    next_review_on = models.DateField(null=True, blank=True)
    supporting_documents = models.ManyToManyField('docs.Document', blank=True, related_name='+')
    acknowledged_name = models.CharField(max_length=200, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_ip = models.GenericIPAddressField(null=True, blank=True)
    correspondence = models.TextField(blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    revoke_reason = models.CharField(max_length=255, blank=True)

    # --- 118.22 decision workflow (threat_exposure.acceptance) ---------------------------------
    # The request: a finding or a control answer (or neither, for a risk recorded by hand), the
    # decision asked for, why, who owns it on the customer side. The requester is created_by; the
    # approver (threat_accept_risk) must be someone else.
    control_assessment = models.ForeignKey('threat_exposure.ControlAssessment', on_delete=models.SET_NULL,
                                           null=True, blank=True, related_name='risk_requests')
    # 118.5: the external service the decision is about (filled from the finding or control when it has
    # one, or chosen by hand), so a service page lists its decisions directly.
    external_service = models.ForeignKey('threat_exposure.ExternalService', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='risk_exceptions')
    requested_decision = models.CharField(max_length=20, choices=vocab.DECISION_STATUSES, blank=True)
    justification = models.TextField(blank=True)
    business_owner = models.CharField(max_length=200, blank=True,
                                      help_text='The person at the customer who owns the business risk.')
    transferred_to = models.CharField(max_length=200, blank=True,
                                      help_text='Transferred: the insurer or third party that carries the risk.')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_note = models.TextField(blank=True)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    last_reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='+')
    expired_at = models.DateTimeField(null=True, blank=True)
    renewed_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='renewals')
    # Reminders are sent once per date: the expiry / review date they were sent for.
    expiry_reminder_for = models.DateField(null=True, blank=True, editable=False)
    review_reminder_for = models.DateField(null=True, blank=True, editable=False)
    # Customer acknowledgement through the portal ("Electronic acknowledgement" switch). The text
    # is written and reviewed by staff before it is sent; the exact text shown is kept with its hash.
    ack_status = models.CharField(max_length=12, choices=(
        ('', 'Not requested'), ('requested', 'Requested'), ('acknowledged', 'Acknowledged'),
        ('declined', 'Declined by the customer'), ('withdrawn', 'Withdrawn')), blank=True, default='')
    ack_recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')
    ack_text = models.TextField(blank=True)
    ack_text_hash = models.CharField(max_length=64, blank=True)
    ack_requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='+')
    ack_requested_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='+')
    acknowledged_user_agent = models.CharField(max_length=400, blank=True)
    ack_response_note = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', '-created_at']
        indexes = [models.Index(fields=['organization', 'decision'], name='te_exc_org_decision'),
                   models.Index(fields=['expires_on'], name='te_exc_expires')]

    def __str__(self):
        return self.identified_risk

    # 118.22: decisions that are in force until they expire, are revoked or are reviewed.
    IN_FORCE = ('accepted_risk', 'temporary_exception', 'declined', 'deferred', 'transferred')

    @property
    def in_force(self):
        """In force today: an in-force decision not revoked and not past its expiry date."""
        from django.utils import timezone
        return (self.decision in self.IN_FORCE and self.revoked_at is None
                and not (self.expires_on and self.expires_on < timezone.localdate()))

    @property
    def effective_decision(self):
        """The decision as shown: an in-force decision past its expiry date reads Expired even
        before the maintenance job records it (never silently kept)."""
        from django.utils import timezone
        if (self.decision in self.IN_FORCE and self.revoked_at is None and self.expires_on
                and self.expires_on < timezone.localdate()):
            return 'expired'
        return self.decision

    def get_effective_decision_display(self):
        return dict(vocab.DECISION_STATUSES).get(self.effective_decision, self.effective_decision)

    def clean(self):
        errors = {}
        if self.decision in ('accepted_risk', 'temporary_exception', 'deferred', 'transferred') \
                and not self.expires_on:
            errors['expires_on'] = 'Every accepted risk, exception, deferral and transfer expires.'
        if self.decision == 'declined' and not (self.decline_reason or '').strip():
            errors['decline_reason'] = 'Record why the recommendation was declined.'
        if errors:
            raise ValidationError(errors)
        self.check_same_customer(finding=self.finding, legacy_security_exception=self.legacy_security_exception,
                                 customer_representative=self.customer_representative,
                                 control_assessment=self.control_assessment,
                                 external_service=self.external_service)

    def delete(self, *args, **kwargs):
        raise ValidationError('Risk exceptions are kept as history: revoke instead of deleting.')
