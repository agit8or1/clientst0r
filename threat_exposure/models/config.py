"""Install-wide configuration: switches, scoring configuration, critical
overrides, industry templates and the control catalog (118.2)."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .. import vocab

# Every section 27 setting (plus the owner's AI-generated assessment switch),
# (field, label, default). The module switch itself is
# core.SystemSetting.threat_exposure_enabled (Settings -> Modules, default
# off); a feature is on only when the module is on and its own switch is on
# (threat_exposure.access.feature_enabled). Features that reach customers,
# automate actions, cost money, call out or use AI default off; the internal
# working parts default on so turning the module on gives a working module.
FEATURE_SWITCHES = (
    ('customer_dashboard_enabled', 'Customer risk dashboard', True),
    ('msp_dashboard_enabled', 'MSP risk dashboard', True),
    ('wizard_enabled', 'Assessment wizard', True),
    ('external_inventory_enabled', 'External exposure inventory', True),
    ('threat_intel_enabled', 'Threat intelligence', False),
    ('automated_scoring_enabled', 'Automated scoring', True),
    ('snapshots_enabled', 'Historical snapshots', True),
    ('questionnaires_enabled', 'Customer questionnaires', False),
    ('customer_visibility_enabled', 'Customer-facing risk visibility', False),
    ('customer_reports_enabled', 'Customer reports', False),
    ('technical_reports_enabled', 'Technical reports', True),
    ('ai_assistance_enabled', 'AI assistance (OPTIONAL AI)', False),
    ('ai_generated_assessment_enabled', 'AI-generated assessment drafts (OPTIONAL AI)', False),
    ('automated_findings_enabled', 'Automated findings', True),
    ('automated_tickets_enabled', 'Automated ticket creation', False),
    ('remediation_planning_enabled', 'Remediation planning', True),
    ('cost_recommendations_enabled', 'Cost recommendations', False),
    ('risk_acceptance_enabled', 'Risk acceptance', True),
    ('electronic_ack_enabled', 'Electronic acknowledgement', False),
    ('scheduled_assessments_enabled', 'Scheduled assessments', False),
    ('notifications_enabled', 'Notification rules', False),
    ('integration_adapters_enabled', 'Integration adapters', False),
    # 119.2: threat intelligence (Phase 119, spec section 23). All off by default; each one is
    # effective only while the module and "Threat intelligence" (threat_intel_enabled) are on
    # (threat_exposure.access.intel_feature_enabled). Feeds additionally need each
    # IntelSource.enabled row, so turning a switch on never starts downloading by itself.
    ('intel_vuln_feeds_enabled', 'Vulnerability feeds', False),
    ('intel_news_enabled', 'Security newsfeeds', False),
    ('intel_impact_enabled', 'Customer impact assessment', False),
    ('intel_auto_reassess_enabled', 'Automatic reassessment', False),
    ('intel_score_contribution_enabled', 'Risk score contribution', False),
    ('intel_auto_tickets_enabled', 'Automatic ticket generation (also needs Automated ticket creation)', False),
    ('intel_campaigns_enabled', 'Remediation campaigns', False),
    ('intel_emergency_notifications_enabled', 'Emergency notifications', False),
    ('intel_ai_enabled', 'AI processing (OPTIONAL AI; also needs AI assistance)', False),
    ('intel_public_ai_enabled', 'AI on public advisory text (OPTIONAL AI; no customer data is sent)', False),
    ('intel_customer_reports_enabled', 'Customer-facing intelligence reports (also needs Customer reports)',
     False),
    ('intel_portal_visibility_enabled', 'Customer portal visibility (also needs Customer-facing risk visibility)',
     False),
    ('intel_watchlists_enabled', 'Watchlists and briefings', False),
    # 119.24: the ti_inventory task reads the security part of each Microsoft 365 connection once a day
    # with its existing app registration (outbound to Microsoft Graph; inventory.m365_refresh).
    ('intel_m365_refresh_enabled', 'Scheduled Microsoft 365 security refresh (reads Microsoft Graph daily)', False),
)
AI_SWITCHES = frozenset({'ai_assistance_enabled', 'ai_generated_assessment_enabled',
                         'intel_ai_enabled', 'intel_public_ai_enabled'})
# 119.2: the Phase 119 switches, shown in their own group on the settings page.
INTEL_SWITCHES = tuple(f for f, _l, _d in FEATURE_SWITCHES if f.startswith('intel_'))
# 119.2: Phase 119 switches that also need a Phase 118 switch (spec section 23 / PROGRAM section 7).
INTEL_SWITCH_REQUIRES = {
    'intel_auto_tickets_enabled': ('automated_tickets_enabled',),
    'intel_ai_enabled': ('ai_assistance_enabled',),
    'intel_public_ai_enabled': ('ai_assistance_enabled',),
    'intel_customer_reports_enabled': ('customer_reports_enabled',),
    'intel_portal_visibility_enabled': ('customer_visibility_enabled',),
}
UNKNOWN_TREATMENT = vocab.UNKNOWN_MODES


class ThreatExposureSettings(models.Model):
    """Singleton (pk=1). Read with `ThreatExposureSettings.get()`."""
    # One field per FEATURE_SWITCHES entry (a test keeps them in step).
    customer_dashboard_enabled = models.BooleanField(default=True, help_text='Customer risk dashboard')
    msp_dashboard_enabled = models.BooleanField(default=True, help_text='MSP risk dashboard')
    wizard_enabled = models.BooleanField(default=True, help_text='Assessment wizard')
    external_inventory_enabled = models.BooleanField(default=True, help_text='External exposure inventory')
    threat_intel_enabled = models.BooleanField(default=False, help_text='Threat intelligence')
    automated_scoring_enabled = models.BooleanField(default=True, help_text='Automated scoring')
    snapshots_enabled = models.BooleanField(default=True, help_text='Historical snapshots')
    questionnaires_enabled = models.BooleanField(default=False, help_text='Customer questionnaires')
    customer_visibility_enabled = models.BooleanField(default=False, help_text='Customer-facing risk visibility')
    customer_reports_enabled = models.BooleanField(default=False, help_text='Customer reports')
    technical_reports_enabled = models.BooleanField(default=True, help_text='Technical reports')
    ai_assistance_enabled = models.BooleanField(default=False, help_text='AI assistance (OPTIONAL AI)')
    ai_generated_assessment_enabled = models.BooleanField(default=False, help_text='AI-generated assessment drafts (OPTIONAL AI)')
    automated_findings_enabled = models.BooleanField(default=True, help_text='Automated findings')
    automated_tickets_enabled = models.BooleanField(default=False, help_text='Automated ticket creation')
    remediation_planning_enabled = models.BooleanField(default=True, help_text='Remediation planning')
    cost_recommendations_enabled = models.BooleanField(default=False, help_text='Cost recommendations')
    risk_acceptance_enabled = models.BooleanField(default=True, help_text='Risk acceptance')
    electronic_ack_enabled = models.BooleanField(default=False, help_text='Electronic acknowledgement')
    scheduled_assessments_enabled = models.BooleanField(default=False, help_text='Scheduled assessments')
    notifications_enabled = models.BooleanField(default=False, help_text='Notification rules')
    integration_adapters_enabled = models.BooleanField(default=False, help_text='Integration adapters')
    # 119.2 threat intelligence switches (FEATURE_SWITCHES above; all default off).
    intel_vuln_feeds_enabled = models.BooleanField(default=False, help_text='Vulnerability feeds')
    intel_news_enabled = models.BooleanField(default=False, help_text='Security newsfeeds')
    intel_impact_enabled = models.BooleanField(default=False, help_text='Customer impact assessment')
    intel_auto_reassess_enabled = models.BooleanField(default=False, help_text='Automatic reassessment')
    intel_score_contribution_enabled = models.BooleanField(default=False, help_text='Risk score contribution')
    intel_auto_tickets_enabled = models.BooleanField(
        default=False, help_text='Automatic ticket generation (also needs Automated ticket creation)')
    intel_campaigns_enabled = models.BooleanField(default=False, help_text='Remediation campaigns')
    intel_emergency_notifications_enabled = models.BooleanField(default=False, help_text='Emergency notifications')
    intel_ai_enabled = models.BooleanField(
        default=False, help_text='AI processing (OPTIONAL AI; also needs AI assistance)')
    intel_public_ai_enabled = models.BooleanField(
        default=False, help_text='AI on public advisory text (OPTIONAL AI; no customer data is sent)')
    intel_customer_reports_enabled = models.BooleanField(
        default=False, help_text='Customer-facing intelligence reports (also needs Customer reports)')
    intel_portal_visibility_enabled = models.BooleanField(
        default=False, help_text='Customer portal visibility (also needs Customer-facing risk visibility)')
    intel_watchlists_enabled = models.BooleanField(default=False, help_text='Watchlists and briefings')
    intel_m365_refresh_enabled = models.BooleanField(
        default=False, help_text='Scheduled Microsoft 365 security refresh (reads Microsoft Graph daily)')
    ai_adjustment_mode = models.CharField(
        max_length=12, default='off', choices=vocab.AI_ADJUSTMENT_MODES,
        help_text='OPTIONAL AI score adjustment; needs psa_ai_enabled and AI assistance. A customer may override it.')
    ai_adjustment_max_points = models.PositiveSmallIntegerField(
        default=10, validators=[MaxValueValidator(25)],
        help_text='Largest adjustment either way, 0-25 points.')
    unknown_treatment = models.CharField(max_length=12, choices=UNKNOWN_TREATMENT, default='conservative')
    # Data sufficiency thresholds (%), the engine's ScoringModel fields of the same name.
    insufficient_completeness = models.PositiveSmallIntegerField(
        default=25, validators=[MaxValueValidator(100)],
        help_text='Below this completeness (%) the score shows "Insufficient data".')
    insufficient_confidence = models.PositiveSmallIntegerField(
        default=15, validators=[MaxValueValidator(100)],
        help_text='Below this confidence (%) the score shows "Insufficient data".')
    provisional_completeness = models.PositiveSmallIntegerField(
        default=70, validators=[MaxValueValidator(100)],
        help_text='Below this completeness (%) the score is labelled provisional.')
    provisional_confidence = models.PositiveSmallIntegerField(
        default=50, validators=[MaxValueValidator(100)],
        help_text='Below this confidence (%) the score is labelled provisional.')
    default_freshness_days = models.PositiveSmallIntegerField(
        default=90, validators=[MinValueValidator(1), MaxValueValidator(1825)])
    reassessment_interval_days = models.PositiveSmallIntegerField(
        default=365, validators=[MinValueValidator(7), MaxValueValidator(1825)])
    # 119.29 performance: cached threat intelligence dashboard results and background job concurrency.
    intel_dashboard_cache_seconds = models.PositiveIntegerField(
        default=300, validators=[MaxValueValidator(3600)],
        help_text='Threat intelligence dashboard results are cached per viewer scope for at most this many seconds '
                  '(0 = no cache); any intelligence ingest or correlation drops them at once.')
    intel_job_concurrency = models.PositiveSmallIntegerField(
        default=2, validators=[MinValueValidator(1), MaxValueValidator(8)],
        help_text='At most this many threat intelligence background jobs run at the same time (one of each kind).')
    evidence_retention_days = models.PositiveIntegerField(
        default=1095, validators=[MinValueValidator(30)],
        help_text='Superseded observations older than this may be pruned. Assessment snapshots older than this are '
                  'pruned too, except each customer\'s newest and those linked to an incident record.')
    # 119.29 intelligence retention (threat_exposure.ti_retention, task ti_retention): bounded batches;
    # the newest fetch runs of each source and the newest revision of each advisory are always kept.
    intel_fetch_run_retention_days = models.PositiveIntegerField(
        default=90, validators=[MinValueValidator(7), MaxValueValidator(3650)],
        help_text='Finished intelligence fetch runs older than this are pruned (the newest 20 per source are kept).')
    intel_revision_retention_days = models.PositiveIntegerField(
        default=730, validators=[MinValueValidator(90), MaxValueValidator(3650)],
        help_text='Superseded advisory revisions older than this are pruned (the newest per advisory is kept).')
    intel_news_retention_days = models.PositiveIntegerField(
        default=365, validators=[MinValueValidator(30), MaxValueValidator(3650)],
        help_text='News items (metadata only) published and fetched before this are pruned.')
    intel_import_run_retention_days = models.PositiveIntegerField(
        default=180, validators=[MinValueValidator(30), MaxValueValidator(3650)],
        help_text='Finished import runs and their redacted row errors older than this are pruned.')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        verbose_name = 'threat & exposure settings'

    def __str__(self):
        return 'Threat & Exposure settings'

    def clean(self):
        errors = {}
        if self.insufficient_completeness > self.provisional_completeness:
            errors['insufficient_completeness'] = 'Must not exceed the provisional completeness threshold.'
        if self.insufficient_confidence > self.provisional_confidence:
            errors['insufficient_confidence'] = 'Must not exceed the provisional confidence threshold.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        # The navigation caches its decisions; the dashboard entry follows
        # msp_dashboard_enabled, so a change drops them.
        from accounts import authz_cache
        authz_cache.invalidate('threat_exposure_settings')

    @classmethod
    def get(cls):
        obj = cls.objects.filter(pk=1).first()
        return obj if obj is not None else cls(pk=1)


def validate_category_weights(weights):
    """Every scored category, integers 0-100, total exactly 100."""
    if not isinstance(weights, dict):
        raise ValidationError('Category weights must be a mapping.')
    unknown = set(weights) - set(vocab.CATEGORY_KEYS)
    if unknown:
        raise ValidationError(f'Unknown categories: {", ".join(sorted(unknown))}.')
    missing = set(vocab.CATEGORY_KEYS) - set(weights)
    if missing:
        raise ValidationError(f'Missing categories: {", ".join(sorted(missing))}.')
    for k, v in weights.items():
        if not isinstance(v, int) or isinstance(v, bool) or v < 0 or v > 100:
            raise ValidationError(f'{vocab.CATEGORY_LABELS[k]}: the weight must be a whole number from 0 to 100.')
    total = sum(weights.values())
    if total != 100:
        raise ValidationError(f'Category weights must total 100 (they total {total}).')


def validate_band_thresholds(th):
    keys = [k for k, _l, _lo in vocab.DEFAULT_BANDS]
    if not isinstance(th, dict) or set(th) != set(keys):
        raise ValidationError('Every risk band needs a lower bound.')
    values = [th[k] for k in keys]
    if values[0] != 0:
        raise ValidationError('The lowest band must start at 0.')
    for v in values:
        if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 100:
            raise ValidationError('Band bounds must be whole numbers from 0 to 100.')
    if any(b <= a for a, b in zip(values, values[1:])):
        raise ValidationError('Band bounds must increase from Minimal to Critical.')


class ScoringConfig(models.Model):
    """The install's scoring configuration (pk=1). `revision` goes up on every
    change and is stored with each snapshot, so a score change caused by a
    configuration change is told apart from a posture change (118.18)."""
    category_weights = models.JSONField(default=dict, validators=[validate_category_weights])
    band_thresholds = models.JSONField(default=dict, validators=[validate_band_thresholds])
    revision = models.PositiveIntegerField(default=1, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        verbose_name = 'threat scoring configuration'

    def __str__(self):
        return f'Scoring configuration r{self.revision}'

    def save(self, *args, **kwargs):
        self.pk = 1
        if not self.category_weights:
            self.category_weights = dict(vocab.DEFAULT_CATEGORY_WEIGHTS)
        if not self.band_thresholds:
            self.band_thresholds = dict(vocab.DEFAULT_BAND_THRESHOLDS)
        validate_category_weights(self.category_weights)
        validate_band_thresholds(self.band_thresholds)
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        obj = cls.objects.filter(pk=1).first()
        if obj is None:
            obj = cls(pk=1, category_weights=dict(vocab.DEFAULT_CATEGORY_WEIGHTS),
                      band_thresholds=dict(vocab.DEFAULT_BAND_THRESHOLDS))
        return obj


class CriticalOverrideRule(models.Model):
    """A configurable minimum overall risk for a confirmed critical condition.
    Risk acceptance never suppresses one (118.3 / 118.22)."""
    # The engine's OverrideRule, field for field.
    key = models.SlugField(max_length=60, unique=True)
    condition = models.CharField(max_length=255)
    floor = models.PositiveSmallIntegerField(validators=[MaxValueValidator(100)],
                                             help_text='Minimum overall risk while the condition is confirmed.')
    remediation = models.TextField(blank=True)
    enabled = models.BooleanField(default=True)
    suppressed_by_compensating = models.BooleanField(
        default=False, help_text='An effective compensating protection on the same scope suppresses it.')
    is_builtin = models.BooleanField(default=False, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['-floor', 'key']

    def __str__(self):
        return f'{self.condition} (minimum {self.floor})'

    def to_engine(self):
        from ..scoring import OverrideRule
        return OverrideRule(self.key, int(self.floor), self.condition, self.remediation, enabled=self.enabled,
                            suppressed_by_compensating=self.suppressed_by_compensating)


class IndustryTemplate(models.Model):
    """An assessment starting point for an industry. Never a compliance claim.
    Empty `category_weights` = the install's weights; otherwise a full set
    totalling 100. `control_overrides` maps control keys to
    {"applicability": "required" | "recommended" | "not_applicable",
    "weight": n}."""
    key = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    category_weights = models.JSONField(default=dict, blank=True)
    band_thresholds = models.JSONField(default=dict, blank=True)
    control_overrides = models.JSONField(default=dict, blank=True)
    review_interval_days = models.PositiveSmallIntegerField(
        default=365, validators=[MinValueValidator(7), MaxValueValidator(1825)])
    regulatory_notes = models.TextField(
        blank=True, help_text='Regulations commonly relevant to the industry. Informational: the template is a '
                              'starting point and never claims compliance.')
    is_builtin = models.BooleanField(default=False, editable=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=100)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name

    def clean(self):
        if self.category_weights:
            validate_category_weights(self.category_weights)
        if self.band_thresholds:
            validate_band_thresholds(self.band_thresholds)
        for key, spec in (self.control_overrides or {}).items():
            if not isinstance(spec, dict) or spec.get('applicability') not in (
                    None, 'required', 'recommended', 'not_applicable'):
                raise ValidationError({'control_overrides': f'{key}: invalid override.'})

    def effective_weights(self, config=None):
        return dict(self.category_weights or (config or ScoringConfig.get()).category_weights)


class ControlDefinition(models.Model):
    """One control of the catalog. `applies_when` lists applicability facts
    (vocab.APPLICABILITY_FACTS); all must hold (empty = always). Category
    detail that the typed fields do not hold lives in the control
    assessment's `detail` JSON, described by `detail_schema`."""
    key = models.SlugField(max_length=80, unique=True)
    category = models.CharField(max_length=24, choices=vocab.CATEGORY_CHOICES, db_index=True)
    group = models.CharField(max_length=80, blank=True,
                             help_text='Sub-group inside the category, e.g. "Content filtering".')
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    guidance = models.TextField(blank=True, help_text='What good looks like and how to verify it.')
    applies_when = models.JSONField(default=list, blank=True)
    default_scope = models.CharField(max_length=16, choices=vocab.SCOPE_KINDS, default='customer')
    weight = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(10)])
    measures_coverage = models.BooleanField(
        default=False, help_text='Assessed as a numerator / denominator (e.g. users with MFA enforced).')
    uses_protection_ladder = models.BooleanField(
        default=False, help_text='Assessed on the protection-state ladder (purchased ... alert delivery validated).')
    customer360_area = models.CharField(
        max_length=30, blank=True,
        help_text='customer360.SecurityControl area whose documented / verified state is read as an observation.')
    critical_override = models.CharField(max_length=60, blank=True,
                                         help_text='CriticalOverrideRule key this control can trigger.')
    detail_schema = models.JSONField(default=dict, blank=True)
    model_version = models.CharField(max_length=20, default='1')
    is_builtin = models.BooleanField(default=False, editable=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=1000)

    class Meta:
        ordering = ['category', 'sort_order', 'key']
        indexes = [models.Index(fields=['category', 'is_active'], name='te_ctl_cat_active')]

    def __str__(self):
        return self.title

    def clean(self):
        bad = [f for f in (self.applies_when or []) if f not in vocab.APPLICABILITY_FACT_KEYS]
        if bad:
            raise ValidationError({'applies_when': f'Unknown facts: {", ".join(bad)}'})

    def applies_to(self, facts):
        """True unless a listed fact is known to be false (unknown = applies)."""
        return all(facts.get(f) is not False for f in (self.applies_when or []))


