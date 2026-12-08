"""115.13: installation-wide Service Intelligence switches and limits.

One row (pk=1). `load()` never creates it; the unsaved defaults have every AI
switch off. The switches only govern OPTIONAL AI parts: the non-AI parts
(communication rules, checklists, process flows, closure requirements,
templates) never read them. Check a switch with
service_intelligence.switches.ai_feature_enabled(), which also requires the
master AI switch (SystemSetting.psa_ai_enabled) and honours the customer
exclusions.
"""
from django.conf import settings as django_settings
from django.db import models


class ServiceIntelligenceSettings(models.Model):
    # OPTIONAL AI switches: every one off by default.
    response_analysis = models.BooleanField(
        default=False, help_text='Analyze a reply in the editor before it is sent (115.2).')
    quality_scoring = models.BooleanField(
        default=False, help_text='Give each analyzed reply a communication quality score (115.2, 115.4).')
    response_rewriting = models.BooleanField(
        default=False, help_text='Offer rewrites of a reply; the technician accepts, edits or rejects each (115.2).')
    troubleshooting_suggestions = models.BooleanField(
        default=False, help_text='Suggest likely causes and a diagnostic sequence for a ticket (115.5).')
    automatic_internal_notes = models.BooleanField(
        default=False, help_text='Write structured internal notes, labelled unverified until reviewed (115.6).')
    checklist_generation = models.BooleanField(
        default=False, help_text='Propose a checklist for a ticket, inactive until a technician approves it (115.10).')
    process_flow_generation = models.BooleanField(
        default=False, help_text='Propose a branching process flow, inactive until approved (115.10).')
    onsite_preparation_ai = models.BooleanField(
        default=False, help_text='Suggest onsite visit preparation from the ticket and its site (115.9).')
    closure_review_ai = models.BooleanField(
        default=False, help_text='Review a ticket for missing documentation before it is closed (115.11).')
    kb_recommendations_ai = models.BooleanField(
        default=False, help_text='Recommend knowledge base articles and template improvements (115.12).')
    management_reporting_ai = models.BooleanField(
        default=False, help_text='Summarize communication and quality trends for coaching (115.4).')

    # Limits (0 = no limit of this kind).
    max_ai_requests_per_user_per_hour = models.PositiveIntegerField(
        default=30, help_text='Service Intelligence AI requests one user may make per hour. 0 means no limit.')
    max_ai_requests_per_day = models.PositiveIntegerField(
        default=500, help_text='Service Intelligence AI requests for the whole installation per day. 0 means no limit.')
    monthly_token_limit = models.PositiveIntegerField(
        default=0, help_text='Tokens Service Intelligence may use per calendar month. 0 means no limit '
                             'beyond the AI budgets set in Ticket AI models.')
    retention_days = models.PositiveIntegerField(
        default=90, help_text='Days AI outputs (analyses, suggestions, generated notes) are kept.')

    excluded_customers = models.ManyToManyField(
        'core.Organization', blank=True, related_name='+',
        help_text='Customers whose tickets are never sent to an AI provider by Service Intelligence.')

    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    AI_SWITCHES = ('response_analysis', 'quality_scoring', 'response_rewriting', 'troubleshooting_suggestions',
                   'automatic_internal_notes', 'checklist_generation', 'process_flow_generation',
                   'onsite_preparation_ai', 'closure_review_ai', 'kb_recommendations_ai',
                   'management_reporting_ai')
    # Switches whose feature exists. The others belong to planned parts (115.2, 115.4, 115.10 ...):
    # the settings page shows them as planned and never changes them, so no switch appears to do
    # something it cannot. Add a name here in the release that ships its feature.
    AVAILABLE_AI_SWITCHES = ('troubleshooting_suggestions', 'automatic_internal_notes', 'response_analysis',
                             'quality_scoring', 'response_rewriting', 'checklist_generation',
                             'process_flow_generation', 'closure_review_ai', 'kb_recommendations_ai',
                             'management_reporting_ai')
    LIMITS = ('max_ai_requests_per_user_per_hour', 'max_ai_requests_per_day', 'monthly_token_limit',
              'retention_days')
    LIMIT_RANGES = {
        'max_ai_requests_per_user_per_hour': (0, 10000),
        'max_ai_requests_per_day': (0, 1000000),
        'monthly_token_limit': (0, 2000000000),
        'retention_days': (1, 3650),
    }

    class Meta:
        verbose_name = 'Service Intelligence settings'
        verbose_name_plural = 'Service Intelligence settings'

    def __str__(self) -> str:
        return 'Service Intelligence settings'

    @classmethod
    def load(cls):
        try:
            return cls.objects.filter(pk=1).first() or cls(pk=1)
        except Exception:  # noqa: BLE001 — table missing before migrate: defaults
            return cls(pk=1)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @property
    def is_saved(self) -> bool:
        return not self._state.adding

    def excluded_customer_ids(self) -> set:
        if not self.is_saved:
            return set()
        return set(self.excluded_customers.values_list('pk', flat=True))

    def as_dict(self):
        data = {f: getattr(self, f) for f in self.AI_SWITCHES + self.LIMITS}
        data['excluded_customers'] = sorted(self.excluded_customer_ids())
        return data
