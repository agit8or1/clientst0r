"""151.12 (WP-08): approvals bound to credential, customer, user, channel and
action; two-person approval; no self-approval; time-limited grants;
checkout; break-glass policy; expiry sweep; access review; offboarding.

Real Django test client against the real database engine; synthetic
customers, users and credentials. The concurrency test runs real threads with
their own connections on a file SQLite database with the production options
(WAL, IMMEDIATE transactions, busy timeout).
"""
import importlib
import os
import shutil
import tempfile
import threading
from datetime import timedelta

from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.db import connections
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CredentialRotationTask, Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization, Tag
from vault import approvals, policy_state
from vault.classification import DEFAULTS, CRITICAL, FACTOR_AVAILABLE, lockout_problems
from vault.models import (Password, PasswordFolder, VaultAccessGrant, VaultApprovalDecision, VaultCheckout,
                          VaultRevealRequest, WebExtensionAuthToken)
from vault.models_security import VaultLockdown, VaultSecurityIncident, VaultSecuritySettings
from vault.tests_extension_gate import TEST_MIDDLEWARE

SECRET = 'wp08-synthetic-secret-151-12'
OTHER_SECRET = 'wp08-other-secret-151-12'
TOTP_SEED = 'JBSWY3DPEHPK3PXP'


def _login(client, user, org=None):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    if org is not None:
        s['current_organization_id'] = org.id
    s.save()


def _approved(password, user, **extra):
    fields = dict(password=password, requester=user, justification='synthetic maintenance window',
                  status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1),
                  approvals_received=1)
    fields.update(extra)
    return VaultRevealRequest.objects.create(**fields)


