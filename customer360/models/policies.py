"""Customer support policies (Phase 116.10 – 116.12).

* SupportPolicy          — a customer's support policy, versioned: saving an
                           edit adds a new row (version + 1) and the previous
                           one stops being current; old versions are kept.
                           SLA figures are not stored: they are read from the
                           active contract and ``Organization.sla_overrides``
                           (customer360.policies.sla_summary). Authorized
                           requestors are the 116.4 contact roles.
* PolicyChecklistRule    — ticket type and / or queue -> a 115.7 checklist
                           template family. New matching tickets get the
                           family's approved, active version attached
                           (customer360.policies.apply_policy_checklists).
* PolicyInstructionAck   — a technician acknowledged the critical
                           instructions of one policy version on one ticket.

Communication rules (115.1) and closure requirements (115.11) stay in
Service Intelligence; nothing here repeats them.
"""
from django.conf import settings
from django.db import models

__all__ = ['SupportPolicy', 'PolicyChecklistRule', 'PolicyInstructionAck', 'PROCEDURE_KINDS']

PROCEDURE_KINDS = [
    ('onboarding', 'Onboarding'),
    ('offboarding', 'Offboarding'),
    ('provisioning', 'Provisioning'),
    ('disposal', 'Disposal'),
]


def _process_fk(kind):
    return models.ForeignKey('processes.Process', on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='+', verbose_name=f'{kind} runbook')


def _document_fk(kind):
    return models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='+', verbose_name=f'{kind} document')


class SupportPolicy(models.Model):
    """One version of a customer's support policy (116.10)."""
    REQUESTORS_ANYONE = 'anyone'
    REQUESTORS_AUTHORIZED = 'authorized'
    REQUESTOR_CHOICES = [
        (REQUESTORS_ANYONE, 'Anyone at the customer may request work'),
        (REQUESTORS_AUTHORIZED, 'Only authorized requestors (others get a notice on the ticket)'),
    ]

    # Fields copied to the next version and compared for the audit entry.
    POLICY_FIELDS = (
        'support_hours', 'sla_notes', 'emergency_procedure', 'requestor_rule', 'change_approval',
        'maintenance_windows', 'onsite_access', 'remote_access',
        'onboarding_process', 'onboarding_document', 'offboarding_process', 'offboarding_document',
        'provisioning_process', 'provisioning_document', 'disposal_process', 'disposal_document',
        'procedure_notes', 'software_install_approval', 'purchasing_approval', 'escalation',
        'notification_requirements', 'technician_instructions', 'instructions_critical',
    )

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_support_policies')
    version = models.PositiveIntegerField(default=1)
    is_current = models.BooleanField(default=True)

    support_hours = models.TextField(
        blank=True, max_length=2000,
        help_text='When this customer is supported and what happens after hours. The business hours '
                  'and holidays on the customer profile are shown next to it.')
    sla_notes = models.TextField(
        'SLA notes', blank=True, max_length=2000,
        help_text='Anything about response and resolution targets the contract does not say. '
                  'The targets themselves come from the contract and the customer SLA overrides.')
    emergency_procedure = models.TextField(blank=True, max_length=4000)
    requestor_rule = models.CharField('Who may request work', max_length=20, choices=REQUESTOR_CHOICES,
                                      default=REQUESTORS_ANYONE)
    change_approval = models.TextField(
        blank=True, max_length=2000, help_text='Who approves changes and how (e.g. "IT decision maker by e-mail").')
    maintenance_windows = models.TextField(
        blank=True, max_length=2000, help_text='When changes and reboots may be made, e.g. "Sat 22:00–02:00".')
    onsite_access = models.TextField('Onsite access requirements', blank=True, max_length=2000)
    remote_access = models.TextField('Remote access requirements', blank=True, max_length=2000)

    onboarding_process = _process_fk('Onboarding')
    onboarding_document = _document_fk('Onboarding')
    offboarding_process = _process_fk('Offboarding')
    offboarding_document = _document_fk('Offboarding')
    provisioning_process = _process_fk('Provisioning')
    provisioning_document = _document_fk('Provisioning')
    disposal_process = _process_fk('Disposal')
    disposal_document = _document_fk('Disposal')
    procedure_notes = models.TextField(blank=True, max_length=2000)

    software_install_approval = models.TextField('Software install approval', blank=True, max_length=2000)
    purchasing_approval = models.TextField(blank=True, max_length=2000)
    escalation = models.TextField(blank=True, max_length=2000)
    notification_requirements = models.TextField(blank=True, max_length=2000)
    technician_instructions = models.TextField(blank=True, max_length=4000)
    instructions_critical = models.BooleanField(
        'Critical instructions', default=False,
        help_text='Show the technician instructions prominently on every ticket of this customer.')

    change_note = models.CharField('What changed', max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'c360_support_policies'
        ordering = ['organization', '-version']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'version'], name='c360_policy_org_version'),
            models.UniqueConstraint(fields=['organization'], condition=models.Q(is_current=True),
                                    name='c360_policy_one_current'),
        ]

    def __str__(self):
        return f'Support policy v{self.version} of {self.organization}'

    @property
    def has_critical_instructions(self):
        return bool(self.instructions_critical and (self.technician_instructions or '').strip())

    def procedures(self):
        """[(kind, label, process, document)] for the kinds with a link."""
        out = []
        for kind, label in PROCEDURE_KINDS:
            process = getattr(self, f'{kind}_process')
            document = getattr(self, f'{kind}_document')
            if process is not None or document is not None:
                out.append((kind, label, process, document))
        return out


class PolicyChecklistRule(models.Model):
    """Attach a checklist template to this customer's matching new tickets
    (116.12). Blank ticket type / queue = any. The template is followed by
    family: a newer approved version is used once it is approved."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_policy_checklist_rules')
    ticket_type = models.ForeignKey('psa.TicketType', on_delete=models.CASCADE, null=True, blank=True,
                                    related_name='+', verbose_name='Ticket type (category)')
    queue = models.ForeignKey('psa.Queue', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    template = models.ForeignKey('service_intelligence.ChecklistTemplate', on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name='+',
                                 help_text='The version chosen; the family is what is applied.')
    template_family = models.UUIDField(db_index=True)
    template_name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'c360_policy_checklist_rules'
        ordering = ['template_name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['organization', 'ticket_type', 'queue', 'template_family'],
                                    name='c360_policy_rule_unique'),
        ]

    def __str__(self):
        when = ' and '.join(p for p in (
            f'type {self.ticket_type}' if self.ticket_type_id else '',
            f'queue {self.queue}' if self.queue_id else '') if p) or 'every ticket'
        return f'{self.template_name} on {when}'

    def matches(self, ticket):
        return (self.is_active
                and (self.ticket_type_id is None or self.ticket_type_id == ticket.ticket_type_id)
                and (self.queue_id is None or self.queue_id == ticket.queue_id))


class PolicyInstructionAck(models.Model):
    """A technician read the critical instructions of `policy` on `ticket`."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='c360_policy_acks')
    policy = models.ForeignKey(SupportPolicy, on_delete=models.CASCADE, related_name='acknowledgments')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    acknowledged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'c360_policy_instruction_acks'
        ordering = ['-acknowledged_at']
        constraints = [
            models.UniqueConstraint(fields=['ticket', 'policy', 'user'], name='c360_policy_ack_unique'),
        ]

    def __str__(self):
        return f'{self.user} acknowledged {self.policy} on {self.ticket_id}'
