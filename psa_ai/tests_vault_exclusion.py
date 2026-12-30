"""151.15 (WP-16): vault data never reaches an AI prompt, a diagnostic payload
or a queued job payload.

Every test seeds synthetic vault entries (a standard credential and a
protected one: critical classification with reveal approval, plus a personal
entry) linked to the very objects the AI features read (the ticket's asset,
the site's access codes, a document) and checks that the patched AI client
receives none of the synthetic values. The vault getters are patched to raise
during every AI run, so no entry point decrypts a vault entry. The boundary
module itself (vault.ai_boundary) runs unpatched.

Entry points (INVENTORY.md § AI): reply draft, triage, next actions, handoff
wording (policy stack), Analyze ticket (queued evidence job), AI Troubleshoot,
customer intelligence, service intelligence resolution, threat exposure
drafting, pricing advisor narrative, documentation AI (asset documentation,
imported-document review), floor plan generator; plus the bug report payload.
"""
import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, RequestFactory, TestCase, override_settings

import psa_ai.tests_assist as _ta
import psa_ai.tests_troubleshoot as _tt
import service_intelligence.tests.test_resolution as _tr
from accounts.models import Membership, Role
from core.models import Organization, SystemSetting
from psa_ai.models import AIBusinessPolicy, AIModelProfile
from vault.ai_boundary import (VaultBoundaryViolation, check_outbound, is_outbound_clean, no_vault_decrypt,
                               vault_free)
from vault.models import Password, PasswordRelation, PersonalVault

TEST_MIDDLEWARE = _ta.TEST_MIDDLEWARE


def _values(tag):
    return {
        'title': f'SynTitle-{tag}-4417', 'username': f'synuser-{tag}-4417',
        'url': f'https://synhost-{tag}-4417.example.net/login', 'notes': f'SynNotes-{tag}-4417',
        'password': f'SynPw-{tag}-4417!x', 'secure_notes': f'SynSecure-{tag}-4417',
        'license_key': f'SYNLIC-{tag}-4417-AAAA', 'otp': f'SYNTOTP{tag}MFRGGZ',
        'custom': f'SynCustom-{tag}-4417', 'host': f'synssh-{tag}-4417.internal',
    }


def seed_vault(org, *, asset=None, document=None, facility=None, owner=None):
    """Standard + protected credentials (+ personal entries) for `org`, linked
    to the objects AI features read. Returns every synthetic value."""
    synthetic = []
    for tag, extra in (('STD', {}), ('PRT', {'classification': 'critical', 'requires_reveal_approval': True})):
        v = _values(tag)
        pw = Password(organization=org, title=v['title'], username=v['username'], url=v['url'], notes=v['notes'],
                      ssh_host=v['host'], database_host=v['host'], password_type='website',
                      custom_fields={'door_pin': v['custom']}, **extra)
        pw.set_password(v['password'])
        pw.set_secure_notes(v['secure_notes'])
        pw.set_otp_secret(v['otp'])
        pw.save()
        pw.set_license_key(v['license_key'])
        pw.save()
        if asset is not None:
            PasswordRelation.objects.create(password=pw, relation_type='asset', relation_id=asset.pk)
        if document is not None:
            PasswordRelation.objects.create(password=pw, relation_type='document', relation_id=document.pk)
        if facility is not None:
            facility.access_codes.add(pw)
        synthetic += list(v.values())
    if owner is not None:
        mine = Password(organization=org, title='SynTitle-PERS-4417', username='synuser-PERS-4417',
                        is_personal=True, personal_owner=owner)
        mine.set_password('SynPw-PERS-4417!x')
        mine.save()
        pv = PersonalVault(user=owner, title='SynPVTitle-4417')
        pv.set_content('SynPersonalContent-4417')
        pv.save()
        synthetic += ['SynTitle-PERS-4417', 'synuser-PERS-4417', 'SynPw-PERS-4417!x', 'SynPVTitle-4417',
                      'SynPersonalContent-4417']
    return synthetic


def vault_getters_raise():
    """Patches that fail the test when anything decrypts a vault entry."""
    stack = ExitStack()
    boom = AssertionError('vault entry decrypted on an AI path')
    for name in ('get_password', 'get_secure_notes', 'get_otp_secret', 'get_license_key'):
        stack.enter_context(patch.object(Password, name, side_effect=boom))
    stack.enter_context(patch.object(PersonalVault, 'get_content', side_effect=boom))
    return stack


