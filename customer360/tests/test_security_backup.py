"""116.17 security and compliance profile, 116.18 backup and DR profile."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Contact, Relationship, Service
from audit.models import AuditLog
from backup_monitoring.models import BackupConnection, BackupJob, ProtectedSystem, RestoreTest
from core.a11y_lint import check_html
from core.models import Organization
from customer360 import backup_coverage, security_observed as so
from customer360.models import (BackupPlan, DisasterRecoveryPlan, RecoveryObjective, RestoreTestDetail,
                                SecurityControl, SecurityException)
from customer360.security_profile import posture_for, profile_rows
from docs.models import Document
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech

SC = SecurityControl
FULL = dict(assets_view=True, assets_edit=True, security_alerts_view=True, view_backup_status=True,
            manage_backup_integrations=True)
READ_ONLY = dict(assets_view=True, security_alerts_view=True, view_backup_status=True)


def _tech(username, org, **flags):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    tpl = RoleTemplate.objects.create(name=f'r-{username}', is_system_template=False, **flags)
    Membership.objects.create(user=user, organization=org, role=Role.EDITOR, role_template=tpl, is_active=True)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360sb')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360sb')
        cls.tech = _tech('c360sb-tech', cls.org, **FULL)
        cls.viewer = _tech('c360sb-viewer', cls.org, **READ_ONLY)
        cls.server = Asset.objects.create(organization=cls.org, name='SRV-1', asset_type='server')
        cls.nas = Asset.objects.create(organization=cls.org, name='NAS-1', asset_type='nas')
        cls.laptop = Asset.objects.create(organization=cls.org, name='LT-1', asset_type='laptop')
        cls.other_server = Asset.objects.create(organization=cls.other, name='G-SRV', asset_type='server')
        cls.doc = Document.objects.create(organization=cls.org, title='Evidence', slug='c360sb-evidence', body='x')
        cls.other_doc = Document.objects.create(organization=cls.other, title='Theirs', slug='c360sb-theirs',
                                                body='x')
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Ann', last_name='Owner')
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Ole', last_name='Other')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        return self.client

    def control(self, area='mfa', **kw):
        return SecurityControl.objects.create(organization=self.org, area=area, **kw)


# -- 116.17 five states -----------------------------------------------------------------------------

class FiveStatesTests(_Base):

    def obs(self, status=so.OBSERVED, when=None, area='mfa'):
        return so.Observation(area, status, 'summary', 'source', when or timezone.now())

    def test_nothing_recorded_is_unknown_and_not_compliant(self):
        self.assertEqual(posture_for(None, [])[0], 'unknown')
        rows = profile_rows(self.org, with_observations=False)
        self.assertEqual(len(rows), 30)  # 23 areas + seven network / backup areas (116.42)
        self.assertTrue(all(r.posture == 'unknown' and not r.is_compliant for r in rows))
        self.assertFalse(SecurityControl.objects.filter(organization=self.org).exists())  # nothing stored

    def test_each_state_is_kept_apart(self):
        c = self.control(requirement=SC.REQ_REQUIRED)
        self.assertEqual(posture_for(c, [])[0], 'required_unknown')
        c.configured_state = SC.CFG_CONFIGURED
        self.assertEqual(posture_for(c, [])[0], 'configured_not_observed')
        self.assertEqual(posture_for(c, [self.obs()])[0], 'configured_observed')
        self.assertEqual(posture_for(c, [self.obs(so.GAP)])[0], 'configured_observed_gap')
        self.assertEqual(posture_for(c, [self.obs(so.STALE)])[0], 'configured_stale')
        self.assertEqual(posture_for(None, [self.obs()])[0], 'observed_only')
        c.verification_result, c.verified_at = SC.VER_COMPLIANT, timezone.now()
        self.assertEqual(posture_for(c, [])[0], 'verified_compliant')
        c.verification_result = SC.VER_NON_COMPLIANT
        self.assertEqual(posture_for(c, [])[0], 'non_compliant')
        # The record keeps every dimension separately: verifying did not touch the others.
        self.assertEqual((c.requirement, c.configured_state), (SC.REQ_REQUIRED, SC.CFG_CONFIGURED))

    def test_only_a_current_verification_reads_compliant(self):
        c = self.control(configured_state=SC.CFG_CONFIGURED, verification_result=SC.VER_COMPLIANT,
                         verification_valid_days=30)
        c.verified_at = timezone.now() - timedelta(days=31)
        posture, expired = posture_for(c, [self.obs()])
        self.assertEqual(posture, 'verification_expired')
        self.assertTrue(expired)
        # A result without a verification time is not a verification.
        c.verified_at = None
        self.assertNotEqual(posture_for(c, [])[0], 'verified_compliant')
        for status in (SC.CFG_CONFIGURED, SC.CFG_PARTIAL, SC.CFG_UNKNOWN):
            c2 = SC(organization=self.org, area='mfa', configured_state=status, requirement=SC.REQ_REQUIRED)
            self.assertNotIn(posture_for(c2, [self.obs()])[0], ('verified_compliant',))

    def test_newer_observed_gap_flags_an_older_verification(self):
        c = self.control(verification_result=SC.VER_COMPLIANT)
        c.verified_at = timezone.now() - timedelta(days=2)
        self.assertEqual(posture_for(c, [self.obs(so.GAP, timezone.now())])[0], 'attention')
        self.assertEqual(posture_for(c, [self.obs(so.GAP, timezone.now() - timedelta(days=5))])[0],
                         'verified_compliant')

    def test_section_shows_configured_not_observed(self):
        self.control(configured_state=SC.CFG_CONFIGURED, configured_source='msp_documentation')
        html = self.login(self.tech).get(
            reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security').content.decode()
        self.assertIn('Configured — not observed', html)
        self.assertIn('No integration data', html)
        self.assertNotIn('data-posture="verified_compliant"', html)
        self.assertEqual(check_html(html), [])


# -- 116.17 observed state -------------------------------------------------------------------------

class ObservedStateTests(_Base):

    def test_no_integration_data_means_no_observation(self):
        self.assertEqual(so.observations_for(self.org), {})

    def test_security_connection_for_this_customer_only(self):
        from security_alerts.models import SecurityVendorConnection as SVC
        now = timezone.now()
        SVC.objects.create(organization=self.other, client_org=self.org, name='EDR', provider='defender',
                           category='edr', last_sync_at=now - timedelta(hours=1), last_sync_status='ok')
        SVC.objects.create(organization=self.other, client_org=self.other, name='Theirs', provider='sentinelone',
                           category='edr', last_sync_at=now, last_sync_status='ok')
        SVC.objects.create(organization=self.other, client_org=self.org, name='FW', provider='fortinet',
                           category='firewall', last_sync_at=now - timedelta(days=5), last_sync_status='ok')
        obs = so.observations_for(self.org, now)
        self.assertEqual(len(obs['edr_av']), 1)
        edr = obs['edr_av'][0]
        self.assertEqual(edr.status, so.OBSERVED)
        self.assertIn('Microsoft Defender', edr.source)
        self.assertEqual(edr.observed_at, now - timedelta(hours=1))
        self.assertIn('not reported', edr.summary)   # a connection does not prove device coverage
        self.assertEqual(obs['firewall'][0].status, so.STALE)

    def test_rmm_patch_data_with_source_and_time(self):
        from integrations.models import RMMConnection, RMMDevice
        conn = RMMConnection.objects.create(organization=self.org, name='T', provider_type='tactical_rmm',
                                            base_url='https://rmm.example.com')
        when = timezone.now() - timedelta(hours=3)
        RMMDevice.objects.create(organization=self.org, connection=conn, external_id='1', device_name='PC1',
                                 data_refreshed_at=when,
                                 raw_data={'has_patches_pending': True, 'patches_last_installed': '2026-11-05T03:12:00Z'})
        RMMDevice.objects.create(organization=self.org, connection=conn, external_id='2', device_name='PC2',
                                 data_refreshed_at=when, raw_data={})
        obs = so.observations_for(self.org)['patch_mgmt'][0]
        self.assertEqual(obs.status, so.GAP)
        self.assertIn('1 of the 2 RMM devices', obs.summary)
        self.assertIn('Tactical', obs.source)
        self.assertEqual(obs.observed_at, when)

    def test_m365_conditional_access_and_device_compliance(self):
        from integrations.models import M365Connection
        when = timezone.now() - timedelta(hours=2)
        M365Connection.objects.create(organization=self.org, name='Tenant', tenant_id='t', last_sync_at=when,
                                      last_sync_status='success', cached_data={
                                          'conditional_access_policies': [
                                              {'displayName': 'Require MFA', 'state': 'enabled',
                                               'grantControls': {'builtInControls': ['mfa']}},
                                              {'displayName': 'Block legacy', 'state': 'enabledForReportingButNotEnforced',
                                               'grantControls': {'builtInControls': ['block']}}],
                                          'devices': [{'isCompliant': True}, {'isCompliant': False}, {}]})
        obs = so.observations_for(self.org)
        self.assertEqual(obs['mfa'][0].status, so.OBSERVED)
        self.assertIn('Require MFA', obs['mfa'][0].summary)
        self.assertEqual(obs['mfa'][0].observed_at, when)
        self.assertIn('1 enabled and 1 report-only', obs['conditional_access'][0].summary)
        self.assertEqual(obs['device_compliance'][0].status, so.GAP)
        self.assertIn('1 of 3 Entra devices compliant', obs['device_compliance'][0].summary)
        # Another customer sees none of it.
        self.assertEqual(so.observations_for(self.other), {})

    def test_observed_state_cannot_be_typed_in(self):
        self.login(self.tech).post(reverse('customer360:security_control_edit', args=[self.org.pk, 'mfa']), {
            'requirement': 'required', 'configured_state': 'configured', 'configured_source': 'msp_documentation',
            'observed': 'compliant', 'verification_result': 'compliant'})
        c = SecurityControl.objects.get(organization=self.org, area='mfa')
        self.assertEqual(c.verification_result, SC.VER_UNVERIFIED)
        self.assertIsNone(c.verified_at)


# -- 116.17 edits, verification, exceptions, assessments -----------------------------------------------

class SecurityEditTests(_Base):

    def test_edit_records_configured_source_time_and_audit(self):
        url = reverse('customer360:security_control_edit', args=[self.org.pk, 'edr_av'])
        c = self.login(self.tech)
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(check_html(r.content.decode()), [])
        r = c.post(url, {'requirement': 'required', 'required_level': 'All endpoints', 'configured_state': 'configured',
                         'configured_source': 'vendor_portal', 'configured_detail': 'Defender P2'})
        self.assertEqual(r.status_code, 302)
        ctl = SecurityControl.objects.get(organization=self.org, area='edr_av')
        self.assertEqual(ctl.configured_by, self.tech)
        self.assertIsNotNone(ctl.configured_at)
        log = AuditLog.objects.filter(object_type='security_control', object_id=ctl.pk).latest('pk')
        self.assertIn('configured_state', log.extra_data['changed'])

    def test_configured_needs_a_source(self):
        r = self.login(self.tech).post(reverse('customer360:security_control_edit', args=[self.org.pk, 'mfa']),
                                       {'requirement': 'required', 'configured_state': 'configured'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(SecurityControl.objects.filter(organization=self.org).exists())

    def test_verify_compliance_stamps_verifier_and_needs_evidence(self):
        url = reverse('customer360:security_control_verify', args=[self.org.pk, 'mfa'])
        c = self.login(self.tech)
        self.assertEqual(c.post(url, {'verification_result': 'compliant', 'verification_valid_days': 365}).status_code,
                         200)  # no evidence
        r = c.post(url, {'verification_result': 'compliant', 'verification_valid_days': 365,
                         'evidence_document': self.doc.pk})
        self.assertEqual(r.status_code, 302)
        ctl = SecurityControl.objects.get(organization=self.org, area='mfa')
        self.assertEqual((ctl.verified_by, ctl.evidence_document), (self.tech, self.doc))
        self.assertEqual(posture_for(ctl, [])[0], 'verified_compliant')
        # Withdrawing clears who / when.
        c.post(url, {'verification_result': 'unverified', 'verification_valid_days': 365})
        ctl.refresh_from_db()
        self.assertIsNone(ctl.verified_at)
        self.assertNotEqual(posture_for(ctl, [])[0], 'verified_compliant')

    def test_evidence_document_of_another_customer_refused(self):
        url = reverse('customer360:security_control_verify', args=[self.org.pk, 'mfa'])
        r = self.login(self.tech).post(url, {'verification_result': 'compliant', 'verification_valid_days': 365,
                                             'evidence_document': self.other_doc.pk})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(SecurityControl.objects.filter(organization=self.org).exists())

    def test_record_verification_through_register_verifiable(self):
        from customer360.verification import verification_for
        ctl = self.control()
        r = self.login(self.tech).post(reverse('customer360:verify', args=['customer360.securitycontrol', ctl.pk]),
                                       {'action': 'verify', 'source': 'manual'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(verification_for(ctl).is_verified)
        # Record verification (the documentation is accurate) is not compliance.
        self.assertEqual(posture_for(ctl, [])[0], 'unknown')
        self.assertEqual(self.login(self.viewer).post(
            reverse('customer360:verify', args=['customer360.securitycontrol', ctl.pk]),
            {'action': 'verify', 'source': 'manual'}).status_code, 403)


class ExceptionTests(_Base):

    def make(self, expires_in, **kw):
        today = timezone.localdate()
        return SecurityException.objects.create(organization=self.org, area='mfa', title='Kiosk', reason='Shared PC',
                                                approver_name='CFO', approved_on=today - timedelta(days=10),
                                                expires_on=today + timedelta(days=expires_in), **kw)

    def test_status_follows_expiry(self):
        self.assertEqual(self.make(90).status(), 'active')
        self.assertEqual(self.make(10).status(), 'expiring')
        self.assertEqual(self.make(-1).status(), 'expired')
        self.assertEqual(self.make(90, revoked_at=timezone.now()).status(), 'revoked')

    def test_only_unexpired_exceptions_show_on_the_control(self):
        active, expired = self.make(90), self.make(-1)
        row = [r for r in profile_rows(self.org, with_observations=False) if r.area == 'mfa'][0]
        self.assertEqual(row.exceptions, [active])
        self.assertFalse(row.is_compliant)  # an exception never makes a control compliant
        self.assertNotIn(expired, row.exceptions)

    def test_create_rejects_past_expiry_and_needs_approver(self):
        url = reverse('customer360:security_exception_create', args=[self.org.pk])
        today = timezone.localdate()
        base = {'area': 'mfa', 'title': 'Kiosk', 'reason': 'Shared PC', 'approved_on': today - timedelta(days=5)}
        c = self.login(self.tech)
        self.assertEqual(c.post(url, {**base, 'approver_name': 'CFO',
                                      'expires_on': today - timedelta(days=1)}).status_code, 200)
        self.assertEqual(c.post(url, {**base, 'expires_on': today + timedelta(days=30)}).status_code, 200)
        self.assertEqual(c.post(url, {**base, 'approver_contact': self.other_contact.pk,
                                      'expires_on': today + timedelta(days=30)}).status_code, 200)
        r = c.post(url, {**base, 'approver_contact': self.contact.pk, 'expires_on': today + timedelta(days=30)})
        self.assertEqual(r.status_code, 302)
        exc = SecurityException.objects.get(organization=self.org)
        self.assertEqual(exc.approver, 'Ann Owner')
        self.assertTrue(AuditLog.objects.filter(object_type='security_exception', object_id=exc.pk).exists())
        r = c.post(reverse('customer360:security_exception_revoke', args=[self.org.pk, exc.pk]), {'reason': 'Fixed'})
        exc.refresh_from_db()
        self.assertEqual((exc.status(), exc.revoke_reason), ('revoked', 'Fixed'))

    def test_assessment_history(self):
        url = reverse('customer360:security_assessment_create', args=[self.org.pk])
        r = self.login(self.tech).post(url, {'assessed_on': timezone.localdate(), 'kind': 'penetration_test',
                                             'assessor': 'Red Team Ltd', 'summary': 'Two findings',
                                             'document': self.doc.pk})
        self.assertEqual(r.status_code, 302)
        html = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security'
                               ).content.decode()
        self.assertIn('Red Team Ltd', html)
        self.assertIn('Penetration test', html)


# -- 116.18 coverage ----------------------------------------------------------------------------

class CoverageTests(_Base):

    def plan(self, *assets, hours=26, **kw):
        p = BackupPlan.objects.create(organization=self.org, name='Nightly', provider_name='restic',
                                      expected_frequency_hours=hours, **kw)
        p.protected_assets.set(assets)
        return p

    def job(self, asset, success_ago_h=1, status='success', conn=None, org=None):
        conn = conn or BackupConnection.objects.create(organization=self.org, provider='restic', name='r',
                                                       last_poll_at=timezone.now())
        system = ProtectedSystem.objects.create(connection=conn, customer=org or self.org, asset=asset,
                                                name=asset.name, external_id=f'sys-{asset.pk}-{conn.pk}')
        now = timezone.now()
        success = now - timedelta(hours=success_ago_h) if success_ago_h is not None else None
        return BackupJob.objects.create(connection=conn, organization=org or self.org, system=system,
                                        external_id=f'job-{asset.pk}-{conn.pk}', name=f'{asset.name} job',
                                        last_run_at=now - timedelta(hours=min(success_ago_h or 1, 1)),
                                        last_status=status, last_success_at=success)

    def states(self):
        rows, _t = backup_coverage.coverage(self.org)
        return {r.asset.name: r.state for r in rows}

    def test_candidates_are_servers_and_critical_systems(self):
        replaced = Asset.objects.create(organization=self.org, name='OLD', asset_type='server')
        replaced.replaced_by = self.server
        replaced.save()
        states = self.states()
        self.assertEqual(set(states), {'SRV-1', 'NAS-1'})
        self.assertEqual(states['SRV-1'], 'not_covered')
        # The laptop becomes critical when a critical service depends on it, or a DR plan lists it.
        svc = Service.objects.create(organization=self.org, name='ERP', criticality='critical')
        Relationship.objects.create(organization=self.org, source_type='service', source_id=svc.pk,
                                    target_type='asset', target_id=self.laptop.pk, relation_type='depends')
        self.assertIn('LT-1', self.states())

    def test_plan_without_monitoring_is_covered_by_plan(self):
        self.plan(self.server)
        rows, _t = backup_coverage.coverage(self.org)
        row = [r for r in rows if r.asset == self.server][0]
        self.assertEqual(row.state, 'covered_plan_only')
        self.assertTrue(row.covered)
        self.assertEqual([r.asset for r in backup_coverage.gaps(rows)], [self.nas])

    def test_recent_success_confirms_old_data_is_stale(self):
        self.plan(self.server, self.nas, hours=24)
        self.job(self.server, success_ago_h=2)
        self.job(self.nas, success_ago_h=30)
        states = self.states()
        self.assertEqual(states['SRV-1'], 'covered_monitored')
        self.assertEqual(states['NAS-1'], 'stale')

    def test_failed_and_unplanned_jobs_are_gaps(self):
        self.plan(self.server)
        self.job(self.server, status='failed', success_ago_h=50)
        self.job(self.nas, success_ago_h=1)  # backed up, but no plan
        states = self.states()
        self.assertEqual(states['SRV-1'], 'failed')
        self.assertEqual(states['NAS-1'], 'monitored_no_plan')

    def test_connection_that_stopped_reporting_is_stale(self):
        conn = BackupConnection.objects.create(organization=self.org, provider='pbs', name='pbs',
                                               base_url='https://pbs.example.com:8007',
                                               last_poll_at=timezone.now() - timedelta(hours=6),
                                               last_poll_status='ok')
        self.plan(self.server)
        self.job(self.server, success_ago_h=1, conn=conn)
        self.assertEqual(self.states()['SRV-1'], 'stale')

    def test_other_customers_jobs_do_not_count(self):
        self.plan(self.server)
        # A job mapped to another customer, pointing at this asset, is not this customer's data.
        self.job(self.server, status='failed', org=self.other)
        self.assertEqual(self.states()['SRV-1'], 'covered_plan_only')

    def test_monitoring_switched_off_reads_plans_only(self):
        from core.models import SystemSetting
        self.plan(self.server)
        self.job(self.server, status='failed', success_ago_h=50)
        s = SystemSetting.get_settings()
        s.backup_monitoring_enabled = False
        s.save()
        self.assertEqual(self.states()['SRV-1'], 'covered_plan_only')


# -- 116.18 pages -------------------------------------------------------------------------------------

class BackupPageTests(_Base):

    def section(self, user):
        r = self.login(user).get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=backup')
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_plan_create_audit_and_cross_customer_assets_refused(self):
        url = reverse('customer360:backup_plan_create', args=[self.org.pk])
        data = {'name': 'Nightly', 'provider_name': 'restic', 'expected_frequency_hours': 26,
                'offsite': 'unknown', 'immutable': 'true', 'encrypted': 'unknown', 'replication': 'unknown',
                'is_active': 'on'}
        c = self.login(self.tech)
        self.assertEqual(c.post(url, {**data, 'protected_assets': [self.other_server.pk]}).status_code, 200)
        r = c.post(url, {**data, 'protected_assets': [self.server.pk]})
        self.assertEqual(r.status_code, 302)
        plan = BackupPlan.objects.get(organization=self.org)
        self.assertEqual(list(plan.protected_assets.all()), [self.server])
        self.assertIsNone(plan.offsite)
        self.assertTrue(plan.immutable)
        self.assertTrue(AuditLog.objects.filter(object_type='backup_plan', object_id=plan.pk).exists())
        html = self.section(self.tech)
        self.assertIn('Offsite: unknown', html)
        self.assertIn('data-coverage="not_covered" data-asset="%d"' % self.nas.pk, html)

    def test_dr_plan_with_recovery_objectives(self):
        c = self.login(self.tech)
        r = c.post(reverse('customer360:dr_plan_create', args=[self.org.pk]),
                   {'name': 'DR', 'dr_location': 'Azure West', 'bcp_document': self.doc.pk,
                    'emergency_contacts': [self.contact.pk], 'is_active': 'on'})
        self.assertEqual(r.status_code, 302)
        plan = DisasterRecoveryPlan.objects.get(organization=self.org)
        add = reverse('customer360:dr_objective_add', args=[self.org.pk, plan.pk])
        self.assertEqual(c.post(add, {'asset': self.other_server.pk, 'recovery_order': 1}).status_code, 200)
        r = c.post(add, {'asset': self.laptop.pk, 'recovery_order': 1, 'rto_minutes': 240, 'rpo_minutes': 60})
        self.assertEqual(r.status_code, 302)
        obj = RecoveryObjective.objects.get(plan=plan)
        self.assertEqual((obj.rto_minutes, obj.rpo_minutes), (240, 60))
        # The DR-listed laptop now counts as a critical system for coverage.
        self.assertIn(self.laptop, [r.asset for r in backup_coverage.coverage(self.org)[0]])
        html = self.section(self.tech)
        self.assertIn('240 min', html)
        self.assertIn('Ann Owner', html)
        r = c.post(reverse('customer360:dr_objective_delete', args=[self.org.pk, obj.pk]))
        self.assertFalse(RecoveryObjective.objects.filter(pk=obj.pk).exists())
        self.assertTrue(AuditLog.objects.filter(object_type='recovery_objective', action='delete').exists())

    def test_restore_test_history(self):
        plan = BackupPlan.objects.create(organization=self.org, name='Nightly', provider_name='restic')
        url = reverse('customer360:restore_test_add', args=[self.org.pk])
        c = self.login(self.tech)
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.assertEqual(c.post(url, {'asset': self.server.pk, 'tested_on': tomorrow, 'result': 'passed'}
                                ).status_code, 200)
        r = c.post(url, {'asset': self.server.pk, 'backup_plan': plan.pk, 'tested_on': timezone.localdate(),
                         'result': 'failed', 'duration_minutes': 45, 'notes': 'Volume would not mount',
                         'evidence_document': self.doc.pk})
        self.assertEqual(r.status_code, 302)
        test = RestoreTest.objects.get(organization=self.org)
        self.assertEqual((test.result, test.verified_by, test.system_name), ('failed', self.tech, 'SRV-1'))
        detail = RestoreTestDetail.objects.get(restore_test=test)
        self.assertEqual((detail.duration_minutes, detail.asset, detail.backup_plan), (45, self.server, plan))
        self.assertTrue(AuditLog.objects.filter(object_type='restore_test', object_id=test.pk).exists())
        # A test recorded on the backup monitoring pages (no Customer 360 details) is in the same history.
        RestoreTest.objects.create(organization=self.org, system_name='FILES', tested_on=timezone.localdate(),
                                   result='passed', verified_by_name='Bob')
        RestoreTest.objects.create(organization=self.other, system_name='THEIRS', tested_on=timezone.localdate(),
                                   result='passed')
        html = self.section(self.viewer)
        self.assertIn('45 min', html)
        self.assertIn('Volume would not mount', html)
        self.assertIn('FILES', html)
        self.assertNotIn('THEIRS', html)

    def test_restore_test_asset_of_other_customer_refused(self):
        r = self.login(self.tech).post(reverse('customer360:restore_test_add', args=[self.org.pk]),
                                       {'asset': self.other_server.pk, 'tested_on': timezone.localdate(),
                                        'result': 'passed'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(RestoreTest.objects.exists())


# -- access -------------------------------------------------------------------------------------------

class AccessTests(_Base):

    def urls(self, org):
        exc = SecurityException.objects.create(organization=org, area='mfa', title='x', reason='y',
                                               approver_name='z', approved_on=timezone.localdate(),
                                               expires_on=timezone.localdate() + timedelta(days=9))
        plan = BackupPlan.objects.create(organization=org, name='P', provider_name='x')
        dr = DisasterRecoveryPlan.objects.create(organization=org, name='DR')
        asset = Asset.objects.filter(organization=org).first()
        obj = RecoveryObjective.objects.create(plan=dr, asset=asset)
        get = [reverse('customer360:security_control_edit', args=[org.pk, 'mfa']),
               reverse('customer360:security_control_verify', args=[org.pk, 'mfa']),
               reverse('customer360:security_exception_create', args=[org.pk]),
               reverse('customer360:security_assessment_create', args=[org.pk]),
               reverse('customer360:backup_plan_create', args=[org.pk]),
               reverse('customer360:backup_plan_edit', args=[org.pk, plan.pk]),
               reverse('customer360:dr_plan_create', args=[org.pk]),
               reverse('customer360:dr_plan_edit', args=[org.pk, dr.pk]),
               reverse('customer360:dr_objective_add', args=[org.pk, dr.pk]),
               reverse('customer360:restore_test_add', args=[org.pk])]
        post = [reverse('customer360:security_exception_revoke', args=[org.pk, exc.pk]),
                reverse('customer360:dr_objective_delete', args=[org.pk, obj.pk])]
        return get, post

    def test_other_customer_gets_404(self):
        get, post = self.urls(self.other)
        c = self.login(self.tech)
        for url in get:
            self.assertEqual(c.get(url).status_code, 404, url)
        for url in post:
            self.assertEqual(c.post(url).status_code, 404, url)
        self.assertTrue(RecoveryObjective.objects.filter(plan__organization=self.other).exists())

    def test_record_of_other_customer_under_own_customer_url_gets_404(self):
        plan = BackupPlan.objects.create(organization=self.other, name='P', provider_name='x')
        self.assertEqual(self.login(self.tech).get(
            reverse('customer360:backup_plan_edit', args=[self.org.pk, plan.pk])).status_code, 404)

    def test_customer_user_gets_404_and_no_sections(self):
        customer = User.objects.create_user('c360sb-portal', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.ADMIN, is_active=True)
        get, post = self.urls(self.org)
        c = self.login(customer)
        for url in get:
            self.assertEqual(c.get(url).status_code, 404, url)
        for url in post:
            self.assertEqual(c.post(url).status_code, 404, url)

    def test_viewer_reads_but_may_not_change(self):
        get, post = self.urls(self.org)
        c = self.login(self.viewer)
        for url in get:
            self.assertEqual(c.get(url).status_code, 403, url)
        for url in post:
            self.assertEqual(c.post(url).status_code, 403, url)
        base = reverse('accounts:organization_detail', args=[self.org.pk])
        # A read-only user sees the Security section only once the customer has records.
        self.assertNotIn('data-key="security"', c.get(base).content.decode())
        SecurityControl.objects.create(organization=self.org, area='mfa')
        for tab in ('security', 'backup'):
            html = c.get(base + f'?tab={tab}').content.decode()
            self.assertIn(f'cw-pane-{tab}', html)
            self.assertEqual(check_html(html), [], tab)

    def test_missing_section_flags_hide_the_sections(self):
        nosec = _tech('c360sb-nosec', self.org, assets_view=True, assets_edit=True, security_alerts_view=False,
                      view_backup_status=False)
        SecurityControl.objects.create(organization=self.org, area='mfa')
        BackupPlan.objects.create(organization=self.org, name='P', provider_name='x')
        c = self.login(nosec)
        self.assertEqual(c.get(reverse('customer360:security_control_edit', args=[self.org.pk, 'mfa'])).status_code,
                         404)
        self.assertEqual(c.get(reverse('customer360:backup_plan_create', args=[self.org.pk])).status_code, 404)
        html = c.get(reverse('accounts:organization_detail', args=[self.org.pk])).content.decode()
        self.assertNotIn('data-key="security"', html)
        self.assertNotIn('data-key="backup"', html)

    def test_unknown_area_404(self):
        self.assertEqual(self.login(self.tech).get(
            reverse('customer360:security_control_edit', args=[self.org.pk, 'nope'])).status_code, 404)


# -- a11y --------------------------------------------------------------------------------------------

class A11yTests(_Base):

    def test_forms_and_sections_have_labelled_controls(self):
        plan = BackupPlan.objects.create(organization=self.org, name='P', provider_name='x')
        plan.protected_assets.add(self.server)
        dr = DisasterRecoveryPlan.objects.create(organization=self.org, name='DR')
        RecoveryObjective.objects.create(plan=dr, asset=self.server, rto_minutes=60)
        SecurityException.objects.create(organization=self.org, area='mfa', title='x', reason='y', approver_name='z',
                                         approved_on=timezone.localdate(),
                                         expires_on=timezone.localdate() + timedelta(days=9))
        SecurityControl.objects.create(organization=self.org, area='mfa', configured_state='configured',
                                       configured_source='msp_documentation')
        c = self.login(self.tech)
        urls = [reverse('customer360:security_control_edit', args=[self.org.pk, 'mfa']),
                reverse('customer360:security_control_verify', args=[self.org.pk, 'mfa']),
                reverse('customer360:security_exception_create', args=[self.org.pk]),
                reverse('customer360:security_assessment_create', args=[self.org.pk]),
                reverse('customer360:backup_plan_edit', args=[self.org.pk, plan.pk]),
                reverse('customer360:dr_plan_edit', args=[self.org.pk, dr.pk]),
                reverse('customer360:dr_objective_add', args=[self.org.pk, dr.pk]),
                reverse('customer360:restore_test_add', args=[self.org.pk]),
                reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security',
                reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=backup']
        for url in urls:
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)
