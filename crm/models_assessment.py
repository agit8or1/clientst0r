"""
CRM technology assessments (roadmap 97.1-97.3, 98.1-98.5 first slice).

An Assessment is a questionnaire filled in for an Opportunity (prospect or
customer). Templates are versioned and become immutable the first time an
assessment uses them. Each answer carries provenance (who supplied it, who
recorded it, how, when, verified or not). Rules in the template turn answers
into findings with severity and a recommended service; the MSP maps each
service key to a price-book item (AssessmentServiceMap) and an estimate turns
the included findings into priced lines. Nothing here sends or bills anything.
"""
from decimal import Decimal

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class TemplateLocked(ValidationError):
    """The template has been used by an assessment and cannot change."""


class AssessmentTemplate(models.Model):
    QTYPES = ('yes_no_unknown', 'number', 'choice', 'text')

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, related_name='crm_assessment_templates')
    slug = models.SlugField(max_length=80)
    version = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    # [{"key", "title", "questions": [{"key", "label", "type", "choices", "help"}]}]
    sections = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'crm_assessment_templates'
        ordering = ['name', '-version']
        constraints = [models.UniqueConstraint(
            fields=['organization', 'slug', 'version'], name='crm_assess_tpl_unique_version')]

    def __str__(self):
        return f'{self.name} v{self.version}'

    @property
    def is_locked(self):
        return self.locked_at is not None

    def save(self, *args, **kwargs):
        if self.pk:
            old = AssessmentTemplate.objects.filter(pk=self.pk).first()
            if old is not None and old.is_locked:
                if (old.sections != self.sections or old.version != self.version
                        or old.slug != self.slug or old.name != self.name):
                    raise TemplateLocked('This template version is in use and cannot be changed; create a new version.')
                self.locked_at = old.locked_at
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.is_locked:
            raise TemplateLocked('A template version that has been used cannot be deleted.')
        return super().delete(*args, **kwargs)

    def lock(self):
        if self.locked_at is None:
            AssessmentTemplate.objects.filter(pk=self.pk, locked_at__isnull=True).update(locked_at=timezone.now())
            self.refresh_from_db(fields=['locked_at'])

    def questions(self):
        for sec in self.sections or []:
            for q in sec.get('questions', []):
                yield sec, q

    def question_map(self):
        return {q['key']: q for _s, q in self.questions()}

    def new_version(self, user=None):
        """Copy into the next unlocked version, rules included."""
        latest = AssessmentTemplate.objects.filter(
            organization=self.organization, slug=self.slug).order_by('-version').first()
        nxt = AssessmentTemplate.objects.create(
            organization=self.organization, slug=self.slug, version=latest.version + 1,
            name=self.name, description=self.description, sections=self.sections,
            created_by=user)
        for r in self.rules.all():
            r.pk = None
            r.id = None
            r._state.adding = True
            r.template = nxt
            r.save()
        return nxt


class AssessmentRule(models.Model):
    SEVERITIES = [('info', 'Info'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')]
    OPERATORS = [('eq', '='), ('ne', '!='), ('gt', '>'), ('gte', '>='), ('lt', '<'), ('lte', '<='),
                 ('unknown', 'is unknown or unanswered')]

    template = models.ForeignKey(AssessmentTemplate, on_delete=models.CASCADE, related_name='rules')
    key = models.SlugField(max_length=80)
    title = models.CharField(max_length=200)
    severity = models.CharField(max_length=10, choices=SEVERITIES, default='medium')
    question_key = models.CharField(max_length=80)
    operator = models.CharField(max_length=10, choices=OPERATORS, default='eq')
    value = models.CharField(max_length=100, blank=True)
    detail = models.TextField(blank=True, help_text='Shown on the report; customer-safe wording.')
    recommendation = models.TextField(blank=True)
    service_key = models.SlugField(max_length=80, blank=True,
                                   help_text='Recommended service; priced through the service map.')
    service_label = models.CharField(max_length=200, blank=True)
    quantity_question_key = models.CharField(
        max_length=80, blank=True, help_text='Numeric answer that sets the quantity (e.g. device count).')
    quantity_fixed = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal(1))

    class Meta:
        db_table = 'crm_assessment_rules'
        ordering = ['template_id', 'key']
        constraints = [models.UniqueConstraint(fields=['template', 'key'], name='crm_assess_rule_unique_key')]

    def _guard(self):
        if self.template_id and AssessmentTemplate.objects.filter(
                pk=self.template_id, locked_at__isnull=False).exists():
            raise TemplateLocked('The template version is in use; its rules cannot change.')

    def save(self, *args, **kwargs):
        self._guard()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._guard()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.title


class AssessmentServiceMap(models.Model):
    """The MSP's own price-book item for a rule's service key (mutable, per MSP)."""
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, related_name='crm_assessment_service_maps')
    service_key = models.SlugField(max_length=80)
    price_book_item = models.ForeignKey(
        'pricing.PriceBookItem', on_delete=models.CASCADE, related_name='+')

    class Meta:
        db_table = 'crm_assessment_service_maps'
        constraints = [models.UniqueConstraint(
            fields=['organization', 'service_key'], name='crm_assess_map_unique_key')]