def ai_policy(org):
    """A local (zero-price) model profile and an AI policy for `org` that
    shares as much as the policy allows, so builders include the most."""
    profile = AIModelProfile.objects.create(name=f'Local {org.slug}', provider='ollama', model='m', enabled=True,
                                            credential_owner=AIModelProfile.OWNER_MSP,
                                            input_price_per_1k=0, output_price_per_1k=0)
    profile.assigned_organizations.add(org)
    policy = AIBusinessPolicy.objects.create(organization=org, analysis_enabled=True, troubleshoot_enabled=True,
                                             daily_budget_cents=500, primary_profile=profile,
                                             share_ticket_text=True, share_device_data=True,
                                             share_network_identifiers=True)
    policy.allowed_profiles.set([profile])
    return policy, profile


class _Capture:
    """Stands in for the provider transport *behind* the vault boundary
    (gateway._call_provider), so gateway.call_provider's own check runs."""

    def __init__(self, answer='{}'):
        self.prompts, self.answer = [], answer

    def __call__(self, profile, system, user_text):
        self.prompts.append(f'{system}\n{user_text}')
        return self.answer, 10, 5

    def patch(self):
        return patch('psa_ai.services.gateway._call_provider', side_effect=self)


class _LeakAssertions:
    def assertNoVaultValues(self, synthetic, *payloads):
        text = '\n'.join(p if isinstance(p, str) else json.dumps(p, default=str) for p in payloads)
        self.assertTrue(text.strip(), 'nothing was captured')
        for value in synthetic:
            self.assertNotIn(value, text)


# ---------------------------------------------------------------------------
# the boundary module
# ---------------------------------------------------------------------------

class BoundaryUnitTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='WP16 Unit', slug='wp16-unit')
        self.pw = Password(organization=self.org, title='Unit entry', username='unit-user')
        self.pw.set_password('UnitSecret-9931')
        self.pw.set_secure_notes('UnitNotes-9931')
        self.pw.set_otp_secret('JBSWY3DPEHPK3PXP')
        self.pw.save()
        self.pw.set_license_key('UNIT-LIC-9931')
        self.pw.save()

    def test_outbound_refuses_vault_objects_fields_and_ciphertext(self):
        with connection.cursor() as cur:
            cur.execute('SELECT license_key FROM passwords WHERE id = %s', [self.pw.pk])
            raw_license = cur.fetchone()[0]
        self.assertTrue(raw_license.startswith('enc2$'))
        refused = [self.pw, {'items': [self.pw]}, {'encrypted_password': 'x'}, {'nested': {'OTP_SECRET': 'x'}},
                   f'see {raw_license}', ['gAAAAA' + 'B' * 60], 'value cs0r3$AAAA']
        for payload in refused:
            with self.subTest(payload=type(payload).__name__), self.assertRaises(VaultBoundaryViolation):
                check_outbound(payload, where='unit')
        # Ordinary prompt material passes, including words like "password".
        self.assertTrue(is_outbound_clean('Reset the password policy', {'redactions': {'password': 2}},
                                          {'asset': {'name': 'SRV1', 'notes': 'rack 4'}}, 42, None))

    def test_outbound_check_never_touches_the_vault(self):
        with vault_getters_raise(), self.assertNumQueries(0):
            self.assertTrue(is_outbound_clean(f'ticket mentions {"UnitSecret-9931"}'))

    def test_decrypt_refused_inside_the_boundary(self):
        with no_vault_decrypt('unit'):
            for getter in (self.pw.get_password, self.pw.get_secure_notes, self.pw.get_otp_secret,
                           self.pw.get_license_key):
                with self.subTest(getter=getter.__name__), self.assertRaises(VaultBoundaryViolation):
                    getter()
            # Loading a vault row decrypts its license key column: refused too.
            with self.assertRaises(VaultBoundaryViolation):
                Password.objects.get(pk=self.pw.pk)
            # Counting / existence checks read no secret column.
            self.assertEqual(Password.objects.filter(organization=self.org).count(), 1)
        # Outside the boundary everything reads as before.
        self.assertEqual(self.pw.get_password(), 'UnitSecret-9931')
        self.assertEqual(Password.objects.get(pk=self.pw.pk).get_license_key(), 'UNIT-LIC-9931')

    def test_personal_vault_refused_inside_the_boundary(self):
        user = User.objects.create_user('wp16-pv', password='pw')
        pv = PersonalVault(user=user, title='Mine')
        pv.set_content('PersonalUnit-9931')
        pv.save()
        with no_vault_decrypt('unit'), self.assertRaises(VaultBoundaryViolation):
            pv.get_content()
        self.assertEqual(pv.get_content(), 'PersonalUnit-9931')

    def test_integration_credentials_refused_inside_the_boundary(self):
        """151.15 least privilege (v3.17.NEXT): no prompt builder or provider
        call needs an integration credential (AI providers use the gateway's
        own sealed key), so they cannot be opened inside the boundary either.
        Loading the row is fine; opening its credentials is refused."""
        from integrations.models import RMMConnection
        conn = RMMConnection.objects.create(organization=self.org, provider_type='tactical_rmm', name='RMM',
                                            base_url='https://rmm.example.com')
        conn.set_credentials({'api_key': 'rk_unit_9931'})
        conn.save()
        with no_vault_decrypt('unit'):
            fresh = RMMConnection.objects.get(pk=conn.pk)
            with self.assertRaises(VaultBoundaryViolation):
                fresh.get_credentials()
        self.assertEqual(fresh.get_credentials().get('api_key'), 'rk_unit_9931')

    def test_scope_nests_and_resets(self):
        @vault_free('outer')
        def inner():
            with no_vault_decrypt('inner'):
                pass
            with self.assertRaises(VaultBoundaryViolation):
                self.pw.get_password()
        inner()
        self.assertEqual(self.pw.get_password(), 'UnitSecret-9931')

    def test_violation_log_carries_no_value(self):
        with self.assertLogs('vault.ai_boundary', level='WARNING') as logs:
            with self.assertRaises(VaultBoundaryViolation):
                check_outbound({'encrypted_password': 'UnitSecret-9931'}, where='unit')
        self.assertNotIn('UnitSecret-9931', '\n'.join(logs.output))


