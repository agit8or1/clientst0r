"""116.24: documentation update proposals raised from a ticket.

A technician who learns something while resolving a ticket proposes a change
to a customer's documentation: a Customer 360 record (any record registered
with customer360.verification, plus vendor accounts), a document, or a new
piece of documentation for the customer. A second person holding the
record's own edit permission approves or rejects it.

The review itself is a psa.PSAApproval row (kind ``change``) tied to the
ticket, so the proposal is listed in the existing Approvals queue and My
Work; this table keeps what the approval row cannot: the target record and
the proposed text. Approving records the decision only: the reviewer changes
the record through its own page, so nothing is applied automatically.
"""
from django.conf import settings
from django.db import models


class DocumentationProposal(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending review'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_WITHDRAWN, 'Withdrawn'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_doc_proposals')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='c360_doc_proposals')
    ticket_number = models.CharField(max_length=40, blank=True,
                                     help_text='Kept when the ticket is deleted.')
    # "app_label.model_name" and pk of the record to change; empty for new documentation.
    target_key = models.CharField(max_length=100, blank=True)
    target_id = models.PositiveBigIntegerField(null=True, blank=True)
    target_label = models.CharField(max_length=255)
    summary = models.CharField('What should change', max_length=200)
    proposed_change = models.TextField('Proposed update', max_length=10000)
    reason = models.TextField('Why (from the ticket)', blank=True, max_length=4000)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    approval = models.OneToOneField('psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='c360_doc_proposal')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True, max_length=4000)

    class Meta:
        db_table = 'c360_doc_proposals'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['organization', 'status', '-created_at']),
            models.Index(fields=['target_key', 'target_id']),
        ]

    def __str__(self):
        return f'Documentation update #{self.pk}: {self.summary}'

    @property
    def is_pending(self):
        return self.status == self.STATUS_PENDING

    @property
    def tone(self):
        return {self.STATUS_PENDING: 'open', self.STATUS_APPROVED: 'done',
                self.STATUS_REJECTED: 'danger'}.get(self.status, 'neutral')