class Assessment(models.Model):
    STATUS = [('draft', 'Draft'), ('in_progress', 'In progress'), ('completed', 'Completed')]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, related_name='crm_assessments_msp')
    opportunity = models.ForeignKey('crm.Opportunity', on_delete=models.CASCADE, related_name='assessments')
    template = models.ForeignKey(AssessmentTemplate, on_delete=models.PROTECT, related_name='assessments')
    title = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=STATUS, default='draft')
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crm_assessments'
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.template.lock()


class AssessmentAnswer(models.Model):
    SOURCES = [('interview', 'Interview'), ('inventory_import', 'Inventory import'),
               ('technician_observation', 'Technician observation')]
    VERIFICATION = [('unverified', 'Unverified'), ('verified', 'Verified'), ('disputed', 'Disputed')]
    UNKNOWN = 'unknown'

    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='answers')
    question_key = models.CharField(max_length=80)
    value = models.CharField(max_length=1000, blank=True, help_text='"unknown" is an explicit answer.')
    notes = models.TextField(blank=True)
    source = models.CharField(max_length=30, choices=SOURCES, default='interview')
    answered_by_name = models.CharField(max_length=200, blank=True, help_text='Who supplied the answer.')
    recorded_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    recorded_at = models.DateTimeField(default=timezone.now)
    verification = models.CharField(max_length=12, choices=VERIFICATION, default='unverified')
    evidence = models.FileField(upload_to='crm_assessments/%Y/%m/', blank=True)
    evidence_name = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = 'crm_assessment_answers'
        constraints = [models.UniqueConstraint(
            fields=['assessment', 'question_key'], name='crm_assess_answer_unique_q')]


class AssessmentFinding(models.Model):
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='findings')
    rule = models.ForeignKey(AssessmentRule, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    rule_key = models.CharField(max_length=80)
    severity = models.CharField(max_length=10, choices=AssessmentRule.SEVERITIES)
    title = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    recommendation = models.TextField(blank=True)
    service_key = models.SlugField(max_length=80, blank=True)
    service_label = models.CharField(max_length=200, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal(1))
    included = models.BooleanField(default=True, help_text='Counted in the estimate.')
    internal_notes = models.TextField(blank=True)

    class Meta:
        db_table = 'crm_assessment_findings'
        constraints = [models.UniqueConstraint(
            fields=['assessment', 'rule_key'], name='crm_assess_finding_unique_rule')]


class AssessmentEstimate(models.Model):
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='estimates')
    total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal(0))
    unpriced_count = models.PositiveIntegerField(default=0)
    quote = models.ForeignKey('psa.Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'crm_assessment_estimates'
        ordering = ['-created_at']


class AssessmentEstimateLine(models.Model):
    estimate = models.ForeignKey(AssessmentEstimate, on_delete=models.CASCADE, related_name='lines')
    finding = models.ForeignKey(AssessmentFinding, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    price_book_item = models.ForeignKey(
        'pricing.PriceBookItem', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal(1))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    line_total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                    help_text='Internal; never shown on customer output.')
    list_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, help_text='Why a line has no price.')
    is_selected = models.BooleanField(default=True)

    class Meta:
        db_table = 'crm_assessment_estimate_lines'
        ordering = ['pk']