class ScrubPathTests(TestCase):
    """The scrub path performs no decrypt (patched getters raise) and refuses
    to run one even when something tries."""

    def setUp(self):
        self.org = Organization.objects.create(name='WP16 Scrub', slug='wp16-scrub')
        self.synthetic = seed_vault(self.org)

    def test_scrub_functions_never_decrypt(self):
        from psa_ai.services import secret_scrub
        with vault_getters_raise(), self.assertNumQueries(0):
            self.assertEqual(secret_scrub.org_secrets(self.org), [])
            out = secret_scrub.scrub_for_org(self.org, 'admin password: SynPw-STD-4417!x', 'plain text')
            secret_scrub.scrub('x', secrets=['ignored'])
        self.assertNotIn('SynPw-STD-4417!x', out[0])  # pattern net ("password: ...")
        self.assertEqual(out[1], 'plain text')

    def test_scrub_scope_refuses_a_decrypt(self):
        """A regression that matched stored values inside the scrub would
        raise instead of decrypting."""
        from psa_ai.services import secret_scrub
        pw = Password.objects.filter(organization=self.org).only('id', 'encrypted_password', 'organization',
                                                                  'record_uuid', 'crypto_version').first()

        class Regression:
            def subn(self, repl, text):
                return text.replace(pw.get_password(), '[X]'), 0
        with patch.object(secret_scrub, '_CREDENTIAL_PATTERNS', [(Regression(), '')]):
            with self.assertRaises(VaultBoundaryViolation):
                secret_scrub.scrub_for_org(self.org, 'any text')

    def test_policy_call_never_decrypts(self):
        from psa_ai.services import policy_call
        policy, profile = ai_policy(self.org)
        cap = _Capture('ok')
        with vault_getters_raise(), cap.patch():
            policy_call.complete_for_org(self.org, policy, profile, 'system', 'the ticket text')
        self.assertEqual(len(cap.prompts), 1)


