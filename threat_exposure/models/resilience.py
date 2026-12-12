"""Backup and disaster recovery (118.12), monitoring and incident response
(118.13), and category applicability decisions used by the physical,
third-party, human-risk and governance pages (118.14).

Nothing here copies an existing record:

* backup jobs, runs, restore tests and coverage stay in ``backup_monitoring``
  and ``customer360`` (BackupPlan, DisasterRecoveryPlan, RecoveryObjective)
  and are read at display time (threat_exposure.resilience.backup);
  ``BackupSystemRecord`` holds only the per-system answers no other record
  holds (immutable, offline, separate credentials, RPO / RTO when no DR plan
  has them, the recovery gap, ...);
* incidents stay ``security_alerts.SecurityIncident`` rows. ``IncidentRecord``
  links one of them (or records an incident that never produced an alert)
  and adds what the assessment needs: confirmed compromise, the affected
  applications, assets, controls, findings, tickets and risk snapshots, and
  a timeline whose every event says whether it is confirmed or an estimate,
  with its evidence source.
"""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .. import vocab
from .base import CustomerScoped, Provenanced

TRI_STATE_HELP = 'Empty means unknown.'

BACKUP_JOB_STATES = (
    ('unknown', 'Unknown'), ('success', 'Succeeded'), ('warning', 'Succeeded with warnings'),
    ('failed', 'Failed'), ('missed', 'Missed'),
)
RESTORE_RESULTS = (
    ('unknown', 'Unknown'), ('never', 'Never tested'), ('passed', 'Passed'), ('partial', 'Partial'),
    ('failed', 'Failed'),
)
COVERAGE_DECISIONS = (
    ('unknown', 'Unknown'), ('covered', 'Covered'), ('partial', 'Partly covered'),
    ('not_covered', 'Not covered (confirmed)'), ('not_required', 'Backup not required'),
)


