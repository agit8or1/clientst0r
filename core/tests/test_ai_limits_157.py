"""157.9: one switch, one set of limits and an audit entry for every AI request
to the install-wide provider (documentation, floor plans, receipts, page import)."""
import json
import os
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import AnonymousUser, User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from core import ai_abuse_control as aac
from core.models import Organization, SystemSetting
from docs.services import ai_guard
from psa.tests._base import TEST_MIDDLEWARE
from psa_ai.models import AIModelProfile, AIUsageBucket
from psa_ai.services import guardrails


class FakeProvider:
    def __init__(self, usage=None):
        self.usage, self.calls = usage, 0

    def get_model_name(self):
        return 'fake-1'

    def generate(self, system_prompt='', user_prompt='', **kwargs):
        self.calls += 1
        out = {'success': True, 'content': 'answer'}
        return {**out, 'usage': self.usage} if self.usage else out

    def extract_receipt_fields(self, image_bytes, image_mime='image/jpeg', hint=None):
        self.calls += 1
        return {'success': True, 'extracted': {'vendor': 'Shell', 'raw_text': 'SHELL'}}


class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.org = Organization.objects.create(name='Limit Co', slug='limit-157')
        self.user = User.objects.create_user('limit-157', password='pw', is_staff=True, is_superuser=True)
        self.set(psa_ai_enabled=True)

    def set(self, **values):
        ss = SystemSetting.get_settings()
        for k, v in values.items():
            setattr(ss, k, v)
        ss.save()

    def guard(self, provider, feature=ai_guard.DOCS_FEATURE, org=None):
        return ai_guard.GuardedProvider(provider, org or self.org, 'openai', user=self.user, feature=feature)

    def rows(self):
        return AuditLog.objects.filter(object_type='ai_request').order_by('pk')


class GuardLimitTests(_Base):
    def test_a_request_is_counted_and_audited_without_its_text(self):
        p = FakeProvider({'input_tokens': 120, 'output_tokens': 30})
        self.assertTrue(self.guard(p).generate('sys', 'the private runbook text')['success'])
        for scope in ('org', 'user'):
            row = AIUsageBucket.objects.get(scope=scope)
            self.assertEqual((row.input_tokens, row.output_tokens, row.generations), (120, 30, 1))
        entry = self.rows().get()
        self.assertEqual((entry.user, entry.organization, entry.success), (self.user, self.org, True))
        self.assertEqual((entry.extra_data['provider'], entry.extra_data['model'], entry.extra_data['input_tokens']),
                         ('openai', 'fake-1', 120))
        self.assertNotIn('private runbook', json.dumps([entry.description, entry.object_repr, entry.extra_data]))

    def test_the_master_switch_stops_every_feature(self):
        self.set(psa_ai_enabled=False)
        p = FakeProvider()
        self.assertTrue(self.guard(p).generate('s', 'u')['refused'])
        self.assertTrue(self.guard(p, ai_guard.RECEIPT_FEATURE).extract_receipt_fields(b'x')['refused'])
        self.assertEqual(p.calls, 0)
        self.assertEqual(self.rows().filter(success=False).count(), 2)

    @override_settings(AI_MAX_PROMPT_LENGTH=2000)
    def test_an_oversized_text_is_not_sent(self):
        p = FakeProvider()
        self.assertIn('too long', self.guard(p).generate('s', 'x' * 2001)['error'])
        self.assertEqual(p.calls, 0)

    def test_the_customers_and_the_users_token_budget(self):
        for field in ('psa_ai_daily_token_limit', 'psa_ai_per_user_daily_limit'):
            with self.subTest(field=field):
                AIUsageBucket.objects.all().delete()
                self.set(psa_ai_daily_token_limit=0, psa_ai_per_user_daily_limit=0)
                self.set(**{field: 6000})
                p = FakeProvider({'input_tokens': 3000, 'output_tokens': 0})
                self.assertTrue(self.guard(p).generate('s', 'u', max_tokens=2500)['success'])
                self.assertIn('token budget', self.guard(p).generate('s', 'u', max_tokens=3500)['error'])
                self.assertEqual(p.calls, 1)

    def test_known_prices_count_towards_the_spend_cap(self):
        AIModelProfile.objects.create(name='p', provider='openai', model='fake-1', credential_owner='msp',
                                      input_price_per_1k=10000, output_price_per_1k=0)
        self.guard(FakeProvider({'input_tokens': 2000, 'output_tokens': 5})).generate('s', 'u')
        stats = aac.get_ai_usage_stats(self.user, self.org)
        self.assertEqual((stats['user']['spend_used'], stats['organization']['spend_used']), (2.0, 2.0))

    def test_imported_documents_still_fit(self):
        from django.conf import settings
        from docs.services.document_import import MAX_EXTRACTED_CHARS
        self.assertGreater(settings.AI_MAX_PROMPT_LENGTH, MAX_EXTRACTED_CHARS + 10000)


