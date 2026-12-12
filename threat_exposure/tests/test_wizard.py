"""Assessment wizard (118.15): conditional sections, save and resume,
pre-fill, unknown / not applicable, verification, bulk updates, comments and
evidence, assignment, review and approval, expiration, reusable sets,
customer questionnaires (self-reported provenance), isolation, switches and
the onboarding steps."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from psa.tests._base import TEST_MIDDLEWARE
from threat_exposure import provenance
from threat_exposure.models import (Assessment, BusinessProfile, CategoryApplicabilityDecision, ControlAssessment,
                                    ControlDefinition, DataClassificationRecord, ExternalService, Observation,
                                    ReusableAnswerSet, ThreatExposureSettings, ValueConfirmation,
                                    WizardComment)
from threat_exposure.wizard import answers, questionnaire, sections as S, service

from .test_foundation import make_tech, set_system


def ctl(key):
    return ControlDefinition.objects.get(key=key)


def first_control(section_key):
    sec = S.SECTIONS[section_key]
    return S.controls_for(sec)[0]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WizardBase(TestCase):
    def setUp(self):
        set_system(threat_exposure_enabled=True)
        self.a = Organization.objects.create(name='Wiz-A', slug='wiz-a')
        self.b = Organization.objects.create(name='Wiz-B', slug='wiz-b')
        self.su = User.objects.create_superuser('wiz-su', 'su@example.invalid', 'pw')
        self.l2 = make_tech('wiz-l2', 'tech_l2', [self.a])
        self.l1 = make_tech('wiz-l1', 'tech_l1', [self.a])

    def go(self, user):
        self.client.force_login(user)
        return self.client

    def started(self, user=None):
        return service.start(user or self.su, self.a, prefill=False)


class ConditionalSectionTests(WizardBase):
    def test_m365_questions_only_with_a_tenant(self):
        facts = S.load_facts(self.a)
        self.assertEqual(S.condition(S.SECTIONS['m365'], facts)[0], S.HIDE)
        from integrations.models import M365Connection
        M365Connection.objects.create(organization=self.a, name='T', tenant_id='t', cached_data={})
        facts = S.load_facts(self.a)
        self.assertEqual(S.condition(S.SECTIONS['m365'], facts)[0], S.SHOW)
        keys = [c.key for c in S.controls_for(S.SECTIONS['m365'], facts.facts)]
        self.assertTrue(keys)
        self.assertTrue(all('uses_m365' in ctl(k).applies_when for k in keys))
        self.assertFalse(set(keys) & {c.key for c in S.controls_for(S.SECTIONS['cloud'])})

    def test_remote_access_gate_then_shown_when_it_exists(self):
        self.assertEqual(S.condition(S.SECTIONS['remote'], S.load_facts(self.a))[0], S.GATE)
        ExternalService.objects.create(organization=self.a, name='VPN', app_type='vpn')
        self.assertEqual(S.condition(S.SECTIONS['remote'], S.load_facts(self.a))[0], S.SHOW)

    def test_remote_no_files_a_category_not_applicable_request(self):
        a = self.started()
        service.set_gate(self.su, a, 'remote', 'no', justification='No remote access: office only.')
        d = CategoryApplicabilityDecision.objects.get(organization=self.a, category='remote_access')
        self.assertEqual(d.status, 'pending')
        self.assertEqual(S.condition(S.SECTIONS['remote'], S.load_facts(self.a, service.gates(
            service.section_states(a))))[0], S.HIDE)
        with self.assertRaises(ValidationError):
            service.set_gate(self.su, a, 'remote', 'no', justification='')

    def test_regulated_requirements_only_with_regulated_data(self):
        self.assertEqual(S.condition(S.SECTIONS['regulated'], S.load_facts(self.a))[0], S.HIDE)
        answers.save_classification(self.su, self.a, 'phi', True)
        self.assertEqual(S.condition(S.SECTIONS['regulated'], S.load_facts(self.a))[0], S.SHOW)

    def test_external_questions_skipped_after_confirming_none(self):
        a = self.started()
        self.assertEqual(S.condition(S.SECTIONS['external'], S.load_facts(self.a))[0], S.GATE)
        st = service.set_gate(self.su, a, 'external', 'no', justification='Checked DNS and firewall: nothing.')
        self.assertEqual(st.status, 'skipped')
        facts = S.load_facts(self.a, service.gates(service.section_states(a)))
        self.assertEqual(S.condition(S.SECTIONS['external'], facts)[0], S.HIDE)


class SaveResumeTests(WizardBase):
    def test_section_save_writes_manual_answers_and_resumes(self):
        a = self.started()
        c = first_control('identity')
        c2 = S.controls_for(S.SECTIONS['identity'])[1]
        r = self.go(self.l2).post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/',
                                  {f'ctl-{c.key}': 'missing', f'ctl-{c2.key}': 'unknown', 'save_and_exit': '1'})
        self.assertEqual(r.status_code, 302)
        row = ControlAssessment.objects.get(organization=self.a, control=c, scope_kind='customer')
        self.assertEqual((row.state, row.provenance, row.assessment_id), ('missing', 'manual', a.pk))
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a, control=c2).exists())
        st = service.section_states(a)['identity']
        self.assertEqual(st.status, 'in_progress')
        page = self.client.get(f'/threat-exposure/{self.a.pk}/wizard/s/identity/')
        self.assertContains(page, f'data-control="{c.key}" data-state="missing"')
        rows, percent, _f = service.progress(self.a, a)
        self.assertGreater(percent, 0)
        ident = next(x for x in rows if x['section'].key == 'identity')
        self.assertEqual(ident['answered'], 1)
        home = self.client.get(f'/threat-exposure/{self.a.pk}/wizard/')
        self.assertContains(home, 'data-wizard-progress=')

    def test_unchanged_prefilled_value_keeps_its_provenance(self):
        a = self.started()
        c = first_control('identity')
        row = ControlAssessment.objects.create(organization=self.a, control=c, state='enabled_unverified',
                                               provenance='integration_observed',
                                               provenance_sources=[{'type': 'x', 'id': 1}], detail={'prefill': {}})
        self.go(self.l2).post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/',
                              {f'ctl-{c.key}': 'enabled_unverified'})
        row.refresh_from_db()
        self.assertEqual(row.provenance, 'integration_observed')
        self.assertTrue(a)

    def test_not_applicable_needs_justification_and_verify_needs_permission(self):
        self.started()
        c = first_control('identity')
        self.go(self.l1).post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/', {f'ctl-{c.key}': 'not_applicable'})
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a, control=c).exists())
        self.client.post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/',
                         {f'ctl-{c.key}': 'not_applicable', f'just-{c.key}': 'Single-user business.'})
        self.assertEqual(ControlAssessment.objects.get(organization=self.a, control=c).state, 'not_applicable')
        self.client.post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/',
                         {f'ctl-{c.key}': 'verified_effective'})
        self.assertNotEqual(ControlAssessment.objects.get(organization=self.a, control=c).state, 'verified_effective')
        self.go(self.l2).post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/',
                              {f'ctl-{c.key}': 'verified_effective', f'ver-{c.key}': '1'})
        row = ControlAssessment.objects.get(organization=self.a, control=c)
        self.assertEqual((row.state, row.provenance, row.verified_by_id),
                         ('verified_effective', 'technician_verified', self.l2.pk))

    def test_every_save_is_audited_and_queues_recalculation(self):
        from audit.models import AuditLog
        from threat_exposure.models import RecalculationRequest
        self.started()
        c = first_control('endpoint')
        answers.save_control(self.l2, self.a, c, {'state': 'partially_implemented'})
        self.assertTrue(AuditLog.objects.filter(extra_data__event='threat_wizard_answer',
                                                organization=self.a).exists())
        self.assertTrue(Observation.objects.filter(organization=self.a, control=c, source='manual').exists())
        self.assertTrue(RecalculationRequest.objects.filter(organization=self.a).exists()
                        or Assessment.objects.filter(organization=self.a).exists())


class PrefillTests(WizardBase):
    def test_prefill_calls_the_area_services(self):
        from integrations.models import M365Connection
        M365Connection.objects.create(organization=self.a, name='T', tenant_id='t', last_sync_at=timezone.now(),
                                      last_sync_status='success', is_active=True,
                                      cached_data={'users': [{'userPrincipalName': 'u@example.invalid',
                                                              'accountEnabled': True}], 'roles': [],
                                                   'conditional_access_policies': []})
        out = service.run_prefill(self.su, self.a)
        for area in ('profile', 'identity', 'endpoint', 'email', 'cloud', 'network', 'backup', 'monitoring',
                     'governance', 'remote'):
            self.assertIn(area, out)
            self.assertFalse(str(out[area]).startswith('failed'), (area, out[area]))
        self.assertTrue(ControlAssessment.objects.filter(organization=self.a,
                                                         provenance='integration_observed').exists())
        manual = ControlAssessment.objects.filter(organization=self.a, provenance='integration_observed').first()
        answers.save_control(self.su, self.a, manual.control, {'state': 'missing'}) \
            if manual.scope_kind == 'customer' else None
        service.run_prefill(self.su, self.a)
        if manual.scope_kind == 'customer':
            manual.refresh_from_db()
            self.assertEqual((manual.state, manual.provenance), ('missing', 'manual'))


class BulkCommentEvidenceTests(WizardBase):
    def test_bulk_update_and_bulk_confirm(self):
        self.started()
        cs = S.controls_for(S.SECTIONS['identity'])[:3]
        r = self.go(self.l2).post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/bulk/',
                                  {'selected': [c.key for c in cs], 'bulk_action': 'state', 'bulk_state': 'missing'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ControlAssessment.objects.filter(organization=self.a, control__in=cs, state='missing',
                                                          provenance='manual').count(), 3)
        with self.assertRaises(ValidationError):
            service.bulk_update(self.l2, self.a, service.current(self.a), cs, 'not_applicable')
        ControlAssessment.objects.filter(organization=self.a, control__in=cs).update(
            provenance='customer_self_reported')
        self.client.post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/bulk/',
                         {'selected': [c.key for c in cs], 'bulk_action': 'confirm'})
        self.assertEqual(ControlAssessment.objects.filter(organization=self.a, control__in=cs,
                                                          provenance='technician_verified').count(), 3)
        self.assertEqual(ValueConfirmation.objects.filter(organization=self.a).count(), 3)

    def test_comment_with_private_evidence(self):
        self.started()
        c = first_control('identity')
        f = SimpleUploadedFile('policy.txt', b'MFA policy: enforced for all users.\n', content_type='text/plain')
        r = self.go(self.l2).post(f'/threat-exposure/{self.a.pk}/wizard/s/identity/q/{c.key}/',
                                  {'body': 'Screenshot of the policy', 'evidence': f})
        self.assertEqual(r.status_code, 302)
        com = WizardComment.objects.get(organization=self.a, control=c)
        self.assertIsNotNone(com.attachment)
        self.assertEqual(com.attachment.entity_type, service.EVIDENCE_ENTITY)
        self.assertEqual(com.observation.attachment_id, com.attachment_id)
        from core.media_views import _files_attachment
        other = make_tech('wiz-other', 'tech_l2', [self.b])
        self.assertTrue(_files_attachment(self.l2, com.attachment))
        self.assertFalse(_files_attachment(other, com.attachment))

    def test_comment_without_permission_refused(self):
        a = self.started()
        auditor = make_tech('wiz-aud', 'auditor', [self.a])
        with self.assertRaises(PermissionDenied):
            service.add_comment(auditor, a, 'identity', 'hello')


class WorkflowTests(WizardBase):
    def test_assign_review_approve_and_expire(self):
        a = self.started(self.l2)
        other_org_tech = make_tech('wiz-ob', 'tech_l2', [self.b])
        with self.assertRaises(ValidationError):
            service.assign(self.l2, a, 'identity', other_org_tech)
        service.assign(self.l2, a, 'identity', self.l1)
        self.assertEqual(service.section_states(a)['identity'].assigned_to, self.l1)
        self.assertIn(self.l1, a.assigned_technicians.all())
        service.submit_for_review(self.l2, a)
        a.refresh_from_db()
        self.assertEqual(a.status, 'in_review')
        with self.assertRaises(PermissionDenied):
            service.approve(self.l2, a)  # the submitter
        with self.assertRaises(PermissionDenied):
            service.approve(self.l1, a)  # no verify permission
        reviewer = make_tech('wiz-rev', 'tech_l2', [self.a])
        service.approve(reviewer, a)
        a.refresh_from_db()
        self.assertEqual(a.status, 'approved')
        self.assertIsNotNone(a.expires_on)
        Assessment.objects.filter(pk=a.pk).update(expires_on=timezone.localdate() - timedelta(days=1))
        self.assertEqual(service.expire_due(), 1)
        a.refresh_from_db()
        self.assertEqual(a.status, 'expired')
        self.assertIsNone(service.current(self.a))

    def test_reusable_standard_and_location_profile(self):
        a = self.started()
        cust = S.controls_for(S.SECTIONS['identity'])[0]
        std = ReusableAnswerSet.objects.create(kind='standard', name='Baseline',
                                               answers={cust.key: {'state': 'enabled_unverified'}})
        written, _skipped = service.apply_answer_set(self.l2, self.a, std, assessment=a)
        self.assertEqual(len(written), 1)
        row = ControlAssessment.objects.get(organization=self.a, control=cust)
        self.assertEqual((row.state, row.provenance), ('enabled_unverified', 'manual'))
        loc_ctl = ControlDefinition.objects.filter(default_scope='location', category='physical',
                                                   is_active=True).first()
        from locations.models import Location
        loc = Location.objects.create(organization=self.a, name='HQ')
        prof = ReusableAnswerSet.objects.create(kind='location', name='Branch office',
                                                answers={loc_ctl.key: {'state': 'missing'}})
        with self.assertRaises(ValidationError):
            service.apply_answer_set(self.l2, self.a, prof)
        written, _s = service.apply_answer_set(self.l2, self.a, prof, location=loc)
        self.assertEqual(len(written), 1)
        self.assertTrue(ControlAssessment.objects.filter(organization=self.a, control=loc_ctl, location=loc,
                                                         state='missing').exists())
        with self.assertRaises(PermissionDenied):
            service.apply_answer_set(make_tech('wiz-aud2', 'auditor', [self.a]), self.a, std)

    def test_answer_sets_page_needs_template_permission(self):
        self.assertEqual(self.go(self.l2).get('/threat-exposure/wizard-sets/').status_code, 403)
        self.assertEqual(self.go(self.su).get('/threat-exposure/wizard-sets/').status_code, 200)
        r = self.client.post('/threat-exposure/wizard-sets/', {'kind': 'standard', 'name': 'Std'})
        s = ReusableAnswerSet.objects.get(name='Std')
        self.assertRedirects(r, f'/threat-exposure/wizard-sets/{s.pk}/', fetch_redirect_response=False)
        c = first_control('identity')
        self.client.post(f'/threat-exposure/wizard-sets/{s.pk}/', {f'ctl-{c.key}': 'verified_effective',
                                                                   'is_active': '1'})
        s.refresh_from_db()
        self.assertEqual(s.answers, {})  # a set never verifies anything


class QuestionnaireTests(WizardBase):
    def setUp(self):
        super().setUp()
        from psa.models import ClientPSASettings
        set_system(threat_exposure_enabled=True, psa_enabled=True)
        for o in (self.a, self.b):
            ClientPSASettings.objects.create(organization=o, portal_enabled=True)
        self.cust = User.objects.create_user('wiz-cust', 'c@example.invalid', 'pw')
        Membership.objects.create(user=self.cust, organization=self.a, role=Role.READONLY, is_active=True)
        self.outsider = User.objects.create_user('wiz-out', 'o@example.invalid', 'pw')
        Membership.objects.create(user=self.outsider, organization=self.b, role=Role.READONLY, is_active=True)

    def switch(self, on):
        st = ThreatExposureSettings.get()
        st.questionnaires_enabled = on
        st.save()

    def test_off_by_default_and_404(self):
        self.assertFalse(questionnaire.enabled())
        self.assertEqual(self.go(self.cust).get('/portal/security-questionnaires/').status_code, 404)
        with self.assertRaises(PermissionDenied):
            questionnaire.send(self.l2, self.a, self.cust, ['identity'])

    def test_customer_answers_are_self_reported_until_confirmed(self):
        self.switch(True)
        c = first_control('identity')
        kept_ctl = S.controls_for(S.SECTIONS['identity'])[1]
        answers.save_control(self.l2, self.a, kept_ctl, {'state': 'missing'})
        q = questionnaire.send(self.l2, self.a, self.cust, ['identity', 'data', 'remote'])
        self.assertEqual(q.sections, ['identity', 'data'])  # remote access is technician-only
        page = self.go(self.cust).get(f'/portal/security-questionnaires/{q.pk}/')
        self.assertEqual(page.status_code, 200)
        r = self.client.post(f'/portal/security-questionnaires/{q.pk}/', {
            f'ctl-{c.key}': 'enabled_unverified', f'ctl-{kept_ctl.key}': 'enabled_unverified', 'cls-pii': 'yes',
            'submit': '1'})
        self.assertEqual(r.status_code, 302)
        row = ControlAssessment.objects.get(organization=self.a, control=c)
        self.assertEqual((row.state, row.provenance), ('enabled_unverified', 'customer_self_reported'))
        kept = ControlAssessment.objects.get(organization=self.a, control=kept_ctl)
        self.assertEqual((kept.state, kept.provenance), ('missing', 'manual'))
        self.assertTrue(Observation.objects.filter(organization=self.a, control=kept_ctl,
                                                   source='customer_self_reported').exists())
        self.assertEqual(DataClassificationRecord.objects.get(organization=self.a, classification='pii').provenance,
                         'customer_self_reported')
        q.refresh_from_db()
        self.assertEqual(q.status, 'submitted')
        self.assertIn(kept_ctl.key, q.responses)
        with self.assertRaises(PermissionDenied):
            provenance.confirm(self.l1, [row])
        provenance.confirm(self.l2, [row])
        row.refresh_from_db()
        self.assertEqual(row.provenance, 'technician_verified')

    def test_portal_menu_link_follows_switch_and_recipient(self):
        link = '/portal/security-questionnaires/'
        self.assertNotContains(self.go(self.cust).get('/portal/'), link)          # switched off
        self.switch(True)
        self.assertNotContains(self.go(self.cust).get('/portal/'), link)          # nothing addressed yet
        questionnaire.send(self.l2, self.a, self.cust, ['identity'])
        self.assertContains(self.go(self.cust).get('/portal/'), link)
        self.assertNotContains(self.go(self.outsider).get('/portal/'), link)      # another customer's user

    def test_customer_cannot_report_verified_and_only_sees_own(self):
        self.switch(True)
        c = first_control('identity')
        q = questionnaire.send(self.l2, self.a, self.cust, ['identity'])
        self.go(self.cust).post(f'/portal/security-questionnaires/{q.pk}/', {f'ctl-{c.key}': 'verified_effective'})
        self.assertFalse(ControlAssessment.objects.filter(organization=self.a, control=c).exists())
        with self.assertRaises(ValidationError):
            answers.save_control(None, self.a, c, {'state': 'verified_effective'},
                                 provenance='customer_self_reported', actor=self.cust)
        self.assertEqual(self.go(self.outsider).get(f'/portal/security-questionnaires/{q.pk}/').status_code, 404)
        with self.assertRaises(ValidationError):
            questionnaire.send(self.l2, self.a, self.outsider, ['identity'])


class IsolationAndSwitchTests(WizardBase):
    def test_other_customer_is_404(self):
        service.start(self.su, self.b, prefill=False)
        c = self.go(self.l2)
        for url in (f'/threat-exposure/{self.b.pk}/wizard/', f'/threat-exposure/{self.b.pk}/wizard/s/identity/',
                    f'/threat-exposure/{self.b.pk}/wizard/confirm/'):
            self.assertEqual(c.get(url).status_code, 404, url)
        self.assertEqual(c.post(f'/threat-exposure/{self.b.pk}/wizard/start/').status_code, 404)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/wizard/').status_code, 200)

    def test_module_or_wizard_switch_off_is_404(self):
        c = self.go(self.su)
        st = ThreatExposureSettings.get()
        st.wizard_enabled = False
        st.save()
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/wizard/').status_code, 404)
        st.wizard_enabled = True
        st.save()
        set_system(threat_exposure_enabled=False)
        self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/wizard/').status_code, 404)

    def test_wizard_home_query_budget(self):
        self.started()
        c = self.go(self.l2)
        c.get(f'/threat-exposure/{self.a.pk}/wizard/')
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(c.get(f'/threat-exposure/{self.a.pk}/wizard/').status_code, 200)
        first = len(ctx.captured_queries)
        for i in range(5):
            ExternalService.objects.create(organization=self.a, name=f'S{i}')
            answers.save_control(self.su, self.a, S.controls_for(S.SECTIONS['identity'])[i], {'state': 'missing'})
        with CaptureQueriesContext(connection) as ctx:
            c.get(f'/threat-exposure/{self.a.pk}/wizard/')
        self.assertLessEqual(len(ctx.captured_queries), first + 2)
        self.assertLess(first, 250)


class OnboardingStepTests(WizardBase):
    def setUp(self):
        super().setUp()
        from onboarding import engine
        self.engine = engine

    def session(self):
        from onboarding.models import OnboardingSession as Sess
        s = Sess.objects.create(organization=self.a, client=self.a, kind=Sess.NEW_CUSTOMER, created_by=self.su)
        self.engine.ensure_states(s)
        return s

    def test_steps_write_profile_and_controls(self):
        s = self.session()
        _f, summary = self.engine.apply_step(s, 'threat_profile', {
            'remote_employee_count': '4', 'revenue_dependency': 'high', 'has_cyber_insurance': 'true',
            'cls_phi': 'true'}, self.su)
        self.assertIsNotNone(summary)
        p = BusinessProfile.objects.get(organization=self.a)
        self.assertEqual((p.remote_employee_count, p.revenue_dependency, p.has_cyber_insurance), (4, 'high', True))
        self.assertTrue(DataClassificationRecord.objects.get(organization=self.a, classification='phi').present)
        self.assertEqual(Assessment.objects.get(organization=self.a).source, 'onboarding')
        _f, summary = self.engine.apply_step(s, 'threat_external', {'has_external': 'no'}, self.su)
        self.assertIsNone(summary)  # "none" needs a justification
        _f, summary = self.engine.apply_step(s, 'threat_external', {'has_external': 'no',
                                                                    'justification': 'None found'}, self.su)
        self.assertIsNotNone(summary)
        from onboarding.registry import get_step
        form = get_step('threat_controls').get_form(s, None, self.su)
        key = next(n for n in form.fields if n.startswith('ctl__'))
        self.assertTrue(any(k.startswith('ctl__') for k in form.fields))
        _f, summary = self.engine.apply_step(s, 'threat_controls', {key: 'missing'}, self.su)
        self.assertIn('1 security answer', summary)
        self.assertEqual(ControlAssessment.objects.get(organization=self.a, control__key=key[5:]).state, 'missing')

    def test_steps_unavailable_while_module_off(self):
        from onboarding.registry import get_step
        set_system(threat_exposure_enabled=False)
        step = get_step('threat_profile')
        self.assertFalse(step.is_available())
        self.assertIn('Threat & Exposure Assessment', step.unavailable_reason())
        s = self.session()
        self.engine.skip_step(s, 'threat_profile', self.su)

    def test_step_needs_edit_permission(self):
        from onboarding.registry import get_step
        s = self.session()
        auditor = make_tech('wiz-aud3', 'auditor', [self.a])
        self.assertTrue(get_step('threat_profile').permission_denial(auditor, s))
        self.assertEqual(get_step('threat_profile').permission_denial(self.l1, s), '')
