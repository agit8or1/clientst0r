"""115.5 / 115.6 Resolution Intelligence (OPTIONAL AI): troubleshooting
suggestions and internal AI notes, plus the usage ledger behind the hub's
limits (service_intelligence.limits).

Storage choice: a small model of our own (ResolutionOutput) rather than a new
psa_ai.AISuggestion kind. AISuggestion is shared by reply / action / triage /
handoff drafts and its kind choices live in a psa_ai migration that other
Service Intelligence parts (115.2) also extend; a separate table keeps the
review states, the input hash used for de-duplication and the link to the
comment an accepted note became in one place, with no psa_ai migration.

Nothing stored here is ever customer visible: a pending output is shown only
in the technician panel (labelled unverified); an accepted one becomes an
internal TicketComment (is_internal=True, source='ai_note').
"""
from django.conf import settings as django_settings
from django.db import models


class ResolutionSettings(models.Model):
    """When internal AI notes are written automatically (115.6). One row,
    pk=1; `load()` never creates it and the unsaved defaults switch every
    automatic mode off. Every automatic mode also needs the hub switch
    `automatic_internal_notes` (ServiceIntelligenceSettings) and the master AI
    switch; on-demand notes and suggestions need none of these fields."""
    notes_on_ticket_created = models.BooleanField(
        default=False, help_text='Write an internal AI note when a ticket is created.')
    notes_on_customer_reply = models.BooleanField(
        default=False, help_text='Write a new note when the customer adds significant new information (a reply).')
    notes_on_escalation = models.BooleanField(
        default=False, help_text='Write a note when a ticket is escalated.')
    notes_after_unresolved_hours = models.PositiveIntegerField(
        default=0, help_text='Write a note when a ticket is still open this many hours after it was created. '
                             '0 means never.')
    min_minutes_between_auto_notes = models.PositiveIntegerField(
        default=60, help_text='Automatic notes on one ticket are at least this many minutes apart.')
    max_auto_notes_per_run = models.PositiveIntegerField(
        default=20, help_text='Automatic notes the scheduled task writes per run at most.')

    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    AUTO_MODES = ('notes_on_ticket_created', 'notes_on_customer_reply', 'notes_on_escalation',
                  'notes_after_unresolved_hours')

    class Meta:
        verbose_name = 'Resolution Intelligence settings'
        verbose_name_plural = 'Resolution Intelligence settings'

    def __str__(self) -> str:
        return 'Resolution Intelligence settings'

    @classmethod
    def load(cls):
        try:
            return cls.objects.filter(pk=1).first() or cls(pk=1)
        except Exception:  # noqa: BLE001 — table missing before migrate: defaults (all off)
            return cls(pk=1)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def any_auto_mode(self) -> bool:
        return bool(self.notes_on_ticket_created or self.notes_on_customer_reply or self.notes_on_escalation
                    or self.notes_after_unresolved_hours)


class ResolutionOutput(models.Model):
    """One AI output on a ticket: troubleshooting suggestions (115.5) or an
    internal note (115.6), awaiting technician review until accepted or
    dismissed."""
    KIND_SUGGESTIONS = 'suggestions'
    KIND_NOTE = 'internal_note'
    KINDS = [(KIND_SUGGESTIONS, 'Suggested solutions'), (KIND_NOTE, 'AI internal note')]

    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_DISMISSED = 'dismissed'
    STATUS_SUPERSEDED = 'superseded'
    STATUSES = [(STATUS_PENDING, 'Awaiting review'), (STATUS_ACCEPTED, 'Accepted as internal note'),
                (STATUS_DISMISSED, 'Dismissed'), (STATUS_SUPERSEDED, 'Replaced by a newer output')]

    TRIGGER_ON_DEMAND = 'on_demand'
    TRIGGER_CREATED = 'ticket_created'
    TRIGGER_CUSTOMER_REPLY = 'customer_reply'
    TRIGGER_ESCALATION = 'escalation'
    TRIGGER_UNRESOLVED = 'unresolved'
    TRIGGERS = [(TRIGGER_ON_DEMAND, 'On demand'), (TRIGGER_CREATED, 'Ticket created'),
                (TRIGGER_CUSTOMER_REPLY, 'New customer information'), (TRIGGER_ESCALATION, 'Escalation'),
                (TRIGGER_UNRESOLVED, 'Unresolved for a while')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='si_resolution_outputs')
    kind = models.CharField(max_length=20, choices=KINDS)
    status = models.CharField(max_length=20, choices=STATUSES, default=STATUS_PENDING)
    trigger = models.CharField(max_length=20, choices=TRIGGERS, default=TRIGGER_ON_DEMAND)
    requested_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+',
                                     help_text='The technician whose access bounded the context.')
    result = models.JSONField(default=dict, blank=True, help_text='The validated, structured output.')
    input_hash = models.CharField(max_length=64, db_index=True,
                                  help_text='SHA-256 of the redacted prompt input, for de-duplication.')
    model_label = models.CharField(max_length=150, blank=True)
    prompt_version = models.CharField(max_length=40, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    comment = models.ForeignKey('psa.TicketComment', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+', help_text='The internal comment an accepted output became.')

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['ticket', 'kind', 'status']),
                   models.Index(fields=['status', 'created_at'])]

    def __str__(self) -> str:
        return f'{self.get_kind_display()} on ticket {self.ticket_id} ({self.status})'

    @property
    def is_pending(self) -> bool:
        return self.status == self.STATUS_PENDING


class ResolutionTrigger(models.Model):
    """An automatic note request waiting for the scheduled task, so a ticket
    save or a customer reply never waits on a model provider. One open row
    per ticket at most (de-duplicated when queued)."""
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='+')
    trigger = models.CharField(max_length=20, choices=ResolutionOutput.TRIGGERS)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=300, blank=True)
    output = models.ForeignKey(ResolutionOutput, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+')

    class Meta:
        ordering = ['created_at', 'pk']
        indexes = [models.Index(fields=['processed_at', 'created_at']),
                   models.Index(fields=['ticket', 'trigger', 'created_at'])]

    def __str__(self) -> str:
        return f'{self.trigger} on ticket {self.ticket_id}'


class AIUsage(models.Model):
    """One Service Intelligence AI request, counted against the hub's limits
    (service_intelligence.limits.check_and_count) before any provider call."""
    user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                             blank=True, related_name='+')
    organization = models.ForeignKey('core.Organization', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    feature = models.CharField(max_length=40, blank=True)
    tokens = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'created_at'])]

    def __str__(self) -> str:
        return f'{self.feature} by {self.user_id} at {self.created_at:%Y-%m-%d %H:%M}'
