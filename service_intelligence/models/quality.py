"""115.11 Quality Intelligence: closure requirements and audited overrides.

ClosureRequirementPolicy  which requirements a ticket must meet before it can
                          move to a resolved/closed status, per scope
                          (installation, customer, queue, ticket type, priority).
TicketClosureRecord       per-ticket facts the requirements read that the
                          ticket itself has no field for (root cause, customer
                          confirmation, supervisor approval, documentation,
                          post-resolution test) and the start of the current
                          closure cycle (the last reopen).
ClosureOverride           an authorized user's audited decision to close
                          without some requirements, with a reason.

Nothing here works with AI. With no policy rows (the default) closing works
exactly as before. The checks live in service_intelligence/quality.py.
"""
from django.conf import settings
from django.db import models

# Requirement keys: a fixed set. Titles are what technicians see.
REQ_CHECKLIST = 'checklist_complete'
REQ_ROOT_CAUSE = 'root_cause_documented'
REQ_RESOLUTION = 'resolution_documented'
REQ_EVIDENCE = 'evidence_attached'
REQ_NOTIFIED = 'customer_notified'
REQ_CONFIRMED = 'customer_confirmed'
REQ_APPROVAL = 'supervisor_approval'
REQ_DOCUMENTATION = 'documentation_updated'
REQ_POST_TEST = 'post_resolution_test'
REQ_TIME = 'time_entries_present'

REQUIREMENT_CHOICES = [
    (REQ_CHECKLIST, 'Required checklist steps done'),
    (REQ_ROOT_CAUSE, 'Root cause documented'),
    (REQ_RESOLUTION, 'Resolution documented'),
    (REQ_EVIDENCE, 'Evidence attached'),
    (REQ_NOTIFIED, 'Customer notified'),
    (REQ_CONFIRMED, 'Customer confirmed the fix'),
    (REQ_APPROVAL, 'Supervisor approval'),
    (REQ_DOCUMENTATION, 'Documentation updated'),
    (REQ_POST_TEST, 'Post-resolution test recorded'),
    (REQ_TIME, 'Time entries logged'),
]
REQUIREMENT_KEYS = [k for k, _ in REQUIREMENT_CHOICES]

SCOPE_INSTALLATION = 'installation'
SCOPE_CUSTOMER = 'customer'
SCOPE_QUEUE = 'queue'
SCOPE_TICKET_TYPE = 'ticket_type'
SCOPE_PRIORITY = 'priority'

SCOPE_CHOICES = [
    (SCOPE_INSTALLATION, 'Installation-wide'),
    (SCOPE_CUSTOMER, 'Customer'),
    (SCOPE_QUEUE, 'Queue'),
    (SCOPE_TICKET_TYPE, 'Ticket category (type)'),
    (SCOPE_PRIORITY, 'Priority'),
]

# Most specific first. A customer's own rule beats its queue's, the queue's
# beats the category's, the category's beats the priority's, and every one
# beats the installation-wide rule, except an installation-wide rule marked
# mandatory, which nothing more specific can switch off.
SCOPE_PRECEDENCE = [SCOPE_CUSTOMER, SCOPE_QUEUE, SCOPE_TICKET_TYPE, SCOPE_PRIORITY, SCOPE_INSTALLATION]

# scope -> the policy field naming its target (None for installation-wide)
SCOPE_TARGET_FIELD = {
    SCOPE_INSTALLATION: None,
    SCOPE_CUSTOMER: 'organization',
    SCOPE_QUEUE: 'queue',
    SCOPE_TICKET_TYPE: 'ticket_type',
    SCOPE_PRIORITY: 'priority',
}


