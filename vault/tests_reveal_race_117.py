"""117.72: a single-use reveal approval is claimed with one conditional
UPDATE, so two reveals that both passed the approval gate cannot both
spend it."""
from datetime import timedelta
from unittest.mock import patch

from django.test import RequestFactory, override_settings
from django.utils import timezone

from audit.models import AuditLog
from vault.disclosure import ApprovalAlreadyUsedError, DisclosureAuditError, disclose
from vault.models import VaultRevealRequest
from vault.permissions import ApprovalAlreadyUsed, claim_approval, consume_approval, gate_reveal
from vault.tests_disclosure_security import SECRET, TEST_MIDDLEWARE, _VaultBase


class _ApprovalBase(_VaultBase):
    def _approve(self, **extra):
        self.password.requires_reveal_approval = True
        self.password.save()
        fields = dict(password=self.password, requester=self.user, justification='maintenance window tonight',
                      status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1))
        fields.update(extra)
        return VaultRevealRequest.objects.create(**fields)

    def _request(self):
        req = RequestFactory().post(f'/vault/{self.password.pk}/reveal/')
        req.user = self.user
        req.session = self.client.session
        return req

    def _access(self, req):
        # 151.9: disclose() requires the AccessRequest (the pre-151.1 shim is gone).
        from vault.policy import AccessRequest
        return AccessRequest(user=self.user, request=req, channel='web', action='reveal_password',
                             credential=self.password)


class ApprovalClaimTests(_ApprovalBase):
    def test_second_claim_of_one_approval_fails(self):
        approval = self._approve()
        self.assertTrue(claim_approval(self.password, self.user))
        self.assertFalse(claim_approval(self.password, self.user))
        approval.refresh_from_db()
        self.assertIsNotNone(approval.revealed_at)

    def test_expired_or_pending_approval_cannot_be_claimed(self):
        self._approve(expires_at=timezone.now() - timedelta(minutes=1))
        self._approve(status='pending', decided_at=None)
        self.assertFalse(claim_approval(self.password, self.user))

    def test_no_approval_needed_claims_nothing(self):
        self.assertTrue(claim_approval(self.password, self.user))
        consume_approval(self.password, self.user)  # no error

    def test_consume_raises_when_already_spent(self):
        self._approve()
        consume_approval(self.password, self.user)
        with self.assertRaises(ApprovalAlreadyUsed) as ctx:
            consume_approval(self.password, self.user)
        self.assertEqual(ctx.exception.status, 403)
        self.assertTrue(ctx.exception.requires_approval)

    def test_two_approvals_allow_two_reveals(self):
        self._approve()
        self._approve()
        self.assertTrue(claim_approval(self.password, self.user))
        self.assertTrue(claim_approval(self.password, self.user))
        self.assertFalse(claim_approval(self.password, self.user))


class InterleavedDisclosureTests(_ApprovalBase):
    """Both requests pass gate_reveal before either discloses — the race the
    old check-then-mark code lost."""

    def test_second_disclosure_refused_without_audit_row(self):
        self._approve()
        first, second = self._request(), self._request()
        with patch('vault.disclosure.step_up_satisfied', return_value=True):
            gate_reveal(first, self.password)
            gate_reveal(second, self.password)  # both see the unused approval
        from vault.policy import decide
        # Both decisions were made while the approval was unused (the race
        # window): disclose() re-deciding inside its transaction is pinned to
        # that answer so the conditional claim is what has to stop the second.
        allowed = decide(self._access(first))
        self.assertTrue(allowed.allowed)
        before = AuditLog.objects.filter(action='reveal').count()
        with patch('vault.disclosure._decide_in_transaction', return_value=allowed):
            disclose(first, self.password, description='first', channel='web', access=self._access(first))
            with self.assertRaises(ApprovalAlreadyUsedError) as ctx:
                disclose(second, self.password, description='second', channel='web',
                         access=self._access(second))
        self.assertIsInstance(ctx.exception, DisclosureAuditError)  # every caller already refuses
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(AuditLog.objects.filter(action='reveal').count(), before + 1)

    def test_failed_audit_keeps_the_approval(self):
        approval = self._approve()
        with patch('vault.disclosure._write_audit', side_effect=RuntimeError('audit db down')):
            with self.assertRaises(DisclosureAuditError):
                req = self._request()
                disclose(req, self.password, description='x', channel='web', access=self._access(req))
        approval.refresh_from_db()
        self.assertIsNone(approval.revealed_at)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class RevealViewRaceTests(_ApprovalBase):
    def test_web_reveal_answers_403_when_the_approval_was_spent_meanwhile(self):
        self._approve()
        c = self._login()
        # The gate sees the approval; another request spends it before this
        # one claims it.
        real_consume = consume_approval

        def spent_meanwhile(password, user, *args, **kwargs):  # 151.12: binding keywords
            VaultRevealRequest.objects.filter(password=password).update(revealed_at=timezone.now())
            return real_consume(password, user, *args, **kwargs)

        with patch('vault.permissions.consume_approval', side_effect=spent_meanwhile):
            r = c.post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(SECRET.encode(), r.content)

    def test_web_reveal_spends_the_approval_once(self):
        self._approve()
        c = self._login()
        self.assertEqual(c.post(f'/vault/{self.password.pk}/reveal/').status_code, 200)
        r = c.post(f'/vault/{self.password.pk}/reveal/')
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(SECRET.encode(), r.content)