class ChokepointTests(TestCase):
    """Outbound payloads that carry vault data never reach a provider."""

    def setUp(self):
        self.org = Organization.objects.create(name='WP16 Choke', slug='wp16-choke')
        self.policy, self.profile = ai_policy(self.org)
        pw = Password(organization=self.org, title='Choke')
        pw.set_password('ChokeSecret-1')
        pw.save()
        pw.set_license_key('CHOKE-LIC')
        pw.save()
        with connection.cursor() as cur:
            cur.execute('SELECT license_key FROM passwords WHERE id = %s', [pw.pk])
            self.cipher = cur.fetchone()[0]

    def test_policy_stack_refuses_vault_ciphertext(self):
        from psa_ai.services import policy_call
        cap = _Capture('ok')
        with cap.patch(), self.assertRaises(policy_call.ProviderFailed):
            policy_call.complete_for_org(self.org, self.policy, self.profile, 'system', f'data {self.cipher}')
        self.assertEqual(cap.prompts, [])

    def test_gateway_refusal_shape(self):
        from psa_ai.services import gateway
        cap = _Capture('ok')
        with cap.patch(), self.assertRaises(gateway.GatewayRefusal) as ctx:
            gateway.call_provider(self.profile, f'system {self.cipher}', 'user text')
        self.assertEqual(ctx.exception.code, 'vault_boundary')
        self.assertNotIn(self.cipher, ctx.exception.message)
        self.assertEqual(cap.prompts, [])

    def test_documentation_guard_refuses_vault_ciphertext(self):
        from core.models import SystemSetting
        ss = SystemSetting.get_settings()
        ss.psa_ai_enabled = True
        ss.save()
        from docs.services.ai_guard import GuardedProvider
        inner = SimpleNamespace(calls=[])
        inner.generate = lambda **kw: inner.calls.append(kw) or {'success': True, 'content': 'x'}
        guarded = GuardedProvider(inner, self.org, 'ollama')
        result = guarded.generate(system_prompt='s', user_prompt=f'Document this: {self.cipher}')
        self.assertFalse(result['success'])
        self.assertEqual(inner.calls, [])
        self.assertTrue(guarded.generate(system_prompt='s', user_prompt='How to reset a printer')['success'])

    def test_documentation_guard_provider_runs_without_vault_decrypt(self):
        from docs.services.ai_guard import GuardedProvider
        pw = Password.objects.only('id', 'encrypted_password', 'organization', 'record_uuid',
                                   'crypto_version').get(organization=self.org)

        class Sneaky:
            def generate(self, **kw):
                return {'success': True, 'content': pw.get_password()}
        result = GuardedProvider(Sneaky(), self.org, 'ollama').generate(system_prompt='s', user_prompt='x')
        self.assertFalse(result['success'])
        self.assertNotIn('ChokeSecret-1', json.dumps(result))

    def test_floor_plan_prompt_checked(self):
        from locations.services.ai_floor_plan_generator import AIFloorPlanGenerator
        calls = []
        provider = SimpleNamespace(generate=lambda *a, **kw: calls.append(a) or {'success': True, 'content': '{}'})
        gen = AIFloorPlanGenerator(provider=provider)
        gen._get_ai_design(f'Building notes {self.cipher}')
        self.assertEqual(calls, [])
        gen._get_ai_design('Two floors, 40 staff')
        self.assertEqual(len(calls), 1)


# ---------------------------------------------------------------------------
# entry points with synthetic vault data
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PolicyStackGeneratorTests(_LeakAssertions, TestCase):
    """Reply draft, triage, next actions and handoff wording: the ticket
    context builder plus the policy-stack call."""

    def setUp(self):
        from psa.tests._base import _make_msp_tech, _setup_seed
        from tech_access.testing import grant, make_ticket
        from assets.models import Asset
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = s.psa_ai_enabled = True
        s.save()
        self.org = Organization.objects.create(name='WP16 Drafts', slug='wp16-drafts')
        self.user = _make_msp_tech(User.objects.create_user('wp16-drafts', password='pw'))
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        grant(self.user, self.org, 'l3')
        self.ai = ai_policy(self.org)
        asset = Asset.objects.create(organization=self.org, name='Front desk PC', hostname='FRONTDESK-01',
                                     asset_type='desktop', notes='Next to reception')
        self.ticket = make_ticket(self.org, assigned_to=self.user, subject='Front desk PC cannot sign in',
                                  description='The receptionist cannot sign in this morning.',
                                  related_asset=asset)
        self.synthetic = seed_vault(self.org, asset=asset, owner=self.user)

    def test_no_vault_value_reaches_the_model(self):
        from psa_ai.services import action_generator, handoff_generator, reply_generator, triage_generator
        runs = {
            'reply': lambda: reply_generator.generate_reply_for_ticket(self.ticket, user=self.user),
            'triage': lambda: triage_generator.generate_triage_for_ticket(self.ticket, requested_by=self.user),
            'actions': lambda: action_generator.generate_actions_for_ticket(self.ticket, user=self.user),
            'handoff': lambda: handoff_generator.generate_handoff_wording(self.ticket, user=self.user),
        }
        for name, run in runs.items():
            cap = _Capture(json.dumps({'body': 'ok', 'confidence': 0.9, 'risk_level': 'low'}))
            with self.subTest(entry=name), vault_getters_raise(), cap.patch(), \
                    patch('psa_ai.services.policy_call.prepare_for_org', return_value=self.ai):
                failure = ''
                try:
                    run()
                except Exception as exc:  # noqa: BLE001 — output parsing is not under test
                    failure = repr(exc)
                self.assertEqual(len(cap.prompts), 1, f'{name}: {failure}')
                self.assertNoVaultValues(self.synthetic, *cap.prompts)
                self.assertIn('FRONTDESK-01', cap.prompts[0])  # non-vault context unchanged


