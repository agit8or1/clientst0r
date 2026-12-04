"""Communication Intelligence models (roadmap 115.1 and 115.3).

CommunicationRule        a check on technician replies to customers, with an
                         enforcement level and a scope (installation, queue,
                         customer, contact, technician, role, ticket type or
                         priority). The checks themselves live in
                         service_intelligence/communication.py (a registry, so
                         an AI-backed check can be added later without a
                         schema change).
CommunicationPreference  how a customer, or one of its contacts, wants to be
                         written to. A contact's preference overrides the
                         customer's field by field.
ReplyCheckRecord         audit of one check that found something: findings,
                         and what happened (sent, acknowledged, corrected,
                         blocked, held, approved, rejected, exception).
HeldReply                a public reply held for supervisor approval. Never
                         sent automatically: only an authorized approver (not
                         the author) sends it, or the author withdraws it.

No rule exists on a new install, so replying behaves exactly as before until
an administrator adds one.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

LEVEL_DISABLED = 'disabled'
LEVEL_INFO = 'info'
LEVEL_WARN = 'warn'
LEVEL_ACKNOWLEDGE = 'acknowledge'
LEVEL_CORRECT = 'correct'
LEVEL_APPROVAL = 'supervisor_approval'

LEVEL_CHOICES = [
    (LEVEL_DISABLED, 'Disabled'),
    (LEVEL_INFO, 'Informational'),
    (LEVEL_WARN, 'Warn before sending'),
    (LEVEL_ACKNOWLEDGE, 'Require acknowledgment'),
    (LEVEL_CORRECT, 'Require correction'),
    (LEVEL_APPROVAL, 'Require supervisor approval'),
]
LEVEL_RANK = {key: i for i, (key, _label) in enumerate(LEVEL_CHOICES)}

# Scopes from least to most specific. The most specific matching rule for a
# check wins, except that a mandatory installation rule always applies too.
# Customer commitments sit above technician and role adjustments so that a
# per-technician setting never relaxes what a customer was promised.
SCOPE_INSTALLATION = 'installation'
SCOPE_CHOICES = [
    (SCOPE_INSTALLATION, 'Installation (everyone)'),
    ('queue', 'Service team / queue'),
    ('ticket_type', 'Ticket category'),
    ('priority', 'Priority'),
    ('role', 'Technician role'),
    ('technician', 'Technician'),
    ('customer', 'Customer'),
    ('contact', 'Contact'),
]
SCOPE_RANK = {key: i for i, (key, _label) in enumerate(SCOPE_CHOICES)}
# scope -> the model field holding its target
SCOPE_FIELD = {
    'queue': 'queue',
    'ticket_type': 'ticket_type',
    'priority': 'priority',
    'role': 'role',
    'technician': 'technician',
    'customer': 'organization',
    'contact': 'contact',
}


class CommunicationRule(models.Model):
    name = models.CharField(max_length=120)
    rule_key = models.CharField(
        max_length=40, db_index=True,
        help_text='Which check runs (see service_intelligence.communication.CHECKERS).')
    parameters = models.JSONField(default=dict, blank=True)
    level = models.CharField(max_length=24, choices=LEVEL_CHOICES, default=LEVEL_WARN)
    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES, default=SCOPE_INSTALLATION)
    queue = models.ForeignKey('psa.Queue', on_delete=models.CASCADE, null=True, blank=True,
                              related_name='+')
    ticket_type = models.ForeignKey('psa.TicketType', on_delete=models.CASCADE, null=True, blank=True,
                                    related_name='+')
    priority = models.ForeignKey('psa.TicketPriority', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='+')
    role = models.ForeignKey('accounts.RoleTemplate', on_delete=models.CASCADE, null=True, blank=True,
                             related_name='+')
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True,
                                   blank=True, related_name='+')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    contact = models.ForeignKey('assets.Contact', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='+')
    mandatory = models.BooleanField(
        default=False,
        help_text='Installation rules only: always applies at this level; a more specific rule '
                  'cannot relax or switch it off.')
    is_active = models.BooleanField(default=True)
    guidance = models.TextField(blank=True, help_text='Shown to technicians with a finding.')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'si_communication_rules'
        ordering = ['rule_key', 'scope', 'name']
        indexes = [models.Index(fields=['is_active', 'scope'])]

    def __str__(self):
        return f'{self.name} ({self.get_level_display()}, {self.source_label})'

    @property
    def target(self):
        field = SCOPE_FIELD.get(self.scope)
        return getattr(self, field) if field else None

    @property
    def source_label(self):
        label = dict(SCOPE_CHOICES).get(self.scope, self.scope)
        if self.scope == SCOPE_INSTALLATION:
            return label
        target = self.target
        if self.scope == 'technician' and target is not None:
            name = target.get_full_name() or target.username
        elif self.scope == 'contact' and target is not None:
            name = f'{target.first_name} {target.last_name}'.strip()
        else:
            name = str(target) if target is not None else '?'
        return f'{label}: {name}'

    def clean(self):
        from service_intelligence.communication import CHECKERS
        errors = {}
        checker = CHECKERS.get(self.rule_key)
        if checker is None:
            errors['rule_key'] = 'Unknown check.'
        for scope, field in SCOPE_FIELD.items():
            has = getattr(self, f'{field}_id') is not None
            if scope == self.scope and not has:
                errors[field] = 'Choose who this rule applies to.'
            elif scope != self.scope and has:
                errors[field] = 'Only the field of the chosen scope may be set.'
        if self.mandatory and self.scope != SCOPE_INSTALLATION:
            errors['mandatory'] = 'Only installation rules can be mandatory.'
        if self.mandatory and self.level == LEVEL_DISABLED:
            errors['mandatory'] = 'A mandatory rule needs an enforcement level other than Disabled.'
        if self.scope == 'contact' and self.contact_id and self.organization_id:
            errors['organization'] = 'A contact rule names only the contact.'
        if checker is not None and not errors:
            try:
                self.parameters = checker.clean_params(self.parameters or {})
            except ValueError as exc:
                errors['__all__'] = str(exc)
        if errors:
            raise ValidationError(errors)


TECH_LEVEL_CHOICES = [('', 'No preference'), ('simple', 'Simple, non-technical'),
                      ('standard', 'Standard'), ('technical', 'Technical')]
LENGTH_CHOICES = [('', 'No preference'), ('short', 'Short'), ('medium', 'Medium'), ('detailed', 'Detailed')]
FORMAT_CHOICES = [('', 'No preference'), ('step_by_step', 'Step by step'),
                  ('summary_with_eta', 'Summary with estimated time'),
                  ('detailed_findings', 'Detailed findings')]
PREFERENCE_FIELDS = ('technical_level', 'preferred_length', 'format', 'notes')


class CommunicationPreference(models.Model):
    """One row per customer (contact empty) and per contact. Blank fields
    inherit: a contact's empty field falls back to the customer's."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    contact = models.ForeignKey('assets.Contact', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='+')
    technical_level = models.CharField(max_length=16, choices=TECH_LEVEL_CHOICES, blank=True)
    preferred_length = models.CharField(max_length=16, choices=LENGTH_CHOICES, blank=True)
    format = models.CharField(max_length=24, choices=FORMAT_CHOICES, blank=True)
    notes = models.TextField(blank=True, max_length=2000,
                             help_text='Language notes, e.g. "prefers plain English, no acronyms".')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'si_communication_preferences'
        constraints = [
            models.UniqueConstraint(fields=['organization', 'contact'], name='si_comm_pref_org_contact_uniq'),
            models.UniqueConstraint(fields=['organization'], condition=models.Q(contact__isnull=True),
                                    name='si_comm_pref_org_default_uniq'),
        ]

    def __str__(self):
        return f'communication preference {self.organization_id}/{self.contact_id or "-"}'

    def clean(self):
        if self.contact_id and self.contact.organization_id != self.organization_id:
            raise ValidationError({'contact': 'The contact belongs to another customer.'})

    @property
    def is_empty(self):
        return not any(getattr(self, f) for f in PREFERENCE_FIELDS)