class BackupSystemRecord(CustomerScoped, Provenanced):
    """Backup and recovery answers for one critical system or application
    (section 12). Exactly one of `asset` / `application` is set, or only
    `name` for a system that is not in the asset register yet.

    The `manual_*` backup and restore fields are what a technician recorded
    by hand. Monitoring data (backup_monitoring jobs and restore tests) is
    never copied here: the page shows it beside these fields with its source
    and age, and a successful backup job is never read as a restore test."""
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    application = models.ForeignKey('assets.Service', on_delete=models.CASCADE, null=True, blank=True,
                                    related_name='+', help_text='A critical application (service).')
    name = models.CharField(max_length=200, blank=True, help_text='Only for a system not in the asset register.')
    criticality = models.CharField(max_length=20, choices=vocab.CRITICALITY_CHOICES, blank=True,
                                   help_text='Empty = read from the criticality rating or the service.')
    backup_plan = models.ForeignKey('customer360.BackupPlan', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    protected_system = models.ForeignKey('backup_monitoring.ProtectedSystem', on_delete=models.SET_NULL, null=True,
                                         blank=True, related_name='+',
                                         help_text='The monitored backup system, when monitoring reports it.')

    backup_product = models.CharField(max_length=200, blank=True)
    backup_owner = models.CharField(max_length=10, choices=vocab.RESPONSIBILITY_CHOICES, default='unknown')
    backup_frequency = models.CharField(max_length=120, blank=True, help_text='e.g. "Nightly, hourly snapshots".')
    retention = models.CharField(max_length=200, blank=True)

    backup_monitored = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    alert_delivery = models.BooleanField(null=True, blank=True, help_text='Failure alerts reach someone. ' +
                                         TRI_STATE_HELP)
    encrypted = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    immutable = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    offline = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    offsite = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    geographic_separation = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    separate_credentials = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    admin_mfa = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    network_isolated = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)

    rpo_minutes = models.PositiveIntegerField(null=True, blank=True,
                                              help_text='Recovery point objective; empty = read from the DR plan.')
    rto_minutes = models.PositiveIntegerField(null=True, blank=True,
                                              help_text='Recovery time objective; empty = read from the DR plan.')

    manual_last_backup_at = models.DateTimeField(null=True, blank=True,
                                                 help_text='Last successful backup job, recorded by hand.')
    manual_backup_state = models.CharField(max_length=10, choices=BACKUP_JOB_STATES, default='unknown')
    manual_failed_backups = models.PositiveIntegerField(null=True, blank=True,
                                                        help_text='Failed backup jobs in the last 30 days.')
    manual_restore_test_on = models.DateField(null=True, blank=True, help_text='Last restore test, recorded by hand.')
    manual_restore_result = models.CharField(max_length=10, choices=RESTORE_RESULTS, default='unknown')
    dr_test_on = models.DateField(null=True, blank=True, help_text='Last full disaster recovery test.')
    dr_test_result = models.CharField(max_length=10, choices=RESTORE_RESULTS, default='unknown')
    procedures_documented = models.BooleanField(null=True, blank=True, help_text=TRI_STATE_HELP)
    procedure_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='+')
    recovery_dependencies = models.TextField(blank=True,
                                             help_text='What must be restored first (directory, network, ...).')

    coverage = models.CharField(max_length=14, choices=COVERAGE_DECISIONS, default='unknown')
    recovery_gap = models.TextField(blank=True, help_text='What is not covered or cannot be recovered, and why.')
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['organization', 'name', 'pk']
        indexes = [models.Index(fields=['organization', 'coverage'], name='te_bksys_org_cov')]
        constraints = [
            models.UniqueConstraint(fields=['organization', 'asset'], condition=models.Q(asset__isnull=False),
                                    name='te_bksys_org_asset'),
            models.UniqueConstraint(fields=['organization', 'application'],
                                    condition=models.Q(application__isnull=False), name='te_bksys_org_app'),
            models.CheckConstraint(name='te_bksys_one_target', condition=~(
                models.Q(asset__isnull=False) & models.Q(application__isnull=False))),
        ]

    def __str__(self):
        return self.label

    @property
    def label(self):
        if self.asset_id:
            return str(self.asset)
        if self.application_id:
            return str(self.application)
        return self.name or 'Unnamed system'

    def clean(self):
        self.clean_provenance()
        errors = {}
        if self.asset_id and self.application_id:
            errors['application'] = 'Pick an asset or an application, not both.'
        if not (self.asset_id or self.application_id or (self.name or '').strip()):
            errors['name'] = 'Pick an asset or an application, or name the system.'
        if self.coverage == 'not_covered' and not (self.recovery_gap or '').strip():
            errors['recovery_gap'] = 'Describe the recovery gap of a system that is not covered.'
        if errors:
            raise ValidationError(errors)
        self.check_same_customer(asset=self.asset, application=self.application, backup_plan=self.backup_plan,
                                 procedure_document=self.procedure_document)
        ps = self.protected_system
        if ps is not None and ps.customer_id not in (None, self.organization_id):
            raise ValidationError({'protected_system': 'This record belongs to another customer.'})


INCIDENT_STATUSES = (('active', 'Active'), ('contained', 'Contained'), ('resolved', 'Resolved'))
# security_alerts.SecurityIncident.status -> the engine's incident status.
SECURITY_INCIDENT_STATUS_MAP = {'open': 'active', 'investigating': 'active', 'contained': 'contained',
                                'resolved': 'resolved', 'closed': 'resolved'}


