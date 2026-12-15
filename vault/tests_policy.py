"""vault.policy.decide(), the vault's single access decision (151.1, WP-01).

Real users, memberships, roles, customers, credentials, access rules and
approvals on the test database. The only patched functions are the
`vault.policy_state` adapters (WP-03 / WP-10 fill them in later) to simulate
an active lockdown or suspension, and a deliberately failing dependency to
prove that decide() fails closed.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from audit.models import AuditLog
from core.models import Organization
from psa.tests._base import _make_msp_tech
from vault import policy
from vault.classification import (DEFAULTS, EffectivePolicy, _apply_customer, resolve_policy,
                                  stricter)
from vault.disclosure import DisclosureDenied, disclose
from vault.models import Password, PersonalVault, VaultAccessRule, VaultRevealRequest
from vault.permissions import RevealDenied, can_access_password, gate_portal_reveal, gate_reveal
from vault.policy import ACTION_PERMS, AccessRequest, decide

SECRET = 'policy-151-secret-value'

# Actions with a credential whose reach is one customer permission.
SIMPLE_ACTIONS = ('view_metadata', 'reveal_password', 'reveal_license_key', 'reveal_secure_notes',
                  'totp_code', 'totp_seed', 'copy', 'edit', 'edit_secret', 'delete', 'export',
                  'bulk_sync', 'share', 'unshare', 'hp_fetch', 'hp_write', 'create')
BEARER = ('api', 'mobile', 'extension')


class _PolicyBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name='Example Dental', slug='pol151-dental')
        cls.b = Organization.objects.create(name='Example Logistics', slug='pol151-logistics')
        cls.entry = Password.objects.create(organization=cls.a, title='Firewall admin', username='admin')
        cls.entry.set_password(SECRET)
        cls.entry.save()
        cls.full = RoleTemplate.objects.create(
            name='pol151 full', vault_view=True, vault_view_password=True, vault_create=True,
            vault_edit=True, vault_delete=True, vault_export=True, vault_extension_use=True,
            vault_extension_offline_cache=True, vault_approve_reveal=True)
        cls.none = RoleTemplate.objects.create(name='pol151 none', vault_view=False)
        # One role template per permission, holding only that permission.
        cls.single = {}
        for perm in sorted(set(ACTION_PERMS.values())):
            cls.single[perm] = RoleTemplate.objects.create(name=f'pol151 {perm}', **{'vault_view': False, perm: True})

    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    # --- builders ---
    def member(self, name, org, template, **extra):
        user = User.objects.create_user(name, f'{name}@example.test', 'pw-151!')
        Membership.objects.create(user=user, organization=org, role=Role.READONLY, role_template=template,
                                  is_active=True, **extra)
        return user

    def request(self, user, channel='web'):
        req = self.factory.post('/vault/x/')
        req.user = user
        from django.contrib.sessions.backends.db import SessionStore
        session = SessionStore()
        session.create()
        req.session = session
        if channel in ('api', 'mobile'):
            req.auth = SimpleNamespace(pk=1)
        elif channel == 'extension':
            req.extension_token = SimpleNamespace(pk=1)
        return req

    def decide(self, user, action, credential=None, channel='web', **kw):
        return decide(AccessRequest(user=user, request=self.request(user, channel), channel=channel,
                                    action=action, credential=credential, **kw))


class DecisionMatrixTests(_PolicyBase):
    """channel × action × member with / without each permission."""

    def test_member_needs_exactly_the_action_permission_on_every_channel(self):
        users = {perm: self.member(f'pol151-{perm}', self.a, tpl) for perm, tpl in self.single.items()}
        for channel in ('web',) + BEARER:
            for action in SIMPLE_ACTIONS:
                needed = ACTION_PERMS[action]
                for perm, user in users.items():
                    with self.subTest(channel=channel, action=action, holds=perm):
                        d = self.decide(user, action, self.entry, channel=channel)
                        if action in policy.HOST_PROOF_ACTIONS and channel != 'web' and perm == needed:
                            # 151.16: ciphertext and wrapped keys are for the web app only.
                            self.assertEqual((d.allowed, d.code), (False, policy.CODE_CHANNEL_NOT_ALLOWED))
                            continue
                        self.assertEqual(d.allowed, perm == needed, (d.code, d.reason))
                        if not d.allowed:
                            self.assertEqual(d.status, 403)
                            self.assertIn(d.code, (policy.CODE_REVEAL_DENIED, policy.CODE_PERMISSION_DENIED))

    def test_superuser_staff_inactive_and_outsider(self):
        admin = User.objects.create_superuser('pol151-admin', 'admin@example.test', 'pw')
        User.objects.create_superuser('pol151-keeper', 'keeper@example.test', 'pw')
        tech_yes = _make_msp_tech(User.objects.create_user('pol151-tech-yes', password='pw'),
                                  global_role=self.full)
        tech_no = _make_msp_tech(User.objects.create_user('pol151-tech-no', password='pw'),
                                 explicit_role=False)
        outsider = self.member('pol151-outsider', self.b, self.full)
        inactive = self.member('pol151-inactive', self.a, self.full)
        inactive.is_active = False
        inactive.save()
        for action in ('view_metadata', 'reveal_password', 'edit', 'delete'):
            with self.subTest(action=action):
                self.assertTrue(self.decide(admin, action, self.entry).allowed)
                self.assertTrue(self.decide(tech_yes, action, self.entry).allowed)
                self.assertFalse(self.decide(tech_no, action, self.entry).allowed)
                self.assertFalse(self.decide(outsider, action, self.entry).allowed)
                self.assertFalse(self.decide(inactive, action, self.entry).allowed)

    def test_reveal_refusal_keeps_the_legacy_message_and_code(self):
        reader = self.member('pol151-reader', self.a, self.single['vault_view'])
        d = self.decide(reader, 'reveal_password', self.entry)
        self.assertEqual((d.status, d.code, d.reason),
                         (403, policy.CODE_REVEAL_DENIED, 'Password reveal permission required'))

    def test_global_view_checks_the_credentials_own_customer(self):
        b_admin = self.member('pol151-b-admin', self.b, self.full)
        a_member = self.member('pol151-a-member', self.a, self.full)
        # The selected customer (organization_id) never decides for a credential.
        self.assertFalse(self.decide(b_admin, 'reveal_password', self.entry, organization_id=self.b.pk).allowed)
        self.assertTrue(self.decide(a_member, 'reveal_password', self.entry, organization_id=None).allowed)
        self.assertTrue(self.decide(a_member, 'reveal_password', self.entry, organization_id=self.b.pk).allowed)

    def test_create_without_credential_uses_the_named_customer(self):
        creator = self.member('pol151-creator', self.a, self.single['vault_create'])
        self.assertTrue(self.decide(creator, 'create', organization_id=self.a.pk).allowed)
        self.assertFalse(self.decide(creator, 'create', organization_id=self.b.pk).allowed)
        self.assertFalse(self.decide(creator, 'create').allowed)


class PersonalEntryTests(_PolicyBase):
    def test_personal_entries_are_owner_only_on_every_channel(self):
        owner = self.member('pol151-owner', self.a, self.full)
        colleague = self.member('pol151-colleague', self.a, self.full)
        admin = User.objects.create_superuser('pol151-su', 'su@example.test', 'pw')
        mine = Password.objects.create(organization=self.a, title='My bank', is_personal=True,
                                       personal_owner=owner)
        item = PersonalVault.objects.create(user=owner, title='Notes')
        for credential in (mine, item):
            for channel in ('web',) + BEARER:
                for action in ('view_metadata', 'reveal_password', 'edit', 'delete', 'move'):
                    with self.subTest(credential=type(credential).__name__, channel=channel, action=action):
                        kw = {'target_organization_id': self.b.pk} if action == 'move' else {}
                        self.assertFalse(self.decide(colleague, action, credential, channel, **kw).allowed)
                        self.assertFalse(self.decide(admin, action, credential, channel, **kw).allowed)
                        self.assertTrue(self.decide(owner, action, credential, channel, **kw).allowed)
            with self.subTest(credential=type(credential).__name__, channel='portal'):
                self.assertFalse(self.decide(owner, 'reveal_password', credential, 'portal').allowed)


class MoveTests(_PolicyBase):
    def test_move_needs_edit_in_source_and_create_plus_edit_in_target(self):
        mover = self.member('pol151-mover', self.a, self.full)
        Membership.objects.create(user=mover, organization=self.b, role=Role.READONLY, is_active=True,
                                  role_template=RoleTemplate.objects.create(
                                      name='pol151 b-edit', vault_view=True, vault_edit=True))
        self.assertFalse(self.decide(mover, 'move', self.entry, target_organization_id=self.b.pk).allowed)
        both = self.member('pol151-both', self.a, self.full)
        Membership.objects.create(user=both, organization=self.b, role=Role.READONLY, is_active=True,
                                  role_template=self.full)
        self.assertTrue(self.decide(both, 'move', self.entry, target_organization_id=self.b.pk).allowed)
        self.assertFalse(self.decide(both, 'move', self.entry).allowed)  # no target named
        target_only = self.member('pol151-target-only', self.b, self.full)
        self.assertFalse(self.decide(target_only, 'move', self.entry, target_organization_id=self.b.pk).allowed)


class ApprovalAndBreakGlassTests(_PolicyBase):
    def setUp(self):
        super().setUp()
        self.gated = Password.objects.create(organization=self.a, title='Domain admin',
                                             requires_reveal_approval=True)
        self.gated.set_password(SECRET)
        self.gated.save()
        self.revealer = self.member('pol151-revealer', self.a, self.full)

    def _approval(self, user=None):
        return VaultRevealRequest.objects.create(
            password=self.gated, requester=user or self.revealer, justification='maintenance window',
            status='approved', decided_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1))

    def test_reveal_and_totp_need_a_usable_approval(self):
        for action in ('reveal_password', 'totp_code', 'totp_seed'):
            with self.subTest(action=action):
                d = self.decide(self.revealer, action, self.gated)
                self.assertEqual((d.outcome, d.code, d.status),
                                 (policy.OUTCOME_APPROVAL, policy.CODE_APPROVAL_REQUIRED, 403))
        self._approval()
        self.assertTrue(self.decide(self.revealer, 'reveal_password', self.gated).allowed)
        # Metadata never needed an approval.
        self.assertTrue(self.decide(self.revealer, 'view_metadata', self.gated).allowed)

    def test_approval_refusal_comes_before_access_rules(self):
        VaultAccessRule.objects.create(organization=self.a, name='office only', effect='allow',
                                       scope='organization', allowed_cidrs=['10.99.0.0/16'])
        with patch('vault.access_rules._country_for_ip', return_value=None):
            d = self.decide(self.revealer, 'reveal_password', self.gated)
        self.assertEqual(d.code, policy.CODE_APPROVAL_REQUIRED)

    def test_approver_rules(self):
        req_user = self.revealer
        su = User.objects.create_superuser('pol151-approver-su', 'asu@example.test', 'pw')
        d = decide(AccessRequest(user=su, request=self.request(su), channel='web', action='approve',
                                 credential=self.gated, requester_id=su.pk))
        self.assertEqual(d.code, policy.CODE_SELF_APPROVAL)
        d = decide(AccessRequest(user=su, request=self.request(su), channel='web', action='approve',
                                 credential=self.gated, requester_id=req_user.pk))
        self.assertTrue(d.allowed)
        # MSP staff: reveal + approve permission in the entry's customer.
        tech = _make_msp_tech(User.objects.create_user('pol151-approver-tech', password='pw'),
                              global_role=self.full)
        r = self.request(tech)
        r.is_staff_user = True
        self.assertTrue(decide(AccessRequest(user=tech, request=r, channel='web', action='approve',
                                             credential=self.gated, requester_id=req_user.pk)).allowed)
        weak = _make_msp_tech(User.objects.create_user('pol151-approver-weak', password='pw'),
                              global_role=RoleTemplate.objects.create(
                                  name='pol151 reveal-no-approve', vault_view=True, vault_view_password=True))
        r = self.request(weak)
        r.is_staff_user = True
        d = decide(AccessRequest(user=weak, request=r, channel='web', action='approve',
                                 credential=self.gated, requester_id=req_user.pk))
        self.assertEqual((d.allowed, d.code), (False, policy.CODE_PERMISSION_DENIED))
        # Customer: only that customer's org admin.
        org_admin = self.member('pol151-org-admin', self.a, self.none, is_org_admin=True)
        plain = self.member('pol151-plain', self.a, self.full)
        self.assertTrue(decide(AccessRequest(user=org_admin, request=self.request(org_admin), channel='web',
                                             action='approve', credential=self.gated,
                                             requester_id=req_user.pk)).allowed)
        self.assertFalse(decide(AccessRequest(user=plain, request=self.request(plain), channel='web',
                                              action='approve', credential=self.gated,
                                              requester_id=req_user.pk)).allowed)

    def test_break_glass_and_request_preconditions(self):
        d = self.decide(self.revealer, 'break_glass', self.entry, reason='x' * 40)
        self.assertEqual((d.status, d.code), (400, policy.CODE_APPROVAL_NOT_REQUIRED))
        d = self.decide(self.revealer, 'break_glass', self.gated, reason='too short')
        self.assertEqual((d.status, d.code), (400, policy.CODE_REASON_REQUIRED))
        self.assertTrue(self.decide(self.revealer, 'break_glass', self.gated,
                                    reason='Outage: the on-call admin is unreachable now').allowed)
        d = self.decide(self.revealer, 'request_approval', self.gated, reason='   ')
        self.assertEqual((d.status, d.code), (400, policy.CODE_REASON_REQUIRED))
        self.assertTrue(self.decide(self.revealer, 'request_approval', self.gated, reason='router').allowed)
        reader = self.member('pol151-bg-reader', self.a, self.single['vault_view'])
        self.assertEqual(self.decide(reader, 'break_glass', self.gated, reason='y' * 40).status, 403)


class RulesAndStepUpTests(_PolicyBase):
    def setUp(self):
        super().setUp()
        self.revealer = self.member('pol151-rule-revealer', self.a, self.full)

    def test_rule_step_up_is_never_satisfiable_on_bearer_channels(self):
        VaultAccessRule.objects.create(organization=self.a, name='loopback with step-up', effect='allow',
                                       scope='organization', allowed_cidrs=['127.0.0.0/8'],
                                       require_reauth=True)
        from tech_access.protected import mark_fresh_auth
        with patch('vault.access_rules._country_for_ip', return_value=None):
            web = self.request(self.revealer)
            access = AccessRequest(user=self.revealer, request=web, channel='web', action='reveal_password',
                                   credential=self.entry)
            self.assertEqual(decide(access).code, policy.CODE_STEP_UP_REQUIRED)
            mark_fresh_auth(web, via='password')
            self.assertTrue(decide(access).allowed)
            for channel in BEARER:
                with self.subTest(channel=channel):
                    req = self.request(self.revealer, channel)
                    mark_fresh_auth(req, via='password')  # a session stamp does not help a bearer request
                    d = decide(AccessRequest(user=self.revealer, request=req, channel=channel,
                                             action='reveal_password', credential=self.entry))
                    self.assertEqual((d.outcome, d.code), (policy.OUTCOME_STEP_UP, policy.CODE_STEP_UP_REQUIRED))

    def test_deny_rule_and_policy_outage(self):
        VaultAccessRule.objects.create(organization=self.a, name='office only', effect='allow',
                                       scope='organization', allowed_cidrs=['10.99.0.0/16'])
        with patch('vault.access_rules._country_for_ip', return_value=None):
            d = self.decide(self.revealer, 'reveal_password', self.entry)
        self.assertEqual((d.status, d.code), (403, policy.CODE_REVEAL_DENIED))
        self.assertIn('No matching ALLOW rule', d.reason)
        with patch('vault.access_rules.evaluate', side_effect=RuntimeError('rules table gone')):
            d = self.decide(self.revealer, 'reveal_password', self.entry)
        self.assertEqual((d.outcome, d.code, d.status, d.reason),
                         ('deny', policy.CODE_POLICY_UNAVAILABLE, 503, policy.POLICY_UNAVAILABLE_MESSAGE))
        with patch('vault.classification.resolve_policy', side_effect=RuntimeError('broken')):
            d = self.decide(self.revealer, 'view_metadata', self.entry)
        self.assertEqual((d.code, d.status), (policy.CODE_POLICY_UNAVAILABLE, 503))
        # Unknown action / channel are programming errors and refuse too.
        self.assertEqual(self.decide(self.revealer, 'teleport', self.entry).status, 503)
        self.assertEqual(self.decide(self.revealer, 'view_metadata', self.entry, channel='fax').status, 503)


class HookTests(_PolicyBase):
    """New checks are inert by default and refuse once their state exists."""

    def setUp(self):
        super().setUp()
        self.revealer = self.member('pol151-hook', self.a, self.full)

    def test_defaults_are_inert(self):
        from vault import policy_state
        self.assertEqual(list(policy_state.active_lockdowns(None)), [])
        self.assertIsNone(policy_state.active_suspension(None))
        self.assertEqual(policy_state.policy_generation(), 0)
        self.assertEqual(resolve_policy(self.entry), DEFAULTS['standard'])
        self.assertTrue(self.decide(self.revealer, 'reveal_password', self.entry).allowed)

    def test_lockdown_and_suspension(self):
        with patch('vault.policy_state.lockdowns_for_request', return_value=[SimpleNamespace(pk=7, scope='install')]):
            d = self.decide(self.revealer, 'view_metadata', self.entry)
            self.assertEqual((d.code, d.status), (policy.CODE_LOCKDOWN_ACTIVE, 423))
            with self.assertRaises(RevealDenied) as ctx:
                gate_reveal(self.request(self.revealer), self.entry)
            self.assertEqual((ctx.exception.code, ctx.exception.status), ('lockdown_active', 423))
        with patch('vault.policy_state.suspension_for_request', return_value=SimpleNamespace(pk=3)):
            d = self.decide(self.revealer, 'reveal_password', self.entry, channel='api')
            self.assertEqual((d.code, d.status), (policy.CODE_VAULT_SUSPENDED, 429))

    def test_classification_hooks(self):
        sensitive = Password.objects.get(pk=self.entry.pk)
        sensitive.classification = 'sensitive'  # the field arrives with WP-06
        d = self.decide(self.revealer, 'reveal_password', sensitive)
        self.assertEqual(d.code, policy.CODE_MFA_REQUIRED)
        privileged = Password.objects.get(pk=self.entry.pk)
        privileged.classification = 'privileged'
        self.assertEqual(self.decide(self.revealer, 'view_metadata', privileged, channel='api').code,
                         policy.CODE_CHANNEL_NOT_ALLOWED)
        critical = Password.objects.get(pk=self.entry.pk)
        critical.classification = 'critical'
        # 151.12: Critical needs approval, so break-glass is decided by its policy (off for Critical).
        self.assertEqual(self.decide(self.revealer, 'break_glass', critical, reason='z' * 40).code,
                         policy.CODE_BREAK_GLASS_NOT_ALLOWED)
        hw = Password.objects.get(pk=self.entry.pk)
        hw.policy_overrides = {'hardware_key_required': True}
        self.assertEqual(self.decide(self.revealer, 'reveal_password', hw).code, policy.CODE_HARDWARE_KEY_REQUIRED)
        reason = Password.objects.get(pk=self.entry.pk)
        reason.policy_overrides = {'reason_required': True, 'api_allowed': True}
        self.assertEqual(self.decide(self.revealer, 'reveal_password', reason, reason='short').code,
                         policy.CODE_REASON_REQUIRED)
        self.assertTrue(self.decide(self.revealer, 'reveal_password', reason, reason='ticket 4411 router').allowed)

    def test_overrides_only_tighten_and_customer_rows_respect_mandatory(self):
        relax = Password.objects.get(pk=self.entry.pk)
        relax.classification = 'privileged'
        relax.policy_overrides = {'api_allowed': True, 'fresh_auth_seconds': 600}
        p = resolve_policy(relax)
        self.assertFalse(p.api_allowed)
        self.assertEqual(p.fresh_auth_seconds, 60)
        self.assertEqual(stricter('approvers_required', 1, 2), 2)
        self.assertEqual(stricter('fresh_auth_seconds', None, 300), 300)
        base = EffectivePolicy(api_allowed=False, mfa_required=True)
        customer = _apply_customer(base, {'api_allowed': True, 'mfa_required': False}, ['mfa_required'], 'c')
        self.assertTrue(customer.api_allowed)        # not mandatory: the customer may relax it
        self.assertTrue(customer.mfa_required)       # mandatory: stricter-of
        legacy = Password(organization=self.a, requires_reveal_approval=True)
        self.assertTrue(resolve_policy(legacy).approval_required)


class DisclosePolicyTests(_PolicyBase):
    def setUp(self):
        super().setUp()
        self.revealer = self.member('pol151-disc', self.a, self.full)

    def _access(self, user, req, credential, action='reveal_password'):
        return AccessRequest(user=user, request=req, channel='web', action=action, credential=credential)

    def test_refusal_writes_no_audit_row_and_keeps_the_approval(self):
        gated = Password.objects.create(organization=self.a, title='Gated', requires_reveal_approval=True)
        gated.set_password(SECRET)
        gated.save()
        reader = self.member('pol151-disc-reader', self.a, self.single['vault_view'])
        approval = VaultRevealRequest.objects.create(
            password=gated, requester=reader, justification='x', status='approved', decided_at=timezone.now(),
            expires_at=timezone.now() + timedelta(hours=1))
        before = AuditLog.objects.count()
        req = self.request(reader)
        read = []
        with self.assertRaises(DisclosureDenied) as ctx:
            disclose(req, gated, description='reveal', channel='web', access=self._access(reader, req, gated),
                     reveal=lambda: read.append(1) or gated.get_password())
        self.assertEqual(ctx.exception.code, policy.CODE_REVEAL_DENIED)
        self.assertIsInstance(ctx.exception, RevealDenied)
        self.assertEqual(read, [])
        self.assertEqual(AuditLog.objects.count(), before)
        approval.refresh_from_db()
        self.assertIsNone(approval.revealed_at)

    def test_lockdown_inside_the_transaction_refuses(self):
        req = self.request(self.revealer)
        before = AuditLog.objects.count()
        with patch('vault.policy_state.lockdowns_for_request', return_value=[SimpleNamespace(pk=1, scope='install')]):
            with self.assertRaises(DisclosureDenied) as ctx:
                disclose(req, self.entry, description='reveal', channel='web',
                         access=self._access(self.revealer, req, self.entry), reveal=self.entry.get_password)
        self.assertEqual(ctx.exception.status, 423)
        self.assertEqual(AuditLog.objects.count(), before)

    def test_allowed_disclosure_audits_and_returns(self):
        req = self.request(self.revealer)
        value = disclose(req, self.entry, description='reveal', channel='web',
                         access=self._access(self.revealer, req, self.entry), reveal=self.entry.get_password)
        self.assertEqual(value, SECRET)
        self.assertTrue(AuditLog.objects.filter(action='reveal', object_id=self.entry.pk).exists())

    def test_access_must_name_the_disclosed_entry(self):
        other = Password.objects.create(organization=self.a, title='Other')
        req = self.request(self.revealer)
        with self.assertRaises(ValueError):
            disclose(req, self.entry, description='x', channel='web',
                     access=self._access(self.revealer, req, other))

    def test_each_disclosure_policy_spends_the_step_up_stamp(self):
        from tech_access.protected import mark_fresh_auth
        each = Password.objects.get(pk=self.entry.pk)
        each.policy_overrides = {'fresh_auth_seconds': 0}
        req = self.request(self.revealer)
        with self.assertRaises(DisclosureDenied) as ctx:
            disclose(req, each, description='x', channel='web', access=self._access(self.revealer, req, each),
                     reveal=each.get_password)
        self.assertEqual(ctx.exception.code, policy.CODE_STEP_UP_REQUIRED)
        mark_fresh_auth(req, via='password')
        self.assertEqual(disclose(req, each, description='x', channel='web',
                                  access=self._access(self.revealer, req, each), reveal=each.get_password), SECRET)
        with self.assertRaises(DisclosureDenied):  # stamp spent: the next disclosure needs a new step-up
            disclose(req, each, description='x', channel='web', access=self._access(self.revealer, req, each),
                     reveal=each.get_password)


class WrapperTests(_PolicyBase):
    def test_can_access_password_and_gates_use_the_policy(self):
        revealer = self.member('pol151-wrap', self.a, self.full)
        reader = self.member('pol151-wrap-reader', self.a, self.single['vault_view'])
        self.assertTrue(can_access_password(revealer, self.entry))
        self.assertFalse(can_access_password(reader, self.entry))
        self.assertTrue(can_access_password(reader, self.entry, 'vault_view'))
        self.assertIsNotNone(gate_reveal(self.request(revealer), self.entry))
        with self.assertRaises(RevealDenied) as ctx:
            gate_reveal(self.request(reader), self.entry)
        self.assertEqual((ctx.exception.status, ctx.exception.code, ctx.exception.detail),
                         (403, 'reveal_denied', 'Password reveal permission required'))

    def test_portal_gate_uses_client_sharing(self):
        customer = self.member('pol151-portal', self.a, self.none)
        shared = Password.objects.create(organization=self.a, title='Wi-Fi', client_visible=True,
                                         client_access_mode='all_org')
        hidden = Password.objects.create(organization=self.a, title='Core switch')
        self.assertIsNotNone(gate_portal_reveal(self.request(customer, 'web'), shared))
        with self.assertRaises(RevealDenied) as ctx:
            gate_portal_reveal(self.request(customer, 'web'), hidden)
        self.assertEqual((ctx.exception.status, ctx.exception.detail), (403, 'Not authorised.'))


class FreshAuthDetailTests(_PolicyBase):
    def test_stamp_records_method_credential_and_single_use_id(self):
        from tech_access.protected import claim_single_use, fresh_auth_detail, mark_fresh_auth
        user = self.member('pol151-stamp', self.a, self.full)
        req = self.request(user)
        self.assertEqual(fresh_auth_detail(req), {})
        mark_fresh_auth(req, via='passkey', credential_pk=42, hardware_class='unverified')
        detail = fresh_auth_detail(req)
        self.assertEqual((detail['via'], detail['credential_pk'], detail['hardware_class']),
                         ('passkey', 42, 'unverified'))
        self.assertTrue(detail['single_use_id'])
        self.assertTrue(claim_single_use(req, detail['single_use_id']))
        self.assertFalse(claim_single_use(req, detail['single_use_id']))


class DenialAuditTests(_PolicyBase):
    def test_denials_are_audited_once_per_window_without_the_reason_text(self):
        reader = self.member('pol151-denied', self.a, self.single['vault_view'])
        access = AccessRequest(user=reader, request=self.request(reader), channel='web',
                               action='reveal_password', credential=self.entry, reason='my secret reason')
        d = decide(access)
        row = policy.audit_denial(access, d)
        self.assertIsNotNone(row)
        self.assertFalse(row.success)
        self.assertEqual(row.extra_data['code'], policy.CODE_REVEAL_DENIED)
        self.assertNotIn('my secret reason', str(row.extra_data) + row.description)
        self.assertIsNone(policy.audit_denial(access, d))
        self.assertIsNone(policy.audit_denial(access, self.decide(reader, 'view_metadata', self.entry)))
