"""Questions to a customer, answered in the portal (158)."""
import hashlib
import json

from django.conf import settings
from django.db import models

from core.models import Organization

from .findings import CryptoException
from .planning import MigrationPlan


class CustomerRequest(models.Model):
    """The customer reads exactly the stored text and plan. An answer changes
    nothing by itself: staff still decide."""
    KINDS = (('exception', 'Accept a risk for a limited time'), ('plan', 'Review a migration plan'),
             ('attestation', 'Confirm a fact'), ('question', 'Answer a question'), ('completed', 'Review completed work'))
    YES_NO = frozenset({'exception', 'plan', 'attestation', 'completed'})
    OPEN, ACCEPTED, DECLINED, ANSWERED, WITHDRAWN = 'open', 'accepted', 'declined', 'answered', 'withdrawn'
    STATUSES = ((OPEN, 'Waiting for the customer'), (ACCEPTED, 'Agreed'), (DECLINED, 'Declined'), (ANSWERED, 'Answered'),
                (WITHDRAWN, 'Withdrawn'))

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=12, choices=KINDS)
    exception = models.ForeignKey(CryptoException, on_delete=models.CASCADE, null=True, blank=True, related_name='requests')
    plan = models.ForeignKey(MigrationPlan, on_delete=models.CASCADE, null=True, blank=True, related_name='requests')
    title = models.CharField(max_length=200)
    text = models.TextField('what the customer reads', max_length=4000)
    content = models.JSONField(default=dict, blank=True)
    due_on = models.DateField('answer wanted by', null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=OPEN)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    answer = models.TextField(max_length=4000, blank=True)
    answer_name = models.CharField(max_length=200, blank=True)
    answered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    answered_at = models.DateTimeField(null=True, blank=True)
    answered_text_sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        db_table = 'crypto_security_customer_request'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'status'], name='crypto_request_state')]

    def __str__(self):
        return self.title

    @property
    def yes_no(self):
        return self.kind in self.YES_NO

    @property
    def sha256(self):
        return hashlib.sha256(json.dumps([self.title, self.text, self.content], sort_keys=True).encode()).hexdigest()
