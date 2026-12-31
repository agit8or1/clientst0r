"""Texts written with AI (158, OPTIONAL AI)."""
from django.conf import settings
from django.db import models

from core.models import Organization

from .findings import Finding
from .planning import MigrationPlan


class AIText(models.Model):
    """A proposal. It changes nothing, and only a person can approve it."""
    KINDS = (
        ('explanation', 'Plain explanation'), ('customer_text', 'Text for the customer'), ('checklist', 'Checklist for the work'),
        ('ticket_text', 'Ticket description'), ('vendor_questions', 'Questions for the vendor'), ('guidance', 'What the policy says'),
        ('executive', 'Summary for management'), ('business_review', 'Text for the business review'),
        ('documentation', 'Text for the documentation'), ('plan_summary', 'Summary of the plan'),
        ('comparison', 'Comparison of the approaches'), ('project_summary', 'Project description'), ('quote_text', 'Text for the quote'))
    DRAFT, APPROVED, DISCARDED = 'draft', 'approved', 'discarded'
    STATUSES = ((DRAFT, 'Not checked yet'), (APPROVED, 'Checked and approved'), (DISCARDED, 'Discarded'))

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=20, choices=KINDS)
    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, null=True, blank=True, related_name='ai_texts')
    plan = models.ForeignKey(MigrationPlan, on_delete=models.CASCADE, null=True, blank=True, related_name='ai_texts')
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT)
    text = models.TextField(max_length=12000)
    original = models.TextField(editable=False)
    # Exactly what was sent, so a reviewer can compare the text with it.
    facts = models.JSONField(default=dict, editable=False)
    with_costs = models.BooleanField(default=False, editable=False)
    model_label = models.CharField(max_length=120)
    prompt_version = models.CharField(max_length=40)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'crypto_security_ai_text'
        verbose_name = 'text written with AI'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'status'], name='crypto_ai_text_state')]

    def __str__(self):
        return self.get_kind_display()

    @property
    def edited(self):
        return self.text != self.original