DECISION_CHOICES = [
    ('sent', 'Sent with findings shown'),
    ('acknowledged', 'Sent after acknowledgment'),
    ('needs_ack', 'Not sent: acknowledgment needed'),
    ('blocked', 'Not sent: correction needed'),
    ('corrected', 'Sent after correction'),
    ('held', 'Held for supervisor approval'),
    ('approved', 'Approved and sent'),
    ('rejected', 'Rejected by approver'),
    ('withdrawn', 'Withdrawn by author'),
    ('exception', 'Sent by authorized exception'),
]


class ReplyCheckRecord(models.Model):
    """Audit of a reply check that found something. The reply text is not
    stored here (it may hold the very secret a rule caught); a held reply
    keeps its text on HeldReply until it is decided."""
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='+')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                             related_name='+')
    channel = models.CharField(max_length=16, default='web')
    findings = models.JSONField(default=list)
    decision = models.CharField(max_length=16, choices=DECISION_CHOICES, db_index=True)
    word_count = models.PositiveIntegerField(default=0)
    comment = models.ForeignKey('psa.TicketComment', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    exception_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+')
    exception_reason = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True,
                                       help_text='Set on a refused attempt once a later attempt was sent.')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'si_reply_check_records'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['ticket', 'user', 'decision'])]

    def __str__(self):
        return f'reply check {self.pk} on {self.ticket_id}: {self.decision}'


class HeldReply(models.Model):
    STATUS_CHOICES = [('pending', 'Waiting for approval'), ('sent', 'Approved and sent'),
                      ('rejected', 'Rejected'), ('withdrawn', 'Withdrawn')]
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='+')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    body = models.TextField()
    send_email = models.BooleanField(default=False)
    cc_emails = models.JSONField(default=list, blank=True)
    parent_comment = models.ForeignKey('psa.TicketComment', on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name='+')
    check_record = models.OneToOneField(ReplyCheckRecord, on_delete=models.PROTECT, related_name='held')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending', db_index=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    comment = models.ForeignKey('psa.TicketComment', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'si_held_replies'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['ticket', 'status'])]

    def __str__(self):
        return f'held reply {self.pk} on {self.ticket_id} ({self.status})'