class AnalyzeTicketTests(_LeakAssertions, _ta.AssistBase):
    """Analyze ticket: the evidence document, the queued job payload and the
    prompt the gateway sends."""

    def setUp(self):
        super().setUp()
        from assets.models import Asset
        asset = Asset.objects.create(organization=self.a, name='Front desk printer', hostname='PRN-01')
        self.ticket.related_asset = asset
        self.ticket.save()
        self.synthetic = seed_vault(self.a, asset=asset, owner=self.tech)

    def test_evidence_job_and_prompt_have_no_vault_values(self):
        with vault_getters_raise():
            job = self.start()
        self.assertNoVaultValues(self.synthetic, job.evidence)
        self.assertEqual(job.evidence['excluded']['vault_data'], 'never included')
        cap = _Capture(_ta.GOOD_RESULT)
        with vault_getters_raise(), cap.patch():
            r = self.infer(job, self.cheap)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNoVaultValues(self.synthetic, *cap.prompts)
        # The submission sent to the processor (a queued payload) carries none either.
        self.assertNoVaultValues(self.synthetic, *[c[3] for c in self.calls if c[3]])

    def test_tampered_queued_evidence_is_refused(self):
        job = self.start()
        evidence = dict(job.evidence, items=list(job.evidence['items']) + [{'id': 'E99', 'text': 'cs0r3$AAAA'}])
        type(job).objects.filter(pk=job.pk).update(evidence=evidence)
        from psa_ai.models import AnalysisRun
        from psa_ai.services import gateway
        run = AnalysisRun.objects.get(job=job, profile=self.cheap)
        cap = _Capture(_ta.GOOD_RESULT)
        with cap.patch(), patch('psa_ai.services.gateway.call_provider', wraps=gateway.call_provider):
            gateway.execute(run)
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        self.assertIn('vault boundary', run.error)
        self.assertEqual(cap.prompts, [])


class TroubleshootTests(_LeakAssertions, _tt.TroubleshootBase):
    def setUp(self):
        super().setUp()
        self.synthetic = seed_vault(self.a, asset=self.asset, owner=self.tech)

    def test_observations_and_prompts_have_no_vault_values(self):
        from psa_ai.models import TroubleshootSession
        with vault_getters_raise():
            r = self.start()
        self.assertEqual(r.status_code, 302, r.content[:300])
        session = TroubleshootSession.objects.get()
        self.assertNoVaultValues(self.synthetic, session.observations)
        self.assertTrue(self.calls)
        self.assertNoVaultValues(self.synthetic, *[c['system'] + c['user'] for c in self.calls])