class ClosureRequirementPolicy(models.Model):
    """One requirement at one scope. `enabled=False` at a more specific scope
    switches an inherited requirement off there (unless the installation-wide
    rule is mandatory)."""

    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES, default=SCOPE_INSTALLATION)
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+', help_text='Customer (scope "customer")')
    queue = models.ForeignKey('psa.Queue', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    ticket_type = models.ForeignKey('psa.TicketType', on_delete=models.CASCADE, null=True, blank=True,
                                    related_name='+')
    priority = models.ForeignKey('psa.TicketPriority', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='+')
    requirement = models.CharField(max_length=40, choices=REQUIREMENT_CHOICES)
    enabled = models.BooleanField(default=True,
                                  help_text='Off at a specific scope relaxes an inherited requirement there.')
    mandatory = models.BooleanField(
        default=False,
        help_text='Installation-wide only: more specific scopes cannot switch this requirement off.')
    guidance = models.CharField(max_length=500, blank=True,
                                help_text='Shown to technicians next to the requirement.')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['scope', 'requirement', 'pk']
        verbose_name = 'closure requirement policy'
        verbose_name_plural = 'closure requirement policies'
        constraints = [
            models.UniqueConstraint(
                fields=['scope', 'organization', 'queue', 'ticket_type', 'priority', 'requirement'],
                name='si_closure_policy_unique_scope_requirement'),
        ]

    def __str__(self):
        return f'{self.get_requirement_display()} @ {self.scope_label}'

    @property
    def target(self):
        field = SCOPE_TARGET_FIELD.get(self.scope)
        return getattr(self, field) if field else None

    @property
    def scope_label(self):
        target = self.target
        label = self.get_scope_display()
        if self.scope == SCOPE_INSTALLATION:
            return label
        return f'{label}: {getattr(target, "code", None) or getattr(target, "name", None) or "—"}'

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.requirement not in REQUIREMENT_KEYS:
            raise ValidationError({'requirement': 'Unknown requirement.'})
        field = SCOPE_TARGET_FIELD.get(self.scope, 'missing')
        if field == 'missing':
            raise ValidationError({'scope': 'Unknown scope.'})
        for other in ('organization', 'queue', 'ticket_type', 'priority'):
            if other != field and getattr(self, f'{other}_id'):
                raise ValidationError(f'A {self.get_scope_display().lower()} rule cannot name a {other}.')
        if field and not getattr(self, f'{field}_id'):
            raise ValidationError({field: f'Pick the {self.get_scope_display().lower()} this rule applies to.'})
        if self.mandatory and self.scope != SCOPE_INSTALLATION:
            raise ValidationError({'mandatory': 'Only installation-wide rules can be mandatory.'})
        if self.mandatory and not self.enabled:
            raise ValidationError({'mandatory': 'A mandatory rule must be enabled.'})


class TicketClosureRecord(models.Model):
    """What has been recorded on a ticket for its closure requirements.

    `cycle_started_at` is set when a closed ticket is reopened: approvals,
    confirmations, tests and overrides from before it no longer count (the
    fix did not hold). Text such as the root cause stays and still counts.
    """

    ticket = models.OneToOneField('psa.Ticket', on_delete=models.CASCADE, related_name='si_closure_record')
    cycle_started_at = models.DateTimeField(null=True, blank=True)

    root_cause = models.TextField(blank=True)
    root_cause_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')
    root_cause_at = models.DateTimeField(null=True, blank=True)

    customer_confirmed_at = models.DateTimeField(null=True, blank=True)
    customer_confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                              blank=True, related_name='+',
                                              help_text='Who recorded the confirmation')
    customer_confirmation_note = models.CharField(max_length=1000, blank=True,
                                                  help_text='How and by whom the customer confirmed')

    supervisor_approved_at = models.DateTimeField(null=True, blank=True)
    supervisor_approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                               blank=True, related_name='+')
    supervisor_approval_note = models.CharField(max_length=1000, blank=True)

    documentation_updated_at = models.DateTimeField(null=True, blank=True)
    documentation_updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                                 blank=True, related_name='+')
    documentation_note = models.CharField(max_length=1000, blank=True,
                                          help_text='What was updated (article, document, diagram)')

    post_test_at = models.DateTimeField(null=True, blank=True)
    post_test_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    post_test_passed = models.BooleanField(default=False)
    post_test_note = models.CharField(max_length=1000, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ticket closure record'

    def __str__(self):
        return f'Closure record for ticket {self.ticket_id}'

    def in_cycle(self, when):
        """True when `when` is set and falls in the current closure cycle."""
        return bool(when) and (self.cycle_started_at is None or when >= self.cycle_started_at)


class ClosureOverride(models.Model):
    """An authorized user closed (or allowed closing) without some
    requirements. Counts until the ticket is reopened."""

    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='si_closure_overrides')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                             related_name='+')
    requirements = models.JSONField(default=list, help_text='Requirement keys overridden')
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        verbose_name = 'closure override'

    def __str__(self):
        return f'Override on ticket {self.ticket_id}: {", ".join(self.requirements)}'


# Reopen tracking (starts a new closure cycle). Imported here because the
# app's AppConfig belongs to the shared Service Intelligence shell.
from service_intelligence import quality_signals  # noqa: E402,F401
