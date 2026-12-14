"""116.42 Suggested security checklist: catalog areas, MSP baseline, per-customer checklist and Apply."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.a11y_lint import check_html
from customer360 import security_baseline as sb
from customer360.models import SecurityBaselineSuggestion, SecurityControl, SecurityException
from customer360.models.security import AREA_LABELS, DEFAULT_BASELINE, SECURITY_AREAS
from customer360.security_profile import profile_rows
from customer360.tests.test_security_backup import FULL, READ_ONLY, _tech
from psa.tests._base import TEST_MIDDLEWARE

SC = SecurityControl
ORIGINAL_AREAS = ('edr_av', 'firewall', 'mfa', 'iam', 'password_policy', 'password_manager', 'conditional_access',
                  'device_compliance', 'encryption', 'local_admin', 'app_control', 'removable_media', 'dlp',
                  'email_security', 'dns_web_filtering', 'vulnerability_mgmt', 'patch_mgmt', 'awareness_training',
                  'siem_logging', 'incident_response', 'remote_access', 'cyber_insurance', 'regulatory')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        from core.models import Organization
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360cl')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360cl')
        cls.tech = _tech('c360cl-tech', cls.org, **FULL)
        cls.viewer = _tech('c360cl-viewer', cls.org, **READ_ONLY)
        cls.settings_admin = _tech('c360cl-settings', cls.org, org_manage_settings=True, **FULL)

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        return self.client

    @staticmethod
    def baseline_log():
        return AuditLog.objects.filter(object_type='security_baseline',
                                       description__startswith='Suggested security checklist').latest('pk')

    def checklist(self, org=None):
        return sb.checklist(profile_rows(org or self.org))

    def apply(self, user=None, org=None):
        return self.login(user or self.tech).post(
            reverse('customer360:security_checklist_apply', args=[(org or self.org).pk]))


class CatalogAndDefaultsTests(_Base):

    def test_existing_keys_kept_and_network_areas_added(self):
        keys = [k for k, _l, _d in SECURITY_AREAS]
        for k in ORIGINAL_AREAS:
            self.assertIn(k, keys)
        for k in ('ip_reputation_inbound', 'ip_reputation_outbound', 'geoip_blocking', 'dns_security',
                  'admin_exposure', 'network_segmentation', 'backup_protection'):
            self.assertIn(k, keys)
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(len(k) <= 30 for k in keys))

    def test_defaults_work_without_stored_rows(self):
        self.assertFalse(SecurityBaselineSuggestion.objects.exists())
        base = {s.area: s for s in sb.effective_baseline()}
        self.assertEqual(set(base), set(AREA_LABELS))
        for area in ('dns_web_filtering', 'ip_reputation_inbound', 'ip_reputation_outbound', 'mfa', 'edr_av',
                     'patch_mgmt', 'backup_protection', 'email_security'):
            self.assertTrue(base[area].suggested, area)
            self.assertEqual(base[area].level, 'required', area)
            self.assertTrue(base[area].guidance, area)
        self.assertFalse(base['regulatory'].suggested)
        self.assertTrue(all(k in AREA_LABELS for k in DEFAULT_BASELINE))
        self.assertTrue(all(len(g) <= 255 for _s, _l, g in DEFAULT_BASELINE.values()))

    def test_stored_row_overrides_default(self):
        SecurityBaselineSuggestion.objects.create(area='mfa', suggested=False, level='recommended', guidance='x')
        base = {s.area: s for s in sb.effective_baseline()}
        self.assertFalse(base['mfa'].suggested)
        self.assertTrue(base['mfa'].differs_from_default)
        self.assertNotIn('mfa', [it.suggestion.area for it in self.checklist()['items']])


class ChecklistStateTests(_Base):

    def test_states_from_control_data(self):
        today = timezone.localdate()
        SC.objects.create(organization=self.org, area='edr_av', configured_state='configured',
                          configured_source='msp_documentation')
        SC.objects.create(organization=self.org, area='mfa', verification_result='compliant',
                          verified_at=timezone.now(), verification_evidence='checked')
        SC.objects.create(organization=self.org, area='patch_mgmt', configured_state='not_configured')
        SC.objects.create(organization=self.org, area='geoip_blocking', requirement='not_required',
                          requirement_source='customer_policy')
        SecurityException.objects.create(organization=self.org, area='encryption', title='x', reason='y',
                                         approver_name='z', approved_on=today,
                                         expires_on=today + timedelta(days=60))
        cl = self.checklist()
        states = {it.suggestion.area: it.state for it in cl['items']}
        self.assertEqual(states['edr_av'], 'configured')
        self.assertEqual(states['mfa'], 'verified')
        self.assertEqual(states['patch_mgmt'], 'gap')
        self.assertEqual(states['geoip_blocking'], 'not_required')
        self.assertEqual(states['encryption'], 'exception')
        self.assertEqual(states['ip_reputation_inbound'], 'not_started')
        self.assertEqual(cl['done'], 2)
        self.assertEqual(cl['applicable'], cl['total'] - 1)
        self.assertEqual(cl['to_apply'], cl['total'] - 1)   # everything but the one with a requirement

    def test_expired_verification_is_not_done(self):
        SC.objects.create(organization=self.org, area='mfa', verification_result='compliant',
                          verified_at=timezone.now() - timedelta(days=400), verification_valid_days=365,
                          verification_evidence='old')
        states = {it.suggestion.area: it.state for it in self.checklist()['items']}
        self.assertEqual(states['mfa'], 'configured')
        self.assertEqual(self.checklist()['done'], 0)


class ApplyTests(_Base):

    def test_apply_creates_msp_standard_requirements_only(self):
        r = self.apply()
        self.assertEqual(r.status_code, 302)
        suggested = [s for s in sb.effective_baseline() if s.suggested]
        ctls = {c.area: c for c in SC.objects.filter(organization=self.org)}
        self.assertEqual(set(ctls), {s.area for s in suggested})
        for s in suggested:
            c = ctls[s.area]
            self.assertEqual((c.requirement, c.requirement_source), (s.level, 'msp_standard'))
            self.assertEqual(c.required_level, s.guidance)
            self.assertEqual(c.configured_state, SC.CFG_UNKNOWN)
            self.assertEqual(c.verification_result, SC.VER_UNVERIFIED)
            self.assertIsNone(c.verified_at)
            self.assertIsNone(c.configured_at)
            self.assertEqual(c.created_by, self.tech)
        self.assertFalse(SC.objects.filter(organization=self.other).exists())
        log = AuditLog.objects.filter(object_type='security_checklist', organization=self.org).latest('pk')
        self.assertEqual(len(log.extra_data['created']), len(suggested))

    def test_apply_never_overwrites_a_set_requirement(self):
        kept = SC.objects.create(organization=self.org, area='mfa', requirement='recommended',
                                 requirement_source='customer_policy', required_level='Admins only')
        declined = SC.objects.create(organization=self.org, area='geoip_blocking', requirement='not_required',
                                     requirement_source='customer_policy')
        unknown = SC.objects.create(organization=self.org, area='edr_av', configured_state='configured',
                                    configured_source='vendor_portal', required_level='Own wording')
        self.apply()
        kept.refresh_from_db()
        declined.refresh_from_db()
        unknown.refresh_from_db()
        self.assertEqual((kept.requirement, kept.requirement_source, kept.required_level),
                         ('recommended', 'customer_policy', 'Admins only'))
        self.assertEqual((declined.requirement, declined.requirement_source), ('not_required', 'customer_policy'))
        # Unknown requirement filled in; configured state and own wording untouched.
        self.assertEqual((unknown.requirement, unknown.requirement_source), ('required', 'msp_standard'))
        self.assertEqual((unknown.configured_state, unknown.configured_source, unknown.required_level),
                         ('configured', 'vendor_portal', 'Own wording'))
        log = AuditLog.objects.filter(object_type='security_checklist').latest('pk')
        self.assertIn('mfa', log.extra_data['kept'])
        self.assertIn('edr_av', log.extra_data['updated'])

    def test_apply_twice_changes_nothing(self):
        self.apply()
        before = list(SC.objects.filter(organization=self.org).values_list('area', 'requirement', 'updated_at'))
        self.apply()
        after = list(SC.objects.filter(organization=self.org).values_list('area', 'requirement', 'updated_at'))
        self.assertEqual(before, after)
        self.assertEqual(self.checklist()['to_apply'], 0)

    def test_not_suggested_area_is_left_alone(self):
        SecurityBaselineSuggestion.objects.create(area='mfa', suggested=False, level='required')
        self.apply()
        self.assertFalse(SC.objects.filter(organization=self.org, area='mfa').exists())
        self.assertFalse(SC.objects.filter(organization=self.org, area='regulatory').exists())

    def test_change_rules_refuse_without_breaking(self):
        from customer360.models import CustomerGovernance
        CustomerGovernance.objects.create(organization=self.org, protect_security=True,
                                          security_perm='org_manage_settings')
        r = self.apply()
        self.assertEqual(r.status_code, 302)
        self.assertFalse(SC.objects.filter(organization=self.org).exists())
        log = AuditLog.objects.filter(object_type='security_checklist').latest('pk')
        self.assertTrue(log.extra_data['refused'])


class AccessTests(_Base):

    def test_apply_needs_post_edit_and_scope(self):
        url = reverse('customer360:security_checklist_apply', args=[self.org.pk])
        self.assertEqual(self.login(self.tech).get(url).status_code, 405)
        self.assertEqual(self.apply(self.viewer).status_code, 403)
        self.assertEqual(self.apply(self.tech, org=self.other).status_code, 404)
        customer = User.objects.create_user('c360cl-portal', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        self.assertEqual(self.apply(customer).status_code, 404)
        nosec = _tech('c360cl-nosec', self.org, assets_view=True, assets_edit=True, security_alerts_view=False)
        self.assertEqual(self.apply(nosec).status_code, 404)
        self.assertFalse(SC.objects.exists())

    def test_baseline_read_by_staff_changed_with_settings_permission(self):
        lst = reverse('customer360:security_baseline')
        edit = reverse('customer360:security_baseline_edit', args=['ip_reputation_inbound'])
        reset = reverse('customer360:security_baseline_reset', args=['ip_reputation_inbound'])
        c = self.login(self.tech)
        r = c.get(lst)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, edit)
        self.assertEqual(c.get(edit).status_code, 403)
        self.assertEqual(c.post(edit, {'suggested': 'on', 'level': 'recommended'}).status_code, 403)
        self.assertEqual(c.post(reset).status_code, 403)
        self.assertFalse(SecurityBaselineSuggestion.objects.exists())
        customer = User.objects.create_user('c360cl-portal2', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        c = self.login(customer)
        for url in (lst, edit):
            self.assertEqual(c.get(url).status_code, 404, url)
        self.assertEqual(c.post(reset).status_code, 404)

    def test_baseline_edit_and_reset_are_audited(self):
        edit = reverse('customer360:security_baseline_edit', args=['ip_reputation_inbound'])
        c = self.login(self.settings_admin)
        r = c.get(edit)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(check_html(r.content.decode()), [])
        r = c.post(edit, {'suggested': 'on', 'level': 'recommended', 'guidance': ' Block lists on the edge. '})
        self.assertEqual(r.status_code, 302)
        row = SecurityBaselineSuggestion.objects.get(area='ip_reputation_inbound')
        self.assertEqual((row.suggested, row.level, row.guidance, row.updated_by),
                         (True, 'recommended', 'Block lists on the edge.', self.settings_admin))
        log = self.baseline_log()
        self.assertEqual(log.action, 'create')
        self.assertIn('level', log.extra_data['changed'])
        self.assertIsNone(log.organization)
        # Unknown area 404, reset restores the shipped default.
        self.assertEqual(c.get(reverse('customer360:security_baseline_edit', args=['nope'])).status_code, 404)
        r = c.post(reverse('customer360:security_baseline_reset', args=['ip_reputation_inbound']))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(SecurityBaselineSuggestion.objects.exists())
        self.assertEqual(self.baseline_log().action, 'delete')
        base = {s.area: s for s in sb.effective_baseline()}
        self.assertEqual(base['ip_reputation_inbound'].level, 'required')


class RenderTests(_Base):

    def test_security_tab_shows_checklist_and_apply_with_confirmation(self):
        url = reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security'
        r = self.login(self.tech).get(url)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('id="c360-security-checklist"', html)
        self.assertIn('data-checklist-area="ip_reputation_outbound"', html)
        self.assertIn(reverse('customer360:security_checklist_apply', args=[self.org.pk]), html)
        self.assertIn('data-confirm="Record ', html)
        self.assertNotIn('onsubmit', html.split('id="c360-security-checklist"')[1].split('</section>')[0])
        self.assertEqual(check_html(html), [])

    def test_viewer_sees_checklist_without_apply(self):
        SC.objects.create(organization=self.org, area='mfa')
        html = self.login(self.viewer).get(
            reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security').content.decode()
        self.assertIn('id="c360-security-checklist"', html)
        self.assertNotIn(reverse('customer360:security_checklist_apply', args=[self.org.pk]), html)

    def test_apply_hidden_when_nothing_to_apply(self):
        self.apply()
        html = self.login(self.tech).get(
            reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security').content.decode()
        self.assertNotIn(reverse('customer360:security_checklist_apply', args=[self.org.pk]), html)
        self.assertIn('MSP standard', html)

    def test_baseline_page_renders(self):
        r = self.login(self.settings_admin).get(reverse('customer360:security_baseline'))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-area="geoip_blocking"', html)
        self.assertIn(reverse('customer360:security_baseline_edit', args=['geoip_blocking']), html)
        self.assertEqual(check_html(html), [])