class ResolutionTests(_LeakAssertions, _tr.ResolutionBase):
    def setUp(self):
        super().setUp()
        from assets.models import Asset
        asset = Asset.objects.create(organization=self.a, name='Front desk', hostname='FD-01')
        self.ticket.related_asset = asset
        self.ticket.save()
        self.synthetic = seed_vault(self.a, asset=asset, owner=self.tech)

    def test_resolution_prompt_has_no_vault_values(self):
        with vault_getters_raise():
            self.post_generate()
        self.assertNoVaultValues(self.synthetic, self.payload())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CustomerIntelligenceTests(_LeakAssertions, TestCase):
    def setUp(self):
        from customer360 import intelligence
        from customer360.models import CustomerProfile, IntelligenceSetting, LocationFacility
        from locations.models import Location
        from psa.tests._base import _make_msp_tech
        s = SystemSetting.get_settings()
        s.psa_ai_enabled = True
        s.save()
        IntelligenceSetting.objects.update_or_create(pk=1, defaults={'enabled': True})
        self.intelligence = intelligence
        self.org = Organization.objects.create(name='WP16 Intel', slug='wp16-intel')
        self.user = _make_msp_tech(User.objects.create_user('wp16-intel', password='pw'))
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER)
        CustomerProfile.objects.create(organization=self.org, industry='Logistics')
        self.loc = Location.objects.create(organization=self.org, name='HQ', street_address='1 Main', city='Spring',
                                           postal_code='1')
        fac = LocationFacility.objects.create(organization=self.org, location=self.loc, parking='Bay 4')
        self.policy, self.profile = ai_policy(self.org)
        self.synthetic = seed_vault(self.org, facility=fac, owner=self.user)

    def test_no_vault_value_in_any_intelligence_prompt(self):
        req = RequestFactory().post('/')
        req.user, req.is_staff_user, req.session = self.user, True, {}
        for kind in ('summary', 'onsite', 'gaps', 'question'):
            cap = _Capture('- ok')
            with self.subTest(kind=kind), vault_getters_raise(), cap.patch(), \
                    patch('psa_ai.permissions.has_capability', return_value=True), \
                    patch('psa_ai.services.policy_call.prepare_for_org', return_value=(self.policy, self.profile)):
                self.intelligence.run(req, self.org, kind, location=self.loc, question='What is at HQ?')
                self.assertNoVaultValues(self.synthetic, *cap.prompts)


class ThreatExposureDraftingTests(_LeakAssertions, TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='WP16 Threat', slug='wp16-threat')
        self.user = User.objects.create_superuser('wp16-threat', 'wp16t@x.test', 'pw')
        self.policy, self.profile = ai_policy(self.org)
        self.synthetic = seed_vault(self.org, owner=self.user)

    def test_facts_and_prompt_have_no_vault_values(self):
        from threat_exposure.ai import core, drafting
        cap = _Capture('{}')
        with vault_getters_raise(), cap.patch(), \
                patch('psa_ai.services.policy_call.prepare_for_org', return_value=(self.policy, self.profile)):
            data, _book = core.build_facts(self.user, self.org)
            system, user_text = core.prompt(drafting.TASK, data, drafting.SCHEMA)
            core.call(self.user, self.org, system, user_text)
        self.assertNoVaultValues(self.synthetic, *cap.prompts)


class AdvisorNarrativeTests(_LeakAssertions, __import__('advisor.tests', fromlist=['AdvisorBase']).AdvisorBase):
    def setUp(self):
        from advisor.tests import IN_WINDOW
        self.entry(self.a, IN_WINDOW[1], 6)
        self.run_advisor()
        self.finding = self.open_findings('service_without_charge').get()
        s = SystemSetting.get_settings()
        s.psa_ai_enabled = True
        s.save()
        self.policy, self.profile = ai_policy(self.a)
        self.synthetic = seed_vault(self.a, owner=self.manager)

    def test_narrative_prompt_has_no_vault_values(self):
        from advisor import ai
        cap = _Capture('Uncharged work: a $153.85 agreement.')
        with vault_getters_raise(), cap.patch(), \
                patch('psa_ai.permissions.has_capability', return_value=True), \
                patch('psa_ai.services.policy_call.prepare_for_org', return_value=(self.policy, self.profile)):
            ai.explain(self.finding, self.manager)
        self.assertNoVaultValues(self.synthetic, *cap.prompts)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, LLM_PROVIDER='anthropic',
                   ANTHROPIC_API_KEY='sk-ant-' + 'x' * 30)