class _Fixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='WP08 A', slug='wp08-a')
        cls.b = Organization.objects.create(name='WP08 B', slug='wp08-b')
        cls.full = RoleTemplate.objects.create(
            name='wp08 full', vault_view=True, vault_view_password=True, vault_create=True, vault_edit=True,
            vault_delete=True, vault_approve_reveal=True)
        cls.tech = User.objects.create_user('wp08-tech', password='pw', email='tech@example.invalid')
        cls.tech2 = User.objects.create_user('wp08-tech2', password='pw')
        cls.appr1 = User.objects.create_user('wp08-appr1', password='pw')
        cls.appr2 = User.objects.create_user('wp08-appr2', password='pw')
        for u in (cls.tech, cls.tech2):
            Membership.objects.create(user=u, organization=cls.a, role=Role.ADMIN, role_template=cls.full)
            Membership.objects.create(user=u, organization=cls.b, role=Role.ADMIN, role_template=cls.full)
        for u in (cls.appr1, cls.appr2):
            Membership.objects.create(user=u, organization=cls.a, role=Role.OWNER, role_template=cls.full,
                                      is_org_admin=True)
        cls.root = User.objects.create_superuser('wp08-root', 'root@example.invalid', 'pw')

        cls.gated = Password(organization=cls.a, title='WP08 gated', requires_reveal_approval=True)
        cls.gated.set_password(SECRET)
        cls.gated.set_otp_secret(TOTP_SEED)
        cls.gated.save()
        cls.gated2 = Password(organization=cls.a, title='WP08 gated two', requires_reveal_approval=True)
        cls.gated2.set_password(OTHER_SECRET)
        cls.gated2.save()
        cls.plain = Password(organization=cls.a, title='WP08 plain')
        cls.plain.set_password(SECRET)
        cls.plain.save()
        cls.critical = Password(organization=cls.a, title='WP08 critical', classification='critical')
        cls.critical.set_password(SECRET)
        cls.critical.save()

    def setUp(self):
        cache.clear()
        policy_state.clear_snapshot_cache()
        self.c = Client()

    def tearDown(self):
        policy_state.clear_snapshot_cache()

    def reveal(self, user, password, org=None, field=None):
        _login(self.c, user, org or self.a)
        url = reverse('vault:password_reveal', args=[password.pk])
        return self.c.post(url + (f'?field={field}' if field else ''))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class BindingTests(_Fixtures):
    def test_approval_is_used_once_for_its_own_credential_user_and_customer(self):
        approval = _approved(self.gated, self.tech)
        self.assertEqual(approval.organization_id, self.a.pk)  # bound at creation
        self.assertEqual(self.reveal(self.tech, self.gated2).status_code, 403)  # other credential
        self.assertEqual(self.reveal(self.tech2, self.gated).status_code, 403)  # other user
        first = self.reveal(self.tech, self.gated)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()['password'], SECRET)
        approval.refresh_from_db()
        self.assertIsNotNone(approval.revealed_at)
        self.assertEqual(approval.consumed_channel, 'web')
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)  # single use

    def test_approval_does_not_follow_an_entry_to_another_customer(self):
        approval = _approved(self.gated, self.tech)
        Password.objects.filter(pk=self.gated.pk).update(organization=self.b)
        moved = Password.objects.get(pk=self.gated.pk)
        self.assertIsNone(approvals.find_usable(moved, self.tech, channel='web', action='reveal_password',
                                                policy=approvals.policy_for(moved)))
        self.assertFalse(approvals.claim(moved, self.tech, channel='web', action='reveal_password',
                                         policy=approvals.policy_for(moved)))
        approval.refresh_from_db()
        self.assertIsNone(approval.revealed_at)

    def test_channel_and_action_binding(self):
        _approved(self.gated, self.tech, channel='mobile', action='reveal_password')
        policy = approvals.policy_for(self.gated)
        self.assertIsNone(approvals.find_usable(self.gated, self.tech, channel='web', action='reveal_password',
                                                policy=policy))
        self.assertIsNone(approvals.find_usable(self.gated, self.tech, channel='mobile', action='totp_code',
                                                policy=policy))
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)  # web refused
        self.assertIsNotNone(approvals.claim(self.gated, self.tech, channel='mobile', action='reveal_password',
                                             policy=policy))

    def test_license_key_reveal_needs_an_approval_for_that_action(self):
        Password.objects.filter(pk=self.gated.pk).update(license_key='')
        _approved(self.gated, self.tech, action='reveal_license_key')
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)

    def test_request_view_binds_the_requested_channel_and_action(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_request_reveal', args=[self.gated.pk]),
                           {'justification': 'rotate the switch tonight', 'channel': 'mobile',
                            'action': 'totp_code'})
        self.assertEqual(resp.status_code, 200, resp.content)
        req = VaultRevealRequest.objects.get(pk=resp.json()['request_id'])
        self.assertEqual((req.organization_id, req.channel, req.action, req.grant_type, req.approvals_required),
                         (self.a.pk, 'mobile', 'totp_code', 'single_use', 1))
        bad = self.c.post(reverse('vault:password_request_reveal', args=[self.gated.pk]),
                          {'justification': 'x' * 20, 'channel': 'telnet'})
        self.assertEqual(bad.status_code, 400)

    def test_totp_codes_spend_a_single_use_approval(self):
        _approved(self.gated, self.tech, action='totp_code')
        _login(self.c, self.tech, self.a)
        url = reverse('vault:generate_otp', args=[self.gated.pk])
        self.assertEqual(self.c.get(url).status_code, 200)
        self.assertEqual(self.c.get(url).status_code, 403)  # G-02: no unlimited codes

    def test_window_approval_covers_codes_until_it_ends(self):
        window = _approved(self.gated, self.tech, action='totp_code', grant_type='window',
                           window_ends=timezone.now() + timedelta(minutes=30))
        _login(self.c, self.tech, self.a)
        url = reverse('vault:generate_otp', args=[self.gated.pk])
        self.assertEqual([self.c.get(url).status_code for _ in range(3)], [200, 200, 200])
        VaultRevealRequest.objects.filter(pk=window.pk).update(window_ends=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.c.get(url).status_code, 403)  # refused at once, before any sweep

    def test_approval_without_an_end_is_never_usable(self):
        _approved(self.gated, self.tech, expires_at=None)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class TwoPersonApprovalTests(_Fixtures):
    def _request(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_request_reveal', args=[self.critical.pk]),
                           {'justification': 'domain admin password needed for recovery',
                            'channel': 'web', 'action': 'reveal_password'})
        self.assertEqual(resp.status_code, 200, resp.content)
        return VaultRevealRequest.objects.get(pk=resp.json()['request_id'])

    def _decide(self, user, req, decision='approve'):
        _login(self.c, user, self.a)
        return self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]), {'decision': decision})

    def test_critical_needs_two_distinct_approvers_other_than_the_requester(self):
        req = self._request()
        self.assertEqual(req.approvals_required, 2)
        self.assertEqual(self._decide(self.tech, req).status_code, 403)  # requester
        first = self._decide(self.appr1, req)
        self.assertEqual(first.status_code, 200, first.content)
        req.refresh_from_db()
        self.assertEqual((req.status, req.approvals_received), ('pending', 1))
        self.assertEqual(self._decide(self.appr1, req).status_code, 400)  # same person twice
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')
        self.assertEqual(self._decide(self.appr2, req).status_code, 200)
        req.refresh_from_db()
        self.assertEqual((req.status, req.approvals_received), ('approved', 2))
        self.assertEqual(VaultApprovalDecision.objects.filter(request=req).count(), 2)
        policy = approvals.policy_for(self.critical)
        self.assertIsNotNone(approvals.find_usable(self.critical, self.tech, channel='web',
                                                   action='reveal_password', policy=policy))

    def test_one_approver_does_not_satisfy_a_two_person_policy(self):
        _approved(self.critical, self.tech, approvals_required=1)
        policy = approvals.policy_for(self.critical)
        self.assertIsNone(approvals.find_usable(self.critical, self.tech, channel='web', action='reveal_password',
                                                policy=policy))
        self.assertIsNone(approvals.claim(self.critical, self.tech, channel='web', action='reveal_password',
                                          policy=policy))

    def test_critical_refuses_any_channel_windows_and_checkouts(self):
        _login(self.c, self.tech, self.a)
        url = reverse('vault:password_request_reveal', args=[self.critical.pk])
        for data in ({'channel': 'any'}, {'action': 'any'}, {'grant_type': 'window'}):
            with self.subTest(data=data):
                resp = self.c.post(url, {'justification': 'domain admin password needed', **data})
                self.assertEqual(resp.status_code, 400)
        self.assertFalse(VaultRevealRequest.objects.exists())

    def test_one_deny_ends_the_request(self):
        req = self._request()
        self.assertEqual(self._decide(self.appr1, req, 'deny').status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, 'denied')
        self.assertEqual(self._decide(self.appr2, req).status_code, 400)

    def test_two_person_factor_is_available_and_checks_approvers(self):
        self.assertTrue(FACTOR_AVAILABLE['two_person_approval'])
        self.assertTrue(FACTOR_AVAILABLE['policy_approval'])
        lonely = Organization.objects.create(name='WP08 lonely', slug='wp08-lonely')
        Membership.objects.create(user=self.tech, organization=lonely, role=Role.ADMIN, role_template=self.full)
        User.objects.filter(is_superuser=True).update(is_active=False)
        problems = lockout_problems(DEFAULTS[CRITICAL], None, lonely.pk)
        self.assertTrue(any('approval from 2 people' in p for p in problems), problems)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class SelfApprovalTests(_Fixtures):
    def test_superuser_cannot_approve_own_request(self):
        req = VaultRevealRequest.objects.create(password=self.gated, requester=self.root,
                                                justification='superuser needs it now')
        _login(self.c, self.root)
        resp = self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertEqual(resp.status_code, 403)
        req.refresh_from_db()
        self.assertEqual(req.status, 'pending')
        self.assertFalse(VaultApprovalDecision.objects.exists())

    def test_single_admin_fallback_needs_the_delay_and_notifies(self):
        VaultSecuritySettings.objects.update_or_create(pk=1, defaults={'single_admin_mode': True})
        policy_state.clear_snapshot_cache()
        req = VaultRevealRequest.objects.create(password=self.critical, requester=self.root,
                                                justification='only admin, rotating the domain admin',
                                                approvals_required=1)
        _login(self.c, self.root)
        url = reverse('vault:reveal_request_decide', args=[req.pk])
        early = self.c.post(url, {'decision': 'approve'})
        self.assertEqual(early.status_code, 403)
        self.assertEqual(early.json()['code'], 'self_approval_delay')
        VaultRevealRequest.objects.filter(pk=req.pk).update(requested_at=timezone.now() - timedelta(minutes=16))
        with self.captureOnCommitCallbacks(execute=True):
            later = self.c.post(url, {'decision': 'approve'})
        self.assertEqual(later.status_code, 200, later.content)
        req.refresh_from_db()
        self.assertEqual(req.status, 'approved')
        self.assertTrue(VaultApprovalDecision.objects.get(request=req).self_approval)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Self-approved', mail.outbox[0].subject)
        self.assertNotIn(SECRET, mail.outbox[0].body)

    def test_without_single_admin_mode_the_delay_does_not_help(self):
        req = VaultRevealRequest.objects.create(password=self.gated, requester=self.root,
                                                justification='superuser needs it now')
        VaultRevealRequest.objects.filter(pk=req.pk).update(requested_at=timezone.now() - timedelta(hours=2))
        _login(self.c, self.root)
        resp = self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertEqual(resp.status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class GrantAndCheckoutTests(_Fixtures):
    def test_grant_covers_reveals_until_it_ends_and_the_sweep_records_it(self):
        _login(self.c, self.appr1, self.a)
        resp = self.c.post(reverse('vault:password_grant_create', args=[self.gated.pk]),
                           {'user_id': self.tech.pk, 'hours': '4', 'channels': ['web'],
                            'reason': 'on call this week for the core switch'})
        self.assertEqual(resp.status_code, 302)
        grant = VaultAccessGrant.objects.get(password=self.gated, user=self.tech)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)  # not spent
        self.assertEqual(self.reveal(self.tech2, self.gated).status_code, 403)  # only the grantee
        VaultAccessGrant.objects.filter(pk=grant.pk).update(ends=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)  # refused at once
        result = approvals.sweep()
        self.assertEqual(result['grants_expired'], 1)
        grant.refresh_from_db()
        self.assertEqual(grant.revoke_reason, 'expired')

    def test_grant_refused_to_self_for_critical_and_without_approver_rights(self):
        _login(self.c, self.appr1, self.a)
        self.c.post(reverse('vault:password_grant_create', args=[self.gated.pk]),
                    {'user_id': self.appr1.pk, 'hours': '4', 'channels': ['web'], 'reason': 'myself for a while'})
        self.c.post(reverse('vault:password_grant_create', args=[self.critical.pk]),
                    {'user_id': self.tech.pk, 'hours': '4', 'channels': ['web'], 'reason': 'standing access please'})
        _login(self.c, self.tech, self.a)  # a technician without approver rights here? (vault_approve_reveal)
        self.c.post(reverse('vault:password_grant_create', args=[self.gated.pk]),
                    {'user_id': self.tech2.pk, 'hours': '4', 'channels': ['web'], 'reason': 'peer grant attempt'})
        self.assertFalse(VaultAccessGrant.objects.exists())

    def test_checkout_is_exclusive_and_checkin_queues_rotation(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_checkout', args=[self.plain.pk]),
                           {'hours': '4', 'reason': 'firewall migration tonight', 'rotate_on_checkin': '1'})
        self.assertEqual(resp.status_code, 302)
        checkout = VaultCheckout.objects.get(password=self.plain)
        self.assertEqual(self.reveal(self.tech, self.plain).status_code, 200)
        other = self.reveal(self.tech2, self.plain)
        self.assertEqual(other.status_code, 409)
        self.assertEqual(other.json()['code'], 'checked_out')
        self.assertNotIn(SECRET.encode(), other.content)
        _login(self.c, self.tech2, self.a)
        self.c.post(reverse('vault:password_checkout', args=[self.plain.pk]),
                    {'hours': '4', 'reason': 'second holder attempt'})
        self.assertEqual(VaultCheckout.objects.filter(checked_in_at__isnull=True).count(), 1)
        _login(self.c, self.tech, self.a)
        self.c.post(reverse('vault:checkout_checkin', args=[checkout.pk]))
        checkout.refresh_from_db()
        self.assertIsNotNone(checkout.checked_in_at)
        self.assertTrue(CredentialRotationTask.objects.filter(password=self.plain, status='open').exists())
        self.assertEqual(self.reveal(self.tech2, self.plain).status_code, 200)

    def test_gated_checkout_needs_an_approved_checkout_request(self):
        _login(self.c, self.tech, self.a)
        url = reverse('vault:password_checkout', args=[self.gated.pk])
        self.c.post(url, {'hours': '4', 'reason': 'maintenance window tonight'})
        self.assertFalse(VaultCheckout.objects.exists())
        approval = _approved(self.gated, self.tech, grant_type='checkout', channel='any', action='any',
                             window_ends=timezone.now() + timedelta(hours=1))
        self.c.post(url, {'hours': '4', 'reason': 'maintenance window tonight'})
        checkout = VaultCheckout.objects.get()
        self.assertEqual(checkout.approval_id, approval.pk)
        self.assertLessEqual(checkout.due_at, approval.window_ends)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)

    def test_sweep_closes_overdue_checkouts_and_expires_requests(self):
        checkout = VaultCheckout.objects.create(password=self.plain, organization=self.a, user=self.tech,
                                                reason='synthetic', channels=['web'],
                                                due_at=timezone.now() - timedelta(minutes=1))
        old = VaultRevealRequest.objects.create(password=self.gated, requester=self.tech, justification='old one')
        VaultRevealRequest.objects.filter(pk=old.pk).update(requested_at=timezone.now() - timedelta(days=2))
        stale = _approved(self.gated2, self.tech, expires_at=timezone.now() - timedelta(minutes=1))
        result = approvals.sweep()
        self.assertEqual((result['checkouts_closed'], result['requests_expired'], result['approvals_expired']),
                         (1, 1, 1))
        checkout.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual(checkout.close_reason, 'expired')
        self.assertEqual(stale.status, 'expired')
        self.assertTrue(CredentialRotationTask.objects.filter(password=self.plain).exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class BreakGlassTests(_Fixtures):
    def test_break_glass_binds_web_and_opens_an_incident(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_break_glass', args=[self.gated.pk]),
                           {'justification': 'production outage, the approvers are unreachable now'})
        self.assertEqual(resp.status_code, 200, resp.content)
        req = VaultRevealRequest.objects.get(pk=resp.json()['request_id'])
        self.assertEqual((req.is_break_glass, req.channel, req.action, req.status), (True, 'web', 'reveal_password',
                                                                                     'approved'))
        incident = VaultSecurityIncident.objects.get(dedupe_key=f'break_glass:{req.pk}')
        self.assertEqual(incident.severity, 'critical')
        self.assertNotIn(SECRET, incident.summary)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)

    def test_break_glass_refused_for_critical_by_default_and_during_lockdown(self):
        _login(self.c, self.tech, self.a)
        resp = self.c.post(reverse('vault:password_break_glass', args=[self.critical.pk]),
                           {'justification': 'production outage, the approvers are unreachable now'})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'break_glass_not_allowed')
        VaultLockdown.objects.create(scope='install', reason='incident')
        resp = self.c.post(reverse('vault:password_break_glass', args=[self.gated.pk]),
                           {'justification': 'production outage, the approvers are unreachable now'})
        self.assertEqual(resp.status_code, 423)
        self.assertFalse(VaultRevealRequest.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class OffboardingAndReviewTests(_Fixtures):
    def test_offboarding_report_lists_disclosures_and_revokes_everything(self):
        self.assertEqual(self.reveal(self.tech, self.plain).status_code, 200)
        _approved(self.gated, self.tech)
        VaultAccessGrant.objects.create(password=self.gated, organization=self.a, user=self.tech,
                                        granted_by=self.appr1, ends=timezone.now() + timedelta(hours=4),
                                        channels=['web'], reason='synthetic grant')
        WebExtensionAuthToken.objects.create(user=self.tech, token_hash='h' * 64, token_prefix='wp08',
                                             expires_at=timezone.now() + timedelta(days=1))
        _login(self.c, self.root)
        url = reverse('vault:offboarding_report', args=[self.tech.pk])
        page = self.c.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'WP08 plain')
        self.assertNotIn(SECRET.encode(), page.content)
        refused = self.c.post(url, {'confirm_text': 'wrong', 'confirm_password': 'pw'})
        self.assertEqual(refused.status_code, 302)
        self.assertTrue(VaultAccessGrant.objects.filter(revoked_at__isnull=True).exists())
        self.c.post(url, {'confirm_text': self.tech.username, 'confirm_password': 'pw'})
        self.assertFalse(VaultAccessGrant.objects.filter(revoked_at__isnull=True).exists())
        self.assertFalse(VaultRevealRequest.objects.filter(status='approved').exists())
        self.assertFalse(WebExtensionAuthToken.objects.filter(user=self.tech, revoked_at__isnull=True).exists())
        self.assertTrue(CredentialRotationTask.objects.filter(password=self.plain, status='open').exists())
        self.assertTrue(AuditLog.objects.filter(action='vault_offboarding', object_id=self.tech.pk).exists())
        for row in AuditLog.objects.all():
            self.assertNotIn(SECRET, str(row.extra_data) + row.description)

    def test_offboarding_needs_install_wide_security_admin(self):
        _login(self.c, self.appr1, self.a)
        self.assertEqual(self.c.get(reverse('vault:offboarding_report', args=[self.tech.pk])).status_code, 403)

    def test_access_review_lists_revealers_and_revokes_at_one_customer(self):
        _approved(self.gated, self.tech)
        _login(self.c, self.root)
        url = reverse('vault:access_review')
        page = self.c.get(url, {'org': self.a.pk})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'wp08-tech')
        self.c.post(url, {'org': self.a.pk, 'user_id': self.tech.pk, 'action': 'revoke', 'confirm_password': 'pw'})
        self.assertFalse(VaultRevealRequest.objects.filter(status='approved').exists())
        self.c.post(url, {'org': self.a.pk, 'user_id': self.tech.pk, 'action': 'confirm', 'confirm_password': 'pw'})
        self.assertTrue(AuditLog.objects.filter(action='vault_access_review_confirmed').exists())

    def test_phase_111_offboarding_also_ends_vault_approvals_and_grants(self):
        from accounts import offboarding
        from psa.tests._base import _make_msp_tech
        staff = User.objects.create_user('wp08-staff-leaver', password='pw')
        _make_msp_tech(staff)
        Membership.objects.create(user=staff, organization=self.a, role=Role.ADMIN, role_template=self.full)
        _approved(self.gated, staff)
        VaultAccessGrant.objects.create(password=self.gated, organization=self.a, user=staff, granted_by=self.appr1,
                                        ends=timezone.now() + timedelta(hours=4), channels=['web'], reason='x' * 12)
        rec = offboarding.offboard(self.root, staff)
        self.assertEqual(rec.summary['vault_approvals_cancelled'], 1)
        self.assertEqual(rec.summary['vault_grants_revoked'], 1)

    def test_pages_render(self):
        _login(self.c, self.tech, self.a)
        self.assertEqual(self.c.get(reverse('vault:access_overview')).status_code, 200)
        detail = self.c.get(reverse('vault:password_detail', args=[self.gated.pk]))
        self.assertContains(detail, 'Request approval')
        self.assertNotIn(SECRET.encode(), detail.content)
        _login(self.c, self.root)
        self.assertEqual(self.c.get(reverse('vault:offboarding_index')).status_code, 200)
        self.assertEqual(self.c.get(reverse('vault:reveal_request_list')).status_code, 200)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class LegacyBindingMigrationTests(_Fixtures):
    def test_existing_requests_are_bound_conservatively(self):
        old = _approved(self.gated, self.tech, decided_at=timezone.now() - timedelta(minutes=10))
        endless = _approved(self.gated2, self.tech, decided_at=timezone.now() - timedelta(days=3))
        VaultRevealRequest.objects.filter(pk=old.pk).update(organization=None, channel='web',
                                                            action='reveal_password', approvals_received=0)
        VaultRevealRequest.objects.filter(pk=endless.pk).update(organization=None, expires_at=None)
        module = importlib.import_module('vault.migrations.0028_approvals')
        module.bind_existing(django_apps, None)
        old.refresh_from_db()
        endless.refresh_from_db()
        self.assertEqual((old.organization_id, old.channel, old.action, old.legacy_binding, old.approvals_received),
                         (self.a.pk, 'any', 'any', True, 1))
        self.assertLess(endless.expires_at, timezone.now())  # long past its old default end
        # A legacy approval keeps working for one disclosure on the entry it was for.
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)


