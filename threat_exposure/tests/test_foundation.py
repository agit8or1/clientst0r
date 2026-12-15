"""Phase 118.2 foundation: models and constraints, seed contents,
permissions and role defaults, switches, access isolation, the settings and
template pages, provenance confirmation, AI adjustment decisions and the
maintenance command."""
from datetime import date, timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate, UserProfile, UserType
from audit.models import AuditLog
from core.models import Organization, SystemSetting
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import access, adjustments, provenance, seed_data, vocab
from threat_exposure.models import (
    AssessmentSnapshot, ControlAssessment, ControlDefinition, CriticalOverrideRule, CustomerThreatSettings,
    ExternalService, Finding, IndustryTemplate, RiskException, ScoreAdjustment, ScoreResult, ScoringConfig,
    ThreatExposureSettings, ValueConfirmation,
)
from threat_exposure.models.config import FEATURE_SWITCHES, build_scoring_model
from threat_exposure.models.history import SnapshotImmutable, bounded_final_score
from threat_exposure.scoring import AssessmentInputs, compute
from threat_exposure.scoring import constants as C
from threat_exposure.scoring.config import DEFAULT_MODEL, DEFAULT_OVERRIDE_RULES

THREAT_KEYS = [
    'threat_view_scores', 'threat_view_details', 'threat_view_sensitive', 'threat_create_assessments',
    'threat_edit_assessments', 'threat_verify_controls', 'threat_manage_evidence', 'threat_manage_findings',
    'threat_resolve_findings', 'threat_approve_exceptions', 'threat_accept_risk', 'threat_manage_scoring',
    'threat_manage_templates', 'threat_manage_integrations', 'threat_view_recommendations', 'threat_view_costs',
    'threat_generate_reports', 'threat_publish_reports', 'threat_view_history', 'threat_manage_notifications',
    'threat_export', 'threat_view_global_dashboard', 'threat_ai_generate', 'threat_confirm_ai',
    'threat_approve_ai_adjustments',
]


def set_system(**values):
    s = SystemSetting.get_settings()
    for k, v in values.items():
        setattr(s, k, v)
    s.save()
    SystemSetting.forget_request_copy()
    return s


def builtin_role(key):
    role = RoleTemplate.objects.filter(seed_key=key, organization__isnull=True).first()
    if role is None:
        call_command('seed_roles', verbosity=0)
        role = RoleTemplate.objects.get(seed_key=key, organization__isnull=True)
    return role


def make_tech(username, role_key='tech_l2', orgs=None):
    user = User.objects.create_user(username, password='pw')
    # Change the profile cached on `user` (the post_save signal attaches it),
    # not a fresh copy, so the permission helpers see the staff type.
    try:
        profile = user.profile
    except UserProfile.DoesNotExist:
        profile = UserProfile.objects.create(user=user)
    profile.user_type = UserType.STAFF
    profile.global_role_template = builtin_role(role_key)
    profile.client_scope = 'all' if orgs is None else 'selected'
    profile.save()
    if orgs:
        profile.scope_organizations.set(orgs)
    return user


class _Base(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='TE-A', slug='te-a')
        self.b = Organization.objects.create(name='TE-B', slug='te-b')
        self.su = User.objects.create_superuser('te-su', 'su@example.invalid', 'pw')
        self.control = ControlDefinition.objects.get(key=ControlDefinition.objects.filter(
            category='identity', measures_coverage=True).values_list('key', flat=True).first())


