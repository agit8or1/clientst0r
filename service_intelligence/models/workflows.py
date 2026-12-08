"""Workflow Intelligence (roadmap 115.7 / 115.8): checklist templates.

A template is a reusable, versioned list of steps. Applying it to a ticket
copies its steps into ``psa.TicketChecklistItem`` rows (the per-ticket step;
see "Decision: step engine" in docs/plans/service-intelligence/README.md),
each remembering the template row and version it came from, so editing a
template later never changes a ticket that already uses it.

Versions: every version is its own row; rows of one template share a
``family``. Only a draft is edited; editing an approved (or retired) version
starts the next version as a draft. Approving a version retires the version
it supersedes. Nothing here uses AI.
"""
import uuid

from django.conf import settings as django_settings
from django.db import models


class ChecklistTemplate(models.Model):
    CATEGORY_CHOICES = [
        ('remote', 'Remote troubleshooting'),
        ('onsite', 'Onsite visit'),
        ('network', 'Network'),
        ('workstation', 'Workstation deployment'),
        ('server', 'Server deployment'),
        ('onboarding', 'Onboarding'),
        ('offboarding', 'Offboarding'),
        ('m365', 'Microsoft 365'),
        ('security', 'Security incident'),
        ('backup', 'Backup and recovery'),
        ('hardware', 'Hardware replacement'),
        ('maintenance', 'Preventative maintenance'),
        ('software', 'Software installation'),
        ('change', 'Change management'),
        ('other', 'Other'),
    ]
    STATUS_DRAFT = 'draft'
    STATUS_APPROVED = 'approved'
    STATUS_RETIRED = 'retired'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_RETIRED, 'Retired'),
    ]

    family = models.UUIDField(default=uuid.uuid4, db_index=True, editable=False,
                              help_text='Shared by every version of one template.')
    version = models.PositiveIntegerField(default=1)
    based_on = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+', help_text='The version this one was started from.')
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='other')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    is_active = models.BooleanField(
        default=False, help_text='Offered when applying a template to a ticket (approved versions only).')
    is_example = models.BooleanField(default=False, help_text='A built-in example; review before use.')
    # 115.7: recommended for tickets of this classification (any match counts; none = never recommended
    # by classification, only by its use on similar resolved tickets).
    recommend_ticket_types = models.ManyToManyField('psa.TicketType', blank=True, related_name='+',
                                                    help_text='Recommend for tickets of these types.')
    recommend_queues = models.ManyToManyField('psa.Queue', blank=True, related_name='+',
                                              help_text='Recommend for tickets in these queues.')
    recommend_priorities = models.ManyToManyField('psa.TicketPriority', blank=True, related_name='+',
                                                  help_text='Recommend for tickets of these priorities.')
    recommend_keywords = models.CharField(
        max_length=500, blank=True,
        help_text='Comma-separated words; a ticket whose subject contains one is recommended this template.')
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    approved_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'si_checklist_templates'
        ordering = ['name', '-version']
        constraints = [
            models.UniqueConstraint(fields=['family', 'version'], name='si_checklist_template_family_version'),
        ]
        indexes = [models.Index(fields=['status', 'is_active'])]

    def __str__(self):
        return f'{self.name} (v{self.version})'

    @property
    def is_draft(self):
        return self.status == self.STATUS_DRAFT

    @property
    def is_applicable(self):
        """May be applied to tickets."""
        return self.status == self.STATUS_APPROVED and self.is_active


class ChecklistTemplateStep(models.Model):
    BRANCH_CHOICES = [
        ('', 'Always (after the step it depends on)'),
        ('pass', 'Only when that step passed'),
        ('fail', 'Only when that step failed'),
    ]

    template = models.ForeignKey(ChecklistTemplate, on_delete=models.CASCADE, related_name='steps')
    order = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    rollback_instructions = models.TextField(blank=True)
    procedure_reference = models.CharField(
        max_length=300, blank=True,
        help_text='Script or procedure to follow, as a reference only. Nothing is ever run from a checklist.')
    required = models.BooleanField(default=True)
    estimated_minutes = models.PositiveIntegerField(null=True, blank=True)
    requires_evidence = models.BooleanField(default=False)
    requires_customer_ack = models.BooleanField(default=False)
    requires_approval = models.BooleanField(default=False)
    depends_on = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='dependents')
    branch_on = models.CharField(max_length=4, choices=BRANCH_CHOICES, blank=True, default='')
    kb_article = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    # 115.9: when an onsite visit step is done (the visit sheet groups by it).
    phase = models.CharField(max_length=8, blank=True, default='', choices=[
        ('', 'Any time'), ('pre', 'Before the visit'), ('onsite', 'On site'), ('post', 'After the visit')])
    # 115.7: sub-items copied to the ticket step as ChecklistSubtask rows (list of titles).
    subtasks = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'si_checklist_template_steps'
        ordering = ['order', 'pk']

    def __str__(self):
        return self.title