def engine_band_thresholds(thresholds):
    """{band: lower bound} -> the engine's ((lower bound, band), ...), highest first."""
    return tuple(sorted(((int(lo), band) for band, lo in thresholds.items()), reverse=True))


def build_scoring_model(template=None, settings_obj=None, config=None, rules=None, ai_mode=None, ai_max=None):
    """The engine's ScoringModel from the stored configuration (a straight
    mapping; the engine validates it). `ai_mode` / `ai_max` are the effective
    per-customer values (threat_exposure.adjustments.effective_ai_adjustment)."""
    from ..scoring import DEFAULT_MODEL
    settings_obj = settings_obj or ThreatExposureSettings.get()
    config = config or ScoringConfig.get()
    weights = template.effective_weights(config) if template is not None else dict(config.category_weights)
    bands = (template.band_thresholds if template is not None and template.band_thresholds
             else config.band_thresholds)
    if rules is None:
        rules = list(CriticalOverrideRule.objects.all()) if CriticalOverrideRule.objects.exists() else None
    changes = dict(
        category_weights={k: float(v) for k, v in weights.items()},
        band_thresholds=engine_band_thresholds(bands),
        unknown_mode=settings_obj.unknown_treatment,
        default_freshness_days=int(settings_obj.default_freshness_days),
        insufficient_completeness=float(settings_obj.insufficient_completeness),
        insufficient_confidence=float(settings_obj.insufficient_confidence),
        provisional_completeness=float(settings_obj.provisional_completeness),
        provisional_confidence=float(settings_obj.provisional_confidence),
        ai_adjustment_mode=ai_mode if ai_mode is not None else vocab.C.AI_ADJUST_OFF,
        ai_adjustment_max=float(ai_max if ai_max is not None else settings_obj.ai_adjustment_max_points),
    )
    if rules is not None:
        changes['override_rules'] = tuple(r.to_engine() for r in rules)
    return DEFAULT_MODEL.with_changes(**changes)