class DailyTotalTests(_Base):
    def test_tokens_add_up_over_the_day(self):
        guardrails.record_usage(self.org, self.user, 100, 10)
        guardrails.record_usage(self.org, self.user, 200, 20)
        self.assertEqual(sorted(AIUsageBucket.objects.values_list('scope', 'input_tokens', 'output_tokens')),
                         [('org', 300, 30), ('user', 300, 30)])

    def test_a_users_cap_is_the_sum_over_customers(self):
        other = Organization.objects.create(name='Other', slug='limit-157-b')
        guardrails.record_usage(self.org, self.user, 600, 0)
        guardrails.record_usage(other, self.user, 600, 0)
        self.assertTrue(guardrails.quota_exceeded(self.org, self.user, 1, 0, 1000)[0])
        self.assertFalse(guardrails.quota_exceeded(self.org, self.user, 1, 1000, 0)[0])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class BurstTests(_Base):
    def request(self, method='post', user=None, **headers):
        r = getattr(RequestFactory(), method)(reverse('docs:ai_generate'), **headers)
        r.user, r.current_organization = user or self.user, self.org
        return r

    def test_requests_per_minute(self):
        self.set(psa_ai_per_user_rate_per_min=2)
        mw = aac.AIAbuseControlMiddleware(lambda r: HttpResponse('ok'))
        self.assertEqual([mw(self.request()).status_code for _ in range(4)], [200, 200, 429, 429])
        other = User.objects.create_user('limit-157-c')
        self.assertEqual(mw(self.request(user=other)).status_code, 200)
        self.assertEqual(mw(self.request('get')).status_code, 200)   # reading a page is no AI request

    def test_a_refusal_by_the_view_is_not_counted_and_a_failure_is(self):
        for status, counted in ((400, 0), (302, 1), (502, 2)):
            aac.AIAbuseControlMiddleware(lambda r, s=status: HttpResponse(status=s))(self.request())
            self.assertEqual(aac.get_ai_usage_stats(self.user)['user']['requests_used'], counted, status)

    def test_a_form_gets_text_and_a_script_json(self):
        self.set(psa_ai_per_user_rate_per_min=1)
        mw = aac.AIAbuseControlMiddleware(lambda r: HttpResponse('ok'))
        mw(self.request())
        self.assertIn('error', json.loads(mw(self.request()).content))
        self.assertEqual(mw(self.request(HTTP_ACCEPT='text/html')).content.decode(), aac.BURST_MESSAGE)