class DocumentationAITests(_LeakAssertions, TestCase):
    def setUp(self):
        from assets.models import Asset
        from docs.models import Document
        s = SystemSetting.get_settings()
        s.psa_ai_enabled = True
        s.save()
        self.org = Organization.objects.create(name='WP16 Docs', slug='wp16-docs')
        self.user = User.objects.create_superuser('wp16-docs', 'wp16d@x.test', 'pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER)
        self.asset = Asset.objects.create(organization=self.org, name='SRV-DOCS', hostname='srv-docs',
                                          asset_type='server', notes='Primary file server')
        self.doc = Document.objects.create(organization=self.org, title='File server runbook', slug='fs-runbook',
                                           body='<p>Restart the share service, then check the queue.</p>')
        self.synthetic = seed_vault(self.org, asset=self.asset, document=self.doc, owner=self.user)
        self.sent = []
        sent = self.sent

        class Provider:
            def generate(self, system_prompt='', user_prompt='', **kw):
                sent.append(f'{system_prompt}\n{user_prompt}')
                return {'success': True, 'content': '<h1>Doc</h1><p>ok</p>'}
        p = patch('docs.services.ai_documentation_generator.get_llm_provider', return_value=Provider())
        p.start()
        self.addCleanup(p.stop)

    def test_asset_documentation_and_review_prompts(self):
        c = Client()
        c.force_login(self.user)
        s = c.session
        s['current_organization_id'] = self.org.pk
        s['2fa_prompted'] = True
        s.save()
        with vault_getters_raise(), \
                patch('docs.services.llm_providers.is_llm_configured', return_value=(True, 'anthropic')):
            r = c.post(f'/assets/{self.asset.pk}/ai-doc/', json.dumps({'template_type': 'general'}),
                       content_type='application/json')
            from docs.services.ai_documentation_generator import AIDocumentationGenerator
            AIDocumentationGenerator(organization=self.org).review_imported_document(self.doc.title, self.doc.body)
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(len(self.sent), 2)
        self.assertNoVaultValues(self.synthetic, *self.sent)
        self.assertIn('srv-docs', self.sent[0])  # the asset allowlist is unchanged


class FloorPlanTests(_LeakAssertions, TestCase):
    def test_floor_plan_prompt_has_no_vault_values(self):
        from locations.services.ai_floor_plan_generator import AIFloorPlanGenerator
        org = Organization.objects.create(name='WP16 Floor', slug='wp16-floor')
        synthetic = seed_vault(org)
        sent = []
        provider = SimpleNamespace(generate=lambda s, u, **kw: sent.append(f'{s}\n{u}') or
                                   {'success': True, 'content': 'no design'})
        gen = AIFloorPlanGenerator(provider=provider)
        with vault_getters_raise():
            prompt = gen._build_design_prompt(building_name='HQ', width_feet=100, length_feet=80, num_employees=20,
                                              departments=[], include_network=True, include_security=True,
                                              additional_requirements='')
            gen._get_ai_design(prompt)
        self.assertNoVaultValues(synthetic, *sent)


# ---------------------------------------------------------------------------
# diagnostic / support payloads
# ---------------------------------------------------------------------------

@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SupportPayloadTests(_LeakAssertions, TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='WP16 Support', slug='wp16-support')
        self.user = User.objects.create_user('wp16-support', 'wp16s@x.test', 'pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER)
        self.synthetic = seed_vault(self.org, owner=self.user)
        self.c = Client()
        self.c.force_login(self.user)
        s = self.c.session
        s['current_organization_id'] = self.org.pk
        s['2fa_prompted'] = True
        s.save()

    def test_bug_report_payload(self):
        from urllib.parse import unquote_plus
        with vault_getters_raise():
            r = self.c.post('/core/report-bug/', {'title': 'Login page slow',
                                                  'description': 'It is slow. admin password: SynPw-STD-4417!x',
                                                  'steps_to_reproduce': 'Open the login page'})
        self.assertEqual(r.status_code, 200, r.content[:300])
        body = unquote_plus(r.json()['github_url'])
        self.assertNoVaultValues(self.synthetic, body)

    def test_bug_report_with_vault_ciphertext_refused(self):
        with connection.cursor() as cur:
            # A row that has one (row order without ORDER BY differs between databases).
            cur.execute("SELECT license_key FROM passwords WHERE organization_id = %s AND license_key <> '' "
                        'ORDER BY id LIMIT 1', [self.org.pk])
            cipher = cur.fetchone()[0]
        r = self.c.post('/core/report-bug/', {'title': 'x', 'description': f'value {cipher}'})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn(cipher, r.content.decode())

    def test_root_key_file_never_in_archives(self):
        """Backups, off-host archives and upgrade snapshots exclude the root
        key file (vault.keystore.is_excluded_path, archive tests in
        vault.tests_keystore); the configured key path is excluded here."""
        from django.conf import settings
        from vault import keystore
        path = getattr(settings, 'VAULT_ROOT_KEY_FILE', '') or ''
        if path:
            self.assertTrue(keystore.is_excluded_path(path))
        self.assertTrue(all(keystore.is_excluded_path(p) for p in keystore.backup_excluded_paths()))
