"""Assessment wizard, customer questionnaires and AI drafts (118.15, 118.26).

The wizard writes its answers into the stage B stores (BusinessProfile,
DataClassificationRecord, ControlAssessment, ExternalService); these models
hold only what the wizard itself needs: per-section progress and assignment,
comments, reusable answer sets (location profiles and security standards),
portal questionnaires and stored AI drafts. Nothing here is an engine input.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .base import CustomerScoped

SECTION_STATUSES = (
    ('not_started', 'Not started'), ('in_progress', 'In progress'), ('done', 'Done'),
    ('skipped', 'Skipped after confirmation'),
)


class WizardSectionState(CustomerScoped):
    """Progress and assignment of one wizard section in one assessment.
    Sections are assigned to technicians (several technicians share an
    assessment, one owner per section)."""
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.CASCADE,
                                   related_name='wizard_sections')
    section = models.CharField(max_length=32)
    status = models.CharField(max_length=16, choices=SECTION_STATUSES, default='not_started', db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    completed_at = models.DateTimeField(null=True, blank=True)
    skip_reason = models.TextField(blank=True, help_text='Why the section was skipped after confirmation.')
    data = models.JSONField(default=dict, blank=True,
                            help_text='Gating answers of the section, e.g. {"has_external": "no"}.')

    class Meta:
        ordering = ['assessment', 'section']
        constraints = [models.UniqueConstraint(fields=['assessment', 'section'], name='te_wiz_one_section')]
        indexes = [models.Index(fields=['organization', 'assigned_to'], name='te_wiz_org_assignee')]

    def __str__(self):
        return f'{self.section} ({self.get_status_display()})'


class WizardComment(CustomerScoped):
    """A comment on a wizard section or one question, optionally with an
    evidence attachment (files.Attachment, private storage) or a linked
    document. Never edited or deleted."""
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.CASCADE,
                                   related_name='wizard_comments')
    section = models.CharField(max_length=32)
    control = models.ForeignKey('threat_exposure.ControlDefinition', on_delete=models.PROTECT, null=True,
                                blank=True, related_name='+')
    body = models.TextField(blank=True)
    attachment = models.ForeignKey('files.Attachment', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    observation = models.ForeignKey('threat_exposure.Observation', on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+',
                                    help_text='The evidence observation written for an attachment.')
    from_customer = models.BooleanField(default=False, help_text='Written through a portal questionnaire.')

    class Meta:
        ordering = ['created_at', 'pk']
        indexes = [models.Index(fields=['organization', 'assessment', 'section'], name='te_wizc_org_sec')]

    def __str__(self):
        return f'Comment on {self.section}'

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError('Wizard comments cannot be changed.')
        super().save(*args, **kwargs)


class ReusableAnswerSet(models.Model):
    """Install-wide reusable answers: a location profile (applied to the
    location-scope controls of a customer's location) or a security standard
    (applied customer-wide). Applying writes ordinary answers with provenance
    `manual` through the wizard answer path; nothing counts until applied.
    Managed with `threat_manage_templates`."""
    KINDS = (('location', 'Location profile'), ('standard', 'Security standard'))
    kind = models.CharField(max_length=12, choices=KINDS)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    answers = models.JSONField(default=dict, blank=True,
                               help_text='{control_key: {"state": ..., "justification": ...}}')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['kind', 'name']
        constraints = [models.UniqueConstraint(fields=['kind', 'name'], name='te_answerset_kind_name')]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.name}'


class Questionnaire(CustomerScoped):
    """A customer questionnaire answered through the portal (behind the
    "Customer questionnaires" switch). Answers are written with provenance
    `customer_self_reported` and stay labelled until a technician confirms
    them (threat_exposure.provenance.confirm)."""
    STATUSES = (('sent', 'Sent'), ('in_progress', 'In progress'), ('submitted', 'Submitted'),
                ('closed', 'Closed'))
    assessment = models.ForeignKey('threat_exposure.Assessment', on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='questionnaires')
    title = models.CharField(max_length=200, default='Security questionnaire')
    sections = models.JSONField(default=list, help_text='Wizard section keys the customer is asked.')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+',
                                  help_text='The portal user who answers it (a member of the customer).')
    status = models.CharField(max_length=12, choices=STATUSES, default='sent', db_index=True)
    message = models.TextField(blank=True)
    due_on = models.DateField(null=True, blank=True)
    responses = models.JSONField(default=dict, blank=True,
                                 help_text='Every answer the customer gave, kept even when a technician '
                                           'answer was not replaced: {control_key: {...}}.')
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'], name='te_quest_org_status')]

    def __str__(self):
        return self.title

    @property
    def is_open(self):
        return self.status in ('sent', 'in_progress')


class AIDraft(CustomerScoped):
    """A stored AI output (OPTIONAL AI, 118.26): an assessment draft run
    (the answers themselves live in the stores with provenance
    `ai_suggested`) or one of the section 25 text assists. Text drafts are
    suggestions for a person to review; nothing is ever sent from here."""
    KINDS = (
        ('assessment', 'Generated assessment answers'),
        ('executive_summary', 'Executive summary'),
        ('explanation', 'Plain-English explanation'),
        ('technician_recommendations', 'Technician recommendations'),
        ('customer_recommendations', 'Customer recommendations'),
        ('documentation_gaps', 'Documentation gaps'),
        ('evidence_summary', 'Evidence summary'),
        ('remediation_plan', 'Remediation planning'),
        ('qbr_narrative', 'Quarterly business review narrative'),
        ('customer_communication', 'Customer communication draft'),
        ('score_change', 'Score change explanation'),
        ('finding_priorities', 'Prioritised confirmed findings'),
        # 119.27 threat intelligence assists (OPTIONAL AI; threat_exposure.ai.intel_assists).
        ('ti_summary', 'Threat summary and explanation'),
        ('ti_remediation', 'Suggested remediation and verification checklist'),
        ('ti_customer_impact', 'Customer impact summary'),
        ('ti_missing_info', 'Missing information'),
        ('ti_customer_message', 'Customer notification draft'),
        ('ti_related', 'Related advisories'),
        ('ti_mapping', 'Product mapping and category suggestions'),
        ('ti_executive', 'Threat intelligence executive summary'),
        ('ti_weekly', 'Weekly threat intelligence briefing'),
    )
    STATUSES = (('ok', 'Draft'), ('blocked', 'Blocked by the output filter'), ('failed', 'Rejected output'),
                ('discarded', 'Discarded'))
    kind = models.CharField(max_length=32, choices=KINDS, db_index=True)
    status = models.CharField(max_length=10, choices=STATUSES, default='ok')
    text = models.TextField(blank=True)
    cited_records = models.JSONField(default=list, blank=True,
                                     help_text='The records the draft is based on: [{type, id, label}].')
    detail = models.JSONField(default=dict, blank=True,
                              help_text='Assessment drafts: written, kept and rejected values with reasons.')
    model_label = models.CharField(max_length=120, blank=True)
    prompt_version = models.CharField(max_length=40, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True)
    result = models.ForeignKey('threat_exposure.ScoreResult', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+', help_text='The score result the draft was written for.')
    threat = models.ForeignKey('threat_exposure.Threat', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+', help_text='119.27: the threat an intelligence assist was written for.')

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'kind', '-created_at'], name='te_aidraft_org_kind')]

    def __str__(self):
        return f'{self.get_kind_display()} ({self.created_at:%Y-%m-%d})' if self.created_at else self.kind