class ReceiptSwitchTests(_Base):
    """Google Cloud Vision follows the switch and the limits as well."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {'OCR_PROVIDER': 'cloudvision'})
        env.start()
        self.addCleanup(env.stop)
        vision = mock.patch('api_mobile.views_ocr._run_ocr_cloudvision', return_value='SHELL\nTotal: $5.00')
        self.vision = vision.start()
        self.addCleanup(vision.stop)
        self.request = SimpleNamespace(user=self.user, _request=SimpleNamespace())

    def post(self):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from api_mobile.views_ocr import ocr_receipt_view
        r = APIRequestFactory().post('/x', {'photo': SimpleUploadedFile('r.jpg', b'x', content_type='image/jpeg')})
        r.user = AnonymousUser()
        force_authenticate(r, self.user)
        return ocr_receipt_view(r)

    def test_nothing_is_sent_while_ai_is_off(self):
        from api_mobile.views_receipts import _extract_with_llm
        self.set(psa_ai_enabled=False)
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(_extract_with_llm(b'x', request=self.request), ('', {}))
        self.vision.assert_not_called()

    def test_with_ai_on_it_is_sent_counted_and_audited(self):
        self.assertEqual(self.post().status_code, 200)
        self.vision.assert_called_once()
        self.assertEqual(self.rows().get().extra_data['provider'], 'google_cloud_vision')
        self.assertEqual(aac.get_ai_usage_stats(self.user)['user']['requests_used'], 1)

    @override_settings(AI_MAX_DAILY_REQUESTS_PER_USER=1)
    def test_a_token_client_is_held_to_the_daily_limit(self):
        from api_mobile.views_receipts import _extract_with_llm
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.post().status_code, 429)
        self.assertEqual(_extract_with_llm(b'x', request=self.request), ('', {}))
        self.vision.assert_called_once()


class OtherFeatureTests(_Base):
    def test_a_refused_floor_plan_is_not_replaced_by_the_basic_design(self):
        from locations.services.ai_floor_plan_generator import AIFloorPlanGenerator
        self.set(psa_ai_per_user_daily_limit=10)
        p = FakeProvider()
        gen = AIFloorPlanGenerator(provider=self.guard(p, ai_guard.FLOOR_PLAN_FEATURE))
        with self.assertRaises(ai_guard.AIRequestRefused):
            gen.generate_floor_plan('HQ', 50, 40)
        self.assertEqual(p.calls, 0)

    def test_property_import_is_limited_and_audited(self):
        from locations.services.property_url_importer import PropertyURLImporter
        with mock.patch('core.ai_config.get', side_effect=lambda k: 'k'), mock.patch('anthropic.Anthropic'):
            imp = PropertyURLImporter(self.org, self.user)
        imp.client.messages.create.return_value = SimpleNamespace(
            content=[SimpleNamespace(text='{"year_built": 1995}')],
            usage=SimpleNamespace(input_tokens=50, output_tokens=5))
        self.assertEqual(imp._extract_with_ai('<p>1995</p>', 'https://example.test/')['year_built'], 1995)
        self.assertEqual(self.rows().get().extra_data['input_tokens'], 50)
        self.set(psa_ai_enabled=False)
        with self.assertRaises(ai_guard.AIRequestRefused):
            imp._extract_with_ai('<p>1995</p>', 'https://example.test/')
        self.assertEqual(imp.client.messages.create.call_count, 1)

    def test_no_other_code_calls_the_provider_directly(self):
        """A new caller has to go through docs.services.ai_guard (or be reviewed and listed here)."""
        import re
        from pathlib import Path
        from django.conf import settings
        known = {'docs/services/llm_providers.py', 'docs/services/ai_guard.py', 'docs/services/ai_documentation_generator.py',
                 'locations/services/property_url_importer.py', 'core/settings_views/ai.py',
                 'core/services/api_key_validator.py'}
        call = re.compile(r'\bget_(?:configured|llm)_provider\(|\banthropic_client_kwargs\(|\banthropic\.Anthropic\(')
        root, found = Path(settings.BASE_DIR), set()
        apps = [d for d in root.iterdir() if (d / '__init__.py').is_file()]
        for app in apps:
            for f in app.rglob('*.py'):
                rel = f.relative_to(root).as_posix()
                if 'test' in rel or '/migrations/' in rel:
                    continue
                code = re.sub(r'"""[\s\S]*?"""|#.*', '', f.read_text(encoding='utf-8'))
                if call.search(code):
                    found.add(rel)
        self.assertEqual(found - known, set())