class IncidentRecord(CustomerScoped):
    """The assessment's view of one incident (section 13).

    When `security_incident` is set its title, severity and status are read
    from that row and never copied; a standalone record (an incident that
    never produced an alert) keeps its own. `confirmed_compromise` is set only
    by a holder of ``threat_verify_controls`` with evidence: an unresolved
    confirmed compromise triggers the ``active_compromise`` override (floor
    100) and accepting a risk never suppresses it."""
    security_incident = models.OneToOneField('security_alerts.SecurityIncident', on_delete=models.SET_NULL,
                                             null=True, blank=True, related_name='threat_record')
    title = models.CharField(max_length=300, blank=True, help_text='Standalone records only.')
    severity = models.CharField(max_length=10, choices=vocab.SEVERITIES, default='medium')
    status = models.CharField(max_length=10, choices=INCIDENT_STATUSES, default='active',
                              help_text='Standalone records only; a linked incident keeps its own status.')
    summary = models.TextField(blank=True)
    confirmed_compromise = models.BooleanField(default=False)
    compromise_evidence = models.TextField(blank=True)
    compromise_confirmed_at = models.DateTimeField(null=True, blank=True, editable=False)
    compromise_confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                                blank=True, related_name='+', editable=False)

    applications = models.ManyToManyField('assets.Service', blank=True, related_name='+')
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='+')
    controls = models.ManyToManyField('threat_exposure.ControlDefinition', blank=True, related_name='+')
    findings = models.ManyToManyField('threat_exposure.Finding', blank=True, related_name='incidents')
    tickets = models.ManyToManyField('psa.Ticket', blank=True, related_name='+')
    risk_snapshots = models.ManyToManyField('threat_exposure.AssessmentSnapshot', blank=True, related_name='+',
                                            help_text='Snapshots taken before / after the incident.')
    risk_change_note = models.TextField(blank=True, help_text='How the incident changed the risk picture.')

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'confirmed_compromise'], name='te_inc_org_comp')]

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        if self.security_incident_id:
            return self.security_incident.title
        return self.title or f'Incident {self.pk}'

    @property
    def effective_severity(self):
        if self.security_incident_id:
            sev = self.security_incident.severity
            return sev if sev in dict(vocab.SEVERITIES) else 'medium'
        return self.severity

    @property
    def effective_status(self):
        if self.security_incident_id:
            return SECURITY_INCIDENT_STATUS_MAP.get(self.security_incident.status, 'active')
        return self.status

    @property
    def is_unresolved(self):
        return self.effective_status in ('active', 'contained')

    @property
    def triggers_active_compromise(self):
        return self.confirmed_compromise and self.is_unresolved

    def clean(self):
        errors = {}
        if self.security_incident_id is None and not (self.title or '').strip():
            errors['title'] = 'Name the incident or link a security incident.'
        if self.confirmed_compromise and not (self.compromise_evidence or '').strip():
            errors['compromise_evidence'] = 'A confirmed compromise needs its evidence.'
        if errors:
            raise ValidationError(errors)
        si = self.security_incident
        if si is not None and self.organization_id:
            owner = si.client_org_id or si.organization_id
            if owner != self.organization_id:
                raise ValidationError({'security_incident': 'This record belongs to another customer.'})

    def to_engine(self):
        """The engine's Incident input (threat_exposure.scoring.Incident)."""
        from ..scoring import Incident
        return Incident(incident_id=f'incident-record:{self.pk}', scope_id=None, severity=self.effective_severity,
                        status=self.effective_status, confirmed_compromise=bool(self.confirmed_compromise),
                        title=self.display_title, evidence=self.compromise_evidence)


TIMELINE_MILESTONES = (
    ('vulnerability_announced', 'Vulnerability announcement'),
    ('vendor_advisory', 'Vendor advisory publication'),
    ('patch_available', 'Patch availability'),
    ('first_suspicious', 'First observed suspicious activity'),
    ('first_malicious', 'First confirmed malicious activity'),
    ('detection', 'Detection'),
    ('alert_generated', 'Alert generation'),
    ('technician_notified', 'Technician notification'),
    ('acknowledged', 'Acknowledgement'),
    ('contained', 'Containment'),
    ('remediated', 'Remediation'),
    ('verified', 'Verification'),
    ('customer_notified', 'Customer notification'),
    ('closed', 'Incident closure'),
)
MILESTONE_ORDER = {k: i for i, (k, _l) in enumerate(TIMELINE_MILESTONES)}
CERTAINTY_CHOICES = (
    ('confirmed', 'Confirmed'),
    ('estimated', 'Estimated'),
    ('unverified', 'Unverified observation'),
)
EVIDENCE_SOURCE_CHOICES = (
    ('security_incident', 'Security incident record'),
    ('security_alert', 'Security alert'),
    ('ticket', 'Ticket'),
    ('vendor_advisory', 'Vendor advisory'),
    ('system_log', 'System or device log'),
    ('technician', 'Technician statement'),
    ('customer', 'Customer statement'),
    ('third_party', 'Third party (vendor, insurer, responder)'),
    ('other', 'Other'),
)