class SeedTests(_Base):
    def test_catalog_and_templates_seeded(self):
        self.assertEqual(ControlDefinition.objects.filter(is_builtin=True).count(), len(list(seed_data.control_rows())))
        self.assertGreaterEqual(ControlDefinition.objects.count(), 300)
        cats = set(ControlDefinition.objects.values_list('category', flat=True))
        self.assertTrue(set(C.CATEGORIES) <= cats, set(C.CATEGORIES) - cats)
        self.assertEqual(IndustryTemplate.objects.count(), 13)
        self.assertEqual(set(IndustryTemplate.objects.values_list('key', flat=True)),
                         {k for k, _l in vocab.INDUSTRY_TEMPLATES})
        for t in IndustryTemplate.objects.exclude(category_weights={}):
            self.assertEqual(sum(t.category_weights.values()), 100, t.key)
            t.full_clean()

    def test_overrides_and_weights_match_the_engine(self):
        rules = {r.key: r for r in CriticalOverrideRule.objects.all()}
        self.assertEqual(set(rules), {r.key for r in DEFAULT_OVERRIDE_RULES})
        for r in DEFAULT_OVERRIDE_RULES:
            self.assertEqual(rules[r.key].floor, r.floor)
            self.assertEqual(rules[r.key].suppressed_by_compensating, r.suppressed_by_compensating)
        cfg = ScoringConfig.get()
        self.assertEqual(cfg.category_weights, dict(C.DEFAULT_CATEGORY_WEIGHTS))
        self.assertEqual(sum(cfg.category_weights.values()), 100)
        model = build_scoring_model()
        model.validate()
        self.assertEqual(model.version, DEFAULT_MODEL.version)
        self.assertEqual(model.band_thresholds, DEFAULT_MODEL.band_thresholds)
        self.assertEqual(dict(model.category_weights), {k: float(v) for k, v in C.DEFAULT_CATEGORY_WEIGHTS.items()})
        self.assertEqual(model.ai_adjustment_mode, C.AI_ADJUST_OFF)

    def test_seed_is_idempotent(self):
        from django.apps import apps
        before = ControlDefinition.objects.count()
        seed_data.seed(apps)
        self.assertEqual(ControlDefinition.objects.count(), before)

    def test_override_keys_of_controls_exist(self):
        keys = {r.key for r in DEFAULT_OVERRIDE_RULES}
        used = set(ControlDefinition.objects.exclude(critical_override='').values_list('critical_override', flat=True))
        self.assertTrue(used and used <= keys, used - keys)