ALIAS = 'vault_wp08_file'
FILE_MODELS = (User, Organization, Tag, PasswordFolder, Password, VaultRevealRequest, VaultAccessGrant,
               VaultCheckout)
CONSUMERS = 20


class ConcurrentConsumptionTests(SimpleTestCase):
    """20 threads, separate connections, one approval, file SQLite with the
    production options: exactly one claims it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.mkdtemp(prefix='vault-wp08-')
        options = dict(connections.databases['default'].get('OPTIONS') or {})
        options.setdefault('timeout', 20)
        options['transaction_mode'] = 'IMMEDIATE'
        options['init_command'] = 'PRAGMA journal_mode=WAL;PRAGMA busy_timeout=20000'
        cfg = dict(connections.databases['default'], NAME=os.path.join(cls.tmp, 'claims.sqlite3'),
                   OPTIONS=options, TEST={}, CONN_MAX_AGE=0, ATOMIC_REQUESTS=False)
        connections.databases[ALIAS] = cfg
        cls.databases = frozenset({ALIAS})
        try:
            with connections[ALIAS].schema_editor() as editor:
                for model in FILE_MODELS:
                    editor.create_model(model)
            User.objects.db_manager(ALIAS).bulk_create([User(username='wp08-file-user', password='!')])
            cls.user = User.objects.db_manager(ALIAS).get(username='wp08-file-user')
            Organization.objects.db_manager(ALIAS).bulk_create([Organization(name='WP08 file', slug='wp08-file')])
            cls.org = Organization.objects.db_manager(ALIAS).get(slug='wp08-file')
            Password.objects.db_manager(ALIAS).bulk_create([Password(
                organization=cls.org, title='WP08 file entry', encrypted_password='opaque-not-a-secret',
                requires_reveal_approval=True)])
            cls.password = Password.objects.db_manager(ALIAS).get(title='WP08 file entry')
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            connections[ALIAS].close()
        except Exception:
            pass
        connections.databases.pop(ALIAS, None)
        try:
            delattr(connections._connections, ALIAS)
        except AttributeError:
            pass
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def test_twenty_consumers_claim_one_approval_exactly_once(self):
        VaultRevealRequest.objects.db_manager(ALIAS).bulk_create([VaultRevealRequest(
            password=self.password, requester=self.user, organization=self.org, justification='synthetic',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1),
            approvals_received=1)])
        policy = DEFAULTS['standard']
        from dataclasses import replace
        policy = replace(policy, approval_required=True)
        barrier = threading.Barrier(CONSUMERS)
        results, errors = [None] * CONSUMERS, []

        def run(i):
            try:
                barrier.wait()
                from django.db import transaction
                with transaction.atomic(using=ALIAS):
                    results[i] = approvals.claim(self.password, self.user, channel='web',
                                                 action='reveal_password', policy=policy, using=ALIAS)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connections[ALIAS].close()
        threads = [threading.Thread(target=run, args=(i,)) for i in range(CONSUMERS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(sum(1 for r in results if r is not None), 1)
        row = VaultRevealRequest.objects.using(ALIAS).get()
        self.assertIsNotNone(row.revealed_at)