class IncidentTimelineEvent(CustomerScoped):
    """One milestone of an incident timeline. Every event names its evidence
    source and says whether it is confirmed, estimated or an unverified
    observation. Events derived from the security incident record carry
    `derived_key` so deriving again never adds a duplicate."""
    incident = models.ForeignKey(IncidentRecord, on_delete=models.CASCADE, related_name='timeline')
    milestone = models.CharField(max_length=24, choices=TIMELINE_MILESTONES)
    occurred_at = models.DateTimeField()
    certainty = models.CharField(max_length=10, choices=CERTAINTY_CHOICES, default='unverified')
    evidence_source = models.CharField(max_length=20, choices=EVIDENCE_SOURCE_CHOICES)
    evidence_reference = models.CharField(max_length=500, blank=True,
                                          help_text='Record reference, advisory id or log location.')
    evidence_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+')
    attachment = models.ForeignKey('files.Attachment', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    source_event = models.ForeignKey('security_alerts.SecurityIncidentEvent', on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+')
    source_alert = models.ForeignKey('security_alerts.SecurityAlert', on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+')
    derived_key = models.CharField(max_length=60, blank=True, editable=False)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ['occurred_at', 'pk']
        indexes = [models.Index(fields=['organization', 'incident', 'occurred_at'], name='te_tl_org_inc_time')]
        constraints = [
            models.UniqueConstraint(fields=['incident', 'derived_key'], condition=~models.Q(derived_key=''),
                                    name='te_tl_derived_unique'),
        ]

    def __str__(self):
        return f'{self.get_milestone_display()} {self.occurred_at:%Y-%m-%d %H:%M}'

    @property
    def is_confirmed(self):
        return self.certainty == 'confirmed'

    def clean(self):
        errors = {}
        if self.incident_id and self.organization_id and self.incident.organization_id != self.organization_id:
            errors['incident'] = 'This record belongs to another customer.'
        if self.occurred_at and self.occurred_at > timezone.now() + timedelta(minutes=5):
            errors['occurred_at'] = 'A timeline event cannot be in the future.'
        if self.certainty == 'confirmed' and self.evidence_source in ('customer', 'other') \
                and not (self.evidence_reference or self.evidence_document_id or self.attachment_id):
            errors['evidence_reference'] = 'A confirmed event from this source needs a reference or a document.'
        if errors:
            raise ValidationError(errors)
        self.check_same_customer(evidence_document=self.evidence_document, attachment=self.attachment)


CATEGORY_DECISIONS = (('pending', 'Awaiting approval'), ('approved', 'Approved'), ('rejected', 'Rejected'),
                      ('revoked', 'Revoked'))


class CategoryApplicability(CustomerScoped):
    """A request to treat a whole scored category as not applicable at a
    customer (SCORING.md "Not applicable"). It needs a justification and the
    approval of a holder of ``threat_approve_exceptions`` other than the
    requester (superusers excepted); only an approved row reaches the engine
    as ``CategoryApplicability(applicable=False)``. Rows are never deleted:
    revoking keeps the history."""
    category = models.CharField(max_length=24, choices=vocab.CATEGORY_CHOICES)
    justification = models.TextField()
    status = models.CharField(max_length=10, choices=CATEGORY_DECISIONS, default='pending', db_index=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['organization', 'category', '-created_at']
        indexes = [models.Index(fields=['organization', 'category', 'status'], name='te_catna_org_cat')]
        constraints = [
            models.UniqueConstraint(fields=['organization', 'category'],
                                    condition=models.Q(status__in=('pending', 'approved')),
                                    name='te_catna_one_open'),
        ]

    def __str__(self):
        return f'{vocab.CATEGORY_LABELS.get(self.category, self.category)} not applicable ({self.get_status_display()})'

    def clean(self):
        if not (self.justification or '').strip():
            raise ValidationError({'justification': 'Not applicable needs a documented justification.'})
        if self.category not in vocab.CATEGORY_KEYS:
            raise ValidationError({'category': 'Only a scored category can be marked not applicable.'})

    def to_engine(self):
        from ..scoring import CategoryApplicability as EngineApplicability
        approver = ''
        if self.decided_by_id:
            approver = self.decided_by.get_username()
        return EngineApplicability(category=self.category, applicable=False, justification=self.justification,
                                   approved_by=approver)
