"""Two-person approval independence, immediate revocation and break-glass limits
(audit 2026-12-15 §6, roadmap 151.12). Extends vault.tests_approvals.

* the approver rules hold in the service (vault.approvals.decide_request / create_grant) as well as
  in the view, so no caller can skip them: no self-approval, approve permission at the entry's
  customer, and an account with the requester's e-mail address counts as the requester;
* a revoked grant is refused on the very next request;
* break-glass is rate limited (10 per hour per user), single use, audited and opens an incident.

Limit (documented in docs/vault_security/RECOVERY.md): a requester who controls a second account
with a different e-mail address and approver rights is not detectable by the application.
"""
from django.contrib.auth.models import User
from django.test import RequestFactory, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from vault import approvals
from vault.models import VaultAccessGrant, VaultApprovalDecision, VaultRevealRequest
from vault.models_security import VaultSecurityIncident
from vault.tests_approvals import SECRET, _Fixtures, _login
from vault.tests_extension_gate import TEST_MIDDLEWARE


def _http(user, staff=True):
    req = RequestFactory().post('/vault/')
    req.user = user
    req.is_staff_user = staff
    req.session = {}
    return req


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class ApproverIndependenceTests(_Fixtures):
    def _pending(self, password=None, requester=None):
        return VaultRevealRequest.objects.create(password=password or self.critical, requester=requester or self.tech,
                                                 justification='domain admin password needed for recovery',
                                                 channel='web', action='reveal_password', approvals_required=2)

    def test_service_refuses_self_approval_for_every_role(self):
        for requester in (self.tech, self.appr1, self.root):
            with self.subTest(requester=requester.username):
                req = self._pending(requester=requester)
                with self.assertRaises(approvals.ApprovalError) as ctx:
                    approvals.decide_request(_http(requester), req, approve=True)
                self.assertEqual(ctx.exception.code, 'self_approval_blocked')
        self.assertFalse(VaultApprovalDecision.objects.exists())

    def test_service_refuses_an_approver_without_rights_at_that_customer(self):
        outsider_org = Organization.objects.create(name='S3 other', slug='s3-other')
        outsider = User.objects.create_user('s3-outsider', password='pw')
        Membership.objects.create(user=outsider, organization=outsider_org, role=Role.OWNER,
                                  role_template=self.full, is_org_admin=True)
        req = self._pending()
        with self.assertRaises(approvals.ApprovalError) as ctx:
            approvals.decide_request(_http(outsider), req, approve=True)
        self.assertEqual(ctx.exception.code, 'not_allowed')
        # The same through the page.
        _login(self.c, outsider, outsider_org)
        resp = self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]), {'decision': 'approve'})
        self.assertEqual(resp.status_code, 403)
        req.refresh_from_db()
        self.assertEqual((req.status, req.approvals_received), ('pending', 0))
        # A technician who can see the entry but lacks the approve permission.
        self.full.vault_approve_reveal = False
        self.full.save()
        with self.assertRaises(approvals.ApprovalError):
            approvals.decide_request(_http(self.tech2), req, approve=True)
        self.assertFalse(VaultApprovalDecision.objects.exists())

    def test_second_account_with_the_requesters_email_cannot_approve(self):
        twin = User.objects.create_user('wp08-tech-alt', password='pw', email='TECH@example.invalid')
        Membership.objects.create(user=twin, organization=self.a, role=Role.OWNER, role_template=self.full,
                                  is_org_admin=True)
        req = self._pending()
        with self.assertRaises(approvals.ApprovalError) as ctx:
            approvals.decide_request(_http(twin, staff=False), req, approve=True)
        self.assertEqual(ctx.exception.code, 'self_approval_blocked')
        _login(self.c, twin, self.a)
        self.assertEqual(self.c.post(reverse('vault:reveal_request_decide', args=[req.pk]),
                                     {'decision': 'approve'}).status_code, 403)
        # Two genuinely different approvers still work.
        approvals.decide_request(_http(self.appr1, staff=False), req, approve=True)
        approvals.decide_request(_http(self.appr2, staff=False), req, approve=True)
        req.refresh_from_db()
        self.assertEqual((req.status, req.approvals_received), ('approved', 2))

    def test_grant_service_refuses_an_actor_without_rights_and_self_grants(self):
        outsider = User.objects.create_user('s3-grant-outsider', password='pw')
        for actor, grantee in ((outsider, self.tech), (self.tech, self.tech)):
            with self.assertRaises(approvals.ApprovalError):
                approvals.create_grant(_http(actor), self.gated, grantee, hours=2, channels=['web'],
                                       reason='standing access for the week')
        self.assertFalse(VaultAccessGrant.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False)
class ImmediateRevocationTests(_Fixtures):
    def test_revoked_grant_is_refused_on_the_next_request(self):
        _login(self.c, self.appr1, self.a)
        self.c.post(reverse('vault:password_grant_create', args=[self.gated.pk]),
                    {'user_id': self.tech.pk, 'hours': '4', 'channels': ['web'],
                     'reason': 'on call this week for the core switch'})
        grant = VaultAccessGrant.objects.get(password=self.gated, user=self.tech)
        resp = self.reveal(self.tech, self.gated)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['password'], SECRET)
        _login(self.c, self.appr1, self.a)
        self.c.post(reverse('vault:grant_revoke', args=[grant.pk]))
        grant.refresh_from_db()
        self.assertIsNotNone(grant.revoked_at)
        resp = self.reveal(self.tech, self.gated)
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn(SECRET.encode(), resp.content)
        self.assertTrue(AuditLog.objects.filter(action='vault_access_grant_revoked').exists())

    def test_withdrawn_approval_is_refused_on_the_next_request(self):
        req = VaultRevealRequest.objects.create(password=self.gated, requester=self.tech,
                                                justification='maintenance window tonight', approvals_required=1)
        approvals.decide_request(_http(self.appr1, staff=False), req, approve=True)
        _login(self.c, self.tech, self.a)
        self.c.post(reverse('vault:reveal_request_cancel', args=[req.pk]))
        req.refresh_from_db()
        self.assertEqual(req.status, 'cancelled')
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, HIBP_CHECK_ON_SAVE=False,
                   RATELIMIT_ENABLE=True)
class BreakGlassLimitTests(_Fixtures):
    JUSTIFICATION = 'production outage, the approvers are unreachable right now'

    def test_single_use_audited_incident_and_rate_limited(self):
        _login(self.c, self.tech, self.a)
        url = reverse('vault:password_break_glass', args=[self.gated.pk])
        short = self.c.post(url, {'justification': 'too short'})
        self.assertIn(short.status_code, (400, 403))
        resp = self.c.post(url, {'justification': self.JUSTIFICATION})
        self.assertEqual(resp.status_code, 200, resp.content)
        req = VaultRevealRequest.objects.get(pk=resp.json()['request_id'])
        self.assertTrue(AuditLog.objects.filter(action='vault_break_glass', object_id=self.gated.pk,
                                                user=self.tech).exists())
        self.assertTrue(VaultSecurityIncident.objects.filter(dedupe_key=f'break_glass:{req.pk}').exists())
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 200)
        self.assertEqual(self.reveal(self.tech, self.gated).status_code, 403)   # single use
        _login(self.c, self.tech, self.a)
        statuses = [self.c.post(url, {'justification': self.JUSTIFICATION}).status_code for _ in range(12)]
        self.assertIn(429, statuses)
        self.assertLessEqual(VaultRevealRequest.objects.filter(requester=self.tech, is_break_glass=True).count(), 10)
