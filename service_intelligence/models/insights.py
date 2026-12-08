"""Models added when the remaining Phase 115 parts shipped:

ResponseReview      115.2 / 115.4: one "Analyze response" run in the reply
                    editor — score, concern categories and what the
                    technician did with the rewrites. The reply text is
                    never stored (it may hold the very secret a check
                    caught); communication quality reporting reads these.
IntelligenceOutput  115.10 / 115.11 / 115.12: a proposal or review waiting
                    for a person — a generated workflow (inactive until
                    approved), a closure review, knowledge suggestions or a
                    coaching summary. Nothing in one acts by itself.
ChecklistSubtask    115.7: the sub-items of one ticket checklist step. A step
                    with an open required subtask cannot be completed.
"""
from django.conf import settings as django_settings
from django.db import models


class ResponseReview(models.Model):
    SOURCE_HEURISTIC = 'heuristic'
    SOURCE_AI = 'ai'
    SOURCES = [(SOURCE_HEURISTIC, 'Built-in checks'), (SOURCE_AI, 'Built-in checks and AI review')]

    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='+')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                             related_name='+')
    source = models.CharField(max_length=10, choices=SOURCES, default=SOURCE_HEURISTIC)
    score = models.PositiveSmallIntegerField(null=True, blank=True,
                                             help_text='0–100; empty when scoring is not available.')
    concern_counts = models.JSONField(default=dict, blank=True, help_text='{category: number of concerns}')
    concerns = models.JSONField(default=list, blank=True,
                                help_text='[{category, message}] — never the reply text itself.')
    word_count = models.PositiveIntegerField(default=0)
    rewrites_offered = models.PositiveSmallIntegerField(default=0)
    rewrites_accepted = models.PositiveSmallIntegerField(default=0)
    rewrites_rejected = models.PositiveSmallIntegerField(default=0)
    model_label = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'si_response_reviews'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'created_at']),
                   models.Index(fields=['user', 'created_at'])]

    def __str__(self):
        return f'response review {self.pk} on {self.ticket_id} ({self.score})'


class IntelligenceOutput(models.Model):
    KIND_WORKFLOW = 'workflow'
    KIND_CLOSURE_REVIEW = 'closure_review'
    KIND_KNOWLEDGE = 'knowledge'
    KIND_COACHING = 'coaching'
    KINDS = [(KIND_WORKFLOW, 'Proposed workflow'), (KIND_CLOSURE_REVIEW, 'Closure review'),
             (KIND_KNOWLEDGE, 'Knowledge suggestions'), (KIND_COACHING, 'Coaching summary')]

    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_DISMISSED = 'dismissed'
    STATUS_SUPERSEDED = 'superseded'
    STATUSES = [(STATUS_PENDING, 'Waiting for review'), (STATUS_ACCEPTED, 'Approved'),
                (STATUS_DISMISSED, 'Dismissed'), (STATUS_SUPERSEDED, 'Replaced by a newer one')]

    SOURCE_HEURISTIC = 'heuristic'
    SOURCE_AI = 'ai'
    SOURCES = [(SOURCE_HEURISTIC, 'Built-in rules'), (SOURCE_AI, 'AI-generated')]

    kind = models.CharField(max_length=20, choices=KINDS)
    status = models.CharField(max_length=12, choices=STATUSES, default=STATUS_PENDING)
    source = models.CharField(max_length=10, choices=SOURCES, default=SOURCE_HEURISTIC)
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, null=True, blank=True,
                               related_name='si_intelligence_outputs')
    requested_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='+')
    result = models.JSONField(default=dict, blank=True)
    model_label = models.CharField(max_length=150, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'si_intelligence_outputs'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['ticket', 'kind', 'status']),
                   models.Index(fields=['status', 'created_at'])]

    def __str__(self):
        return f'{self.get_kind_display()} {self.pk} ({self.status})'

    @property
    def is_pending(self):
        return self.status == self.STATUS_PENDING


class ChecklistSubtask(models.Model):
    item = models.ForeignKey('psa.TicketChecklistItem', on_delete=models.CASCADE, related_name='si_subtasks')
    title = models.CharField(max_length=300)
    order = models.PositiveIntegerField(default=0)
    required = models.BooleanField(default=True)
    is_done = models.BooleanField(default=False)
    done_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                blank=True, related_name='+')
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'si_checklist_subtasks'
        ordering = ['order', 'pk']

    def __str__(self):
        return self.title