class ModelTests(_Base):
    def ca(self, org=None, **kw):
        return ControlAssessment(organization=org or self.a, control=self.control, **kw)

    def test_ai_suggestion_never_verified_effective(self):
        ca = self.ca(state='verified_effective', provenance='ai_suggested',
                     provenance_sources=[{'type': 'asset', 'id': 1}])
        with self.assertRaises(ValidationError):
            ca.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ca.save()

    def test_coverage_constraint_and_unique_scope(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.ca(coverage_numerator=5, coverage_denominator=4).save()
        self.ca(state='missing').save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.ca(state='failed').save()
        self.ca(org=self.b, state='missing').save()  # same control, other customer

    def test_not_applicable_needs_justification_and_accepted_risk_needs_exception(self):
        with self.assertRaises(ValidationError) as cm:
            self.ca(state='not_applicable').full_clean()
        self.assertIn('justification', cm.exception.message_dict)
        with self.assertRaises(ValidationError) as cm:
            self.ca(state='missing', accepted_risk=True).full_clean()
        self.assertIn('exception', cm.exception.message_dict)

    def test_cross_customer_link_refused(self):
        exc = RiskException.objects.create(organization=self.b, identified_risk='x', decision='pending_approval')
        with self.assertRaises(ValidationError):
            self.ca(state='missing', accepted_risk=True, exception=exc).full_clean()

    def test_to_control_result_is_a_straight_mapping(self):
        exc = RiskException.objects.create(organization=self.a, identified_risk='No MFA for 3 accounts',
                                           decision='accepted_risk', expires_on=date.today() + timedelta(days=30))
        now = timezone.now()
        ca = self.ca(state='partially_implemented', coverage_numerator=24, coverage_denominator=50,
                     enforcement='enforced', evidence_confidence=0.9, evidence_source='integration',
                     observed_at=now - timedelta(days=2), freshness_limit_days=7, source_connected=True,
                     accepted_risk=True, exception=exc, provenance='integration_observed')
        ca.full_clean()
        ca.save()
        r = ca.to_control_result(as_of=now)
        self.assertEqual(r.state, C.ACCEPTED_RISK)
        self.assertEqual(r.underlying_state, 'partially_implemented')
        self.assertTrue(r.accepted_risk)
        self.assertEqual((r.coverage_numerator, r.coverage_denominator), (24, 50))
        self.assertEqual(r.evidence_confidence, 0.9)
        self.assertAlmostEqual(r.evidence_age_days, 2.0, places=3)
        self.assertEqual(r.freshness_limit_days, 7)
        self.assertIs(r.source_connected, True)
        self.assertEqual(r.provenance, 'integration_observed')
        self.assertIsNone(r.scope_id)
        self.assertEqual(r.category, self.control.category)
        result = compute(AssessmentInputs(controls=(r,), as_of=now))
        self.assertTrue(any(self.control.key in str(x) for x in result.accepted_risks), result.accepted_risks)

    def test_external_service_carries_engine_scope_fields(self):
        svc = ExternalService.objects.create(organization=self.a, name='Website')
        self.assertEqual(svc.exposure, C.EXPOSURE_INTERNET_FACING)
        self.assertEqual(svc.public_access_purpose, '')
        self.assertEqual({k for k, _l in vocab.PUBLIC_ACCESS_PURPOSES}, set(C.PUBLIC_ACCESS_PURPOSES))

    def test_finding_rules(self):
        f = Finding(organization=self.a, dedup_key='k1', title='t', category='identity', status='remediated')
        with self.assertRaises(ValidationError):
            f.full_clean()
        f.status = 'new'
        f.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Finding.objects.create(organization=self.a, dedup_key='k1', title='again', category='identity')
        Finding.objects.create(organization=self.b, dedup_key='k1', title='other customer', category='identity')
        self.assertEqual(set(vocab.FINDING_ENGINE_STATUS), {k for k, _l in vocab.FINDING_STATUSES})
        counting = {k for k, v in vocab.FINDING_ENGINE_STATUS.items() if v in C.FINDING_COUNTING_STATUSES}
        self.assertIn('accepted_risk', counting)
        self.assertNotIn('remediated', counting)

    def test_risk_exception_rules(self):
        exc = RiskException(organization=self.a, identified_risk='x', decision='accepted_risk')
        with self.assertRaises(ValidationError):
            exc.full_clean()
        exc.expires_on = date.today()
        exc.save()
        with self.assertRaises(ValidationError):
            exc.delete()
        self.assertTrue(RiskException.objects.filter(pk=exc.pk).exists())

    def test_scores_and_snapshots(self):
        self.assertEqual(bounded_final_score(60, 40, 10), 70)
        self.assertEqual(bounded_final_score(60, -40, 10), 50)
        self.assertEqual(bounded_final_score(90, -10, 10, floor=95), 95)
        self.assertEqual(bounded_final_score(98, 10, 25), 100)
        self.assertIsNone(bounded_final_score(None, 5, 10))
        res = ScoreResult.objects.create(organization=self.a, model_version='tea-2026.1', inputs_hash='x',
                                         engine_score=40, insufficient_data=True)
        self.assertIsNone(res.engine_score)
        self.assertIsNone(res.final_score)
        self.assertEqual(res.band, C.BAND_INSUFFICIENT)
        self.assertEqual(vocab.band_for(None), C.BAND_INSUFFICIENT)
        snap = AssessmentSnapshot.objects.create(organization=self.a, model_version='tea-2026.1',
                                                 payload={'x': 1}, insufficient_data=False, engine_score=40,
                                                 final_score=40)
        self.assertTrue(snap.payload_intact())
        with self.assertRaises(SnapshotImmutable):
            snap.save()
        with self.assertRaises(SnapshotImmutable):
            snap.delete()

    def test_result_from_engine(self):
        result = compute(AssessmentInputs(as_of=timezone.now()))
        row = ScoreResult.from_engine(self.a, result)
        row.save()
        self.assertTrue(row.insufficient_data)
        self.assertIsNone(row.final_score)
        self.assertEqual(row.model_version, DEFAULT_MODEL.version)

    def test_adjustment_engine_mapping(self):
        res = ScoreResult.objects.create(organization=self.a, model_version='tea-2026.1', inputs_hash='h',
                                         engine_score=50, insufficient_data=False)
        adj = ScoreAdjustment(organization=self.a, result=res, engine_score=50, points=30, max_points=10,
                              reason='r', cited_records=['finding:1'], model_version='m', prompt_version='p1',
                              based_on='h')
        with self.assertRaises(ValidationError):
            adj.full_clean()
        adj.save()
        self.assertEqual(adj.final_score, 60)
        eng = adj.to_engine()
        self.assertEqual(eng.decision, C.ADJ_PENDING)
        self.assertEqual(eng.cited_records, ('finding:1',))
        self.assertEqual({k for k, _l in vocab.ADJUSTMENT_DECISIONS}, set(C.ADJ_DECISIONS))
        self.assertEqual({k for k, _l in vocab.AI_ADJUSTMENT_MODES}, set(C.AI_ADJUST_MODES))


class SwitchTests(_Base):
    def test_module_defaults_off(self):
        self.assertFalse(SystemSetting._meta.get_field('threat_exposure_enabled').default)
        set_system(threat_exposure_enabled=False)
        self.assertFalse(access.module_enabled())
        self.assertFalse(access.has_perm(self.su, self.a, 'threat_view_scores'))

    def test_feature_switch_defaults(self):
        st = ThreatExposureSettings()
        for field, _label, default in FEATURE_SWITCHES:
            self.assertEqual(getattr(st, field), default, field)
            self.assertEqual(ThreatExposureSettings._meta.get_field(field).default, default, field)
        for off in ('ai_assistance_enabled', 'ai_generated_assessment_enabled', 'customer_visibility_enabled',
                    'automated_tickets_enabled', 'threat_intel_enabled', 'integration_adapters_enabled'):
            self.assertFalse(getattr(st, off), off)
        self.assertEqual(st.ai_adjustment_mode, C.AI_ADJUST_OFF)
        self.assertEqual(st.ai_adjustment_max_points, 10)

    def test_ai_switches_need_psa_ai(self):
        st = ThreatExposureSettings.get()
        st.ai_assistance_enabled = True
        st.ai_adjustment_mode = C.AI_ADJUST_SUGGEST
        st.save()
        set_system(psa_ai_enabled=False)
        self.assertFalse(access.feature_enabled('ai_assistance_enabled'))
        self.assertEqual(adjustments.effective_ai_adjustment(self.a)[0], C.AI_ADJUST_OFF)
        set_system(psa_ai_enabled=True)
        self.assertTrue(access.feature_enabled('ai_assistance_enabled'))
        self.assertEqual(adjustments.effective_ai_adjustment(self.a), (C.AI_ADJUST_SUGGEST, 10))
        CustomerThreatSettings.objects.create(organization=self.a, ai_adjustment_mode=C.AI_ADJUST_AUTO,
                                              ai_adjustment_max_points=5)
        self.assertEqual(adjustments.effective_ai_adjustment(self.a), (C.AI_ADJUST_AUTO, 5))
        self.assertEqual(adjustments.effective_ai_adjustment(self.b), (C.AI_ADJUST_SUGGEST, 10))


class PermissionTests(_Base):
    def test_registered_and_fields(self):
        from accounts.permission_registry import REGISTRY as REGISTRY_BY_KEY
        for key in THREAT_KEYS:
            self.assertIn(key, REGISTRY_BY_KEY, key)
            RoleTemplate._meta.get_field(key)
        customer = {k for k in THREAT_KEYS if REGISTRY_BY_KEY[k].customer_assignable}
        self.assertEqual(customer, {'threat_view_scores', 'threat_view_history', 'threat_accept_risk'})

    def test_builtin_defaults(self):
        admin = builtin_role('org_admin')
        for key in THREAT_KEYS:
            self.assertTrue(getattr(admin, key), key)
        l1 = builtin_role('tech_l1')
        self.assertTrue(l1.threat_view_scores)
        self.assertTrue(l1.threat_edit_assessments)
        self.assertFalse(l1.threat_manage_scoring)
        self.assertFalse(l1.threat_approve_ai_adjustments)
        l2 = builtin_role('tech_l2')
        self.assertTrue(l2.threat_confirm_ai)
        self.assertFalse(l2.threat_approve_exceptions)
        sec = builtin_role('security_admin')
        self.assertTrue(sec.threat_manage_scoring)
        self.assertTrue(sec.threat_approve_ai_adjustments)
        cust = builtin_role('customer_admin')
        self.assertTrue(cust.threat_view_scores)
        self.assertFalse(cust.threat_view_details)
        for key in ('customer_user', 'customer_readonly'):
            role = builtin_role(key)
            self.assertFalse(any(getattr(role, k) for k in THREAT_KEYS), key)


class AccessIsolationTests(_Base):
    def test_technician_scoped_to_one_customer(self):
        tech = make_tech('te-tech', orgs=[self.a])
        self.assertTrue(access.has_perm(tech, self.a, 'threat_view_scores'))
        self.assertFalse(access.has_perm(tech, self.b, 'threat_view_scores'))
        self.assertEqual(access.org_ids(tech, 'threat_view_scores'), {self.a.pk})
        Finding.objects.create(organization=self.a, dedup_key='a', title='A', category='identity')
        fb = Finding.objects.create(organization=self.b, dedup_key='b', title='B', category='identity')
        qs = access.scope_queryset(Finding.objects.all(), tech, 'threat_view_details')
        self.assertEqual(list(qs.values_list('title', flat=True)), ['A'])
        from django.http import Http404
        with self.assertRaises(Http404):
            access.get_object_or_404(Finding, tech, 'threat_view_details', pk=fb.pk)

    def test_customer_user_sees_only_own_scores_and_only_when_visible(self):
        cust = User.objects.create_user('te-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.a, role=Role.OWNER, is_active=True)
        self.assertFalse(access.has_perm(cust, self.a, 'threat_view_scores'))
        st = ThreatExposureSettings.get()
        st.customer_visibility_enabled = True
        st.save()
        self.assertTrue(access.has_perm(cust, self.a, 'threat_view_scores'))
        self.assertFalse(access.has_perm(cust, self.b, 'threat_view_scores'))
        self.assertFalse(access.has_perm(cust, self.a, 'threat_view_details'))
        self.assertFalse(access.has_perm(cust, self.a, 'threat_manage_scoring'))

    def test_django_is_staff_flag_alone_is_not_msp_staff(self):
        u = User.objects.create_user('te-flag', password='pw', is_staff=True)
        self.assertFalse(access.can_manage_install(u, 'threat_manage_scoring'))
        self.assertEqual(access.org_ids(u, 'threat_view_details'), set())

    def test_install_configuration_needs_every_customer(self):
        scoped = make_tech('te-sec-scoped', 'security_admin', orgs=[self.a])
        self.assertFalse(access.can_manage_install(scoped, 'threat_manage_scoring'))
        everywhere = make_tech('te-sec-all', 'security_admin')
        self.assertTrue(access.can_manage_install(everywhere, 'threat_manage_scoring'))
        set_system(threat_exposure_enabled=False)
        self.assertFalse(access.can_manage_install(everywhere, 'threat_manage_scoring'))


class ProvenanceAndAdjustmentTests(_Base):
    def test_confirm_records_trail_and_audit(self):
        rows = [ControlAssessment.objects.create(
            organization=self.a, control=c, state='enabled_unverified', provenance='ai_suggested',
            provenance_sources=[{'type': 'rmm_device', 'id': 1}])
            for c in ControlDefinition.objects.filter(category='endpoint')[:2]]
        l1 = make_tech('te-l1', 'tech_l1')
        with self.assertRaises(PermissionDenied):
            provenance.confirm(l1, rows)
        l2 = make_tech('te-l2', 'tech_l2')
        out = provenance.confirm(l2, rows, note='checked in RMM')
        self.assertEqual(len(out), 2)
        self.assertEqual(len({r.bulk_batch for r in out}), 1)
        for r in rows:
            r.refresh_from_db()
            self.assertEqual(r.provenance, 'technician_verified')
            self.assertEqual(r.confirmed_by, l2)
        self.assertEqual(ValueConfirmation.objects.filter(organization=self.a).count(), 2)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_values_confirmed').exists())
        with self.assertRaises(ValidationError):
            out[0].delete()

    def test_decide_adjustment(self):
        res = ScoreResult.objects.create(organization=self.a, model_version='tea-2026.1', inputs_hash='h',
                                         engine_score=50, insufficient_data=False)
        adj = ScoreAdjustment.objects.create(organization=self.a, result=res, engine_score=50, points=-5,
                                             max_points=10, reason='r', cited_records=['x'], model_version='m',
                                             prompt_version='p', based_on='h')
        l2 = make_tech('te-l2b', 'tech_l2')
        with self.assertRaises(PermissionDenied):
            adjustments.decide(l2, adj, 'accept')
        sec = make_tech('te-sec', 'security_admin')
        adj = adjustments.decide(sec, adj, 'accept')
        self.assertEqual((adj.decision, adj.status, adj.decided_by), (C.ADJ_ACCEPTED, 'accepted', sec))
        with self.assertRaises(ValidationError):
            adjustments.decide(sec, adj, 'reject')
        adj = adjustments.decide(sec, adj, 'revert')
        self.assertEqual(adj.status, 'reverted')
        self.assertEqual(AuditLog.objects.filter(extra_data__event__startswith='threat_ai_adjustment_').count(), 2)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SettingsPageTests(_Base):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.su)

    def weights_post(self, **over):
        data = {'section': 'weights'}
        for k, w in C.DEFAULT_CATEGORY_WEIGHTS.items():
            data[f'w-w_{k}'] = w
        for k, lo in vocab.DEFAULT_BAND_THRESHOLDS.items():
            data[f'w-b_{k}'] = lo
        data.update(over)
        return data

    def test_page_renders_and_module_off_hides_it_but_keeps_data(self):
        r = self.client.get('/threat-exposure/settings/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Category weights')
        Finding.objects.create(organization=self.a, dedup_key='keep', title='kept', category='identity')
        set_system(threat_exposure_enabled=False)
        self.assertEqual(self.client.get('/threat-exposure/settings/').status_code, 404)
        self.assertEqual(self.client.get('/threat-exposure/templates/').status_code, 404)
        self.assertTrue(Finding.objects.filter(dedup_key='keep').exists())
        self.assertEqual(ControlDefinition.objects.count(), len(list(seed_data.control_rows())))

    def test_weights_must_total_100(self):
        rev = ScoringConfig.get().revision
        r = self.client.post('/threat-exposure/settings/', self.weights_post(**{'w-w_identity': 16}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'must total 100')
        self.assertEqual(ScoringConfig.get().revision, rev)
        r = self.client.post('/threat-exposure/settings/', self.weights_post(
            **{'w-w_identity': 16, 'w-w_physical': 0}))
        self.assertEqual(r.status_code, 302)
        cfg = ScoringConfig.get()
        self.assertEqual(cfg.category_weights['identity'], 16)
        self.assertEqual(cfg.revision, rev + 1)
        log = AuditLog.objects.filter(extra_data__event='threat_weights_changed').latest('id')
        self.assertEqual(log.user, self.su)
        self.assertEqual(log.extra_data['changed_fields']['category_weights']['to']['identity'], 16)

    def test_settings_change_audited_and_ai_max_bounded(self):
        st = ThreatExposureSettings.get()
        data = {'section': 'settings'}
        for f in ['ai_adjustment_mode', 'ai_adjustment_max_points', 'unknown_treatment',
                  'insufficient_completeness', 'insufficient_confidence', 'provisional_completeness',
                  'provisional_confidence', 'default_freshness_days', 'reassessment_interval_days',
                  'evidence_retention_days', 'intel_fetch_run_retention_days', 'intel_revision_retention_days',
                  'intel_news_retention_days', 'intel_import_run_retention_days']:
            data[f's-{f}'] = getattr(st, f)
        for f, _l, _d in FEATURE_SWITCHES:
            if getattr(st, f):
                data[f's-{f}'] = 'on'
        bad = dict(data, **{'s-ai_adjustment_max_points': 26})
        self.assertEqual(self.client.post('/threat-exposure/settings/', bad).status_code, 200)
        self.assertEqual(ThreatExposureSettings.get().ai_adjustment_max_points, 10)
        good = dict(data, **{'s-ai_adjustment_max_points': 15, 's-customer_visibility_enabled': 'on'})
        self.assertEqual(self.client.post('/threat-exposure/settings/', good).status_code, 302)
        st = ThreatExposureSettings.get()
        self.assertEqual(st.ai_adjustment_max_points, 15)
        self.assertTrue(st.customer_visibility_enabled)
        log = AuditLog.objects.filter(extra_data__event='threat_settings_changed').latest('id')
        self.assertIn('customer_visibility_enabled', log.extra_data['changed_fields'])

    def test_override_change_audited(self):
        rule = CriticalOverrideRule.objects.get(key=C.OVERRIDE_PUBLIC_RDP_NO_MFA)
        rules = list(CriticalOverrideRule.objects.all())
        data = {'section': 'overrides', 'o-TOTAL_FORMS': len(rules), 'o-INITIAL_FORMS': len(rules)}
        for i, r in enumerate(rules):
            data[f'o-{i}-id'] = r.pk
            data[f'o-{i}-floor'] = 90 if r.pk == rule.pk else r.floor
            if r.enabled:
                data[f'o-{i}-enabled'] = 'on'
        self.assertEqual(self.client.post('/threat-exposure/settings/', data).status_code, 302)
        rule.refresh_from_db()
        self.assertEqual(rule.floor, 90)
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_override_changed').exists())

    def test_templates_list_and_edit(self):
        self.assertContains(self.client.get('/threat-exposure/templates/'), 'Healthcare')
        t = IndustryTemplate.objects.filter(category_weights={}).first() or IndustryTemplate.objects.first()
        data = {'t-name': 'Renamed', 't-description': '', 't-review_interval_days': 180, 't-regulatory_notes': '',
                't-is_active': 'on'}
        r = self.client.post(f'/threat-exposure/templates/{t.pk}/', data)
        self.assertEqual(r.status_code, 302)
        t.refresh_from_db()
        self.assertEqual((t.name, t.review_interval_days, t.category_weights), ('Renamed', 180, {}))
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_template_changed').exists())
        data['w-w_identity'] = 50
        r = self.client.post(f'/threat-exposure/templates/{t.pk}/', data)
        self.assertEqual(r.status_code, 200)  # partial weights refused

    def test_permissions_on_pages(self):
        l2 = make_tech('te-page-l2', 'tech_l2')
        c = Client()
        c.force_login(l2)
        self.assertEqual(c.get('/threat-exposure/settings/').status_code, 403)
        self.assertEqual(c.get('/threat-exposure/templates/').status_code, 403)
        cust = User.objects.create_user('te-page-cust', password='pw')
        Membership.objects.create(user=cust, organization=self.a, role=Role.OWNER, is_active=True)
        c.force_login(cust)
        self.assertIn(c.get('/threat-exposure/settings/').status_code, (403, 404))
        sec = make_tech('te-page-sec', 'security_admin')
        c.force_login(sec)
        self.assertEqual(c.get('/threat-exposure/settings/').status_code, 200)


class MaintenanceCommandTests(_Base):
    def test_expires_past_exceptions_only_when_module_on(self):
        exc = RiskException.objects.create(organization=self.a, identified_risk='x', decision='accepted_risk',
                                           expires_on=date.today() - timedelta(days=1))
        ca = ControlAssessment.objects.create(organization=self.a, control=self.control, state='missing',
                                              accepted_risk=True, exception=exc)
        set_system(threat_exposure_enabled=False)
        call_command('threat_exposure_maintenance', stdout=StringIO())
        exc.refresh_from_db()
        self.assertEqual(exc.decision, 'accepted_risk')
        set_system(threat_exposure_enabled=True)
        call_command('threat_exposure_maintenance', stdout=StringIO())
        exc.refresh_from_db()
        ca.refresh_from_db()
        self.assertEqual(exc.decision, 'expired')
        self.assertFalse(ca.accepted_risk)
        self.assertEqual(ca.state, 'missing')
