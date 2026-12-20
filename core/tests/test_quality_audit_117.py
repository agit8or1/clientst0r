"""Regression tests for the 2026-12-16 code-quality audit (roadmap 117.130–117.139).

Each class pins one corrected warning class: the security.W003 replacement
check, deprecated naive UTC timestamps, local-date (not UTC-date) day
boundaries, literal bidi characters in sanitising patterns, and the CI step
that keeps the corrected ruff rules at zero in production code.
"""
import re
import warnings
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

ROOT = Path(settings.BASE_DIR)

# 03:00 UTC on 16 December is 22:00 on 15 December in America/New_York (the
# configured TIME_ZONE): the UTC date and the local date differ.
EVENING_UTC = datetime(2026, 12, 16, 3, 0, tzinfo=dt_timezone.utc)
LOCAL_DAY = date(2026, 12, 15)


class CsrfMiddlewareCheckTests(SimpleTestCase):
    """117.134: security.W003 always fired (it matches Django's own CSRF
    middleware path only); core.E052 accepts the configured subclass and
    fails when no CSRF middleware is configured at all."""

    def test_w003_silenced_and_replaced(self):
        self.assertEqual(settings.SILENCED_SYSTEM_CHECKS, ['security.W003'])
        from django.core.checks import registry
        from core.security_checks import check_csrf_middleware
        self.assertIn(check_csrf_middleware, registry.registry.get_checks(include_deployment_checks=False))

    def test_configured_subclass_passes(self):
        from core.security_checks import check_csrf_middleware
        self.assertIn('core.csrf_middleware.MultiDomainCsrfViewMiddleware', settings.MIDDLEWARE)
        self.assertEqual(check_csrf_middleware(), [])

    def test_django_middleware_passes(self):
        from core.security_checks import check_csrf_middleware
        with override_settings(MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware']):
            self.assertEqual(check_csrf_middleware(), [])

    def test_missing_csrf_middleware_is_an_error(self):
        from django.core.checks import ERROR
        from core.security_checks import check_csrf_middleware
        with override_settings(MIDDLEWARE=['django.middleware.common.CommonMiddleware', 'no.such.Middleware']):
            problems = check_csrf_middleware()
        self.assertEqual([p.id for p in problems], ['core.E052'])
        self.assertEqual(problems[0].level, ERROR)


class AwareUtcTimestampTests(SimpleTestCase):
    """117.132: datetime.utcnow() is deprecated (DeprecationWarning on 3.12+)
    and returns a naive value; the protocol timestamps keep their exact form."""

    def test_rem0te_timestamps_without_deprecation(self):
        from integrations import ticket_rmm
        from integrations.rem0te import pairing
        for fn in (pairing._now, ticket_rmm._now):
            with warnings.catch_warnings():
                warnings.simplefilter('error', DeprecationWarning)
                value = fn()
            self.assertRegex(value, r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
            parsed = datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt_timezone.utc)
            self.assertLess(abs((datetime.now(dt_timezone.utc) - parsed).total_seconds()), 5)

    def test_halo_token_cache_compares_aware_times(self):
        from integrations.providers.halo import HaloPSAProvider
        p = HaloPSAProvider.__new__(HaloPSAProvider)
        p._access_token = 'cached'
        p._token_expires_at = datetime.now(dt_timezone.utc) + timedelta(minutes=5)
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            self.assertEqual(p._get_access_token(), 'cached')


@mock.patch('django.utils.timezone.now', return_value=EVENING_UTC)
class LocalDayBoundaryTests(TestCase):
    """117.132: day boundaries use the configured TIME_ZONE's date
    (timezone.localdate(), as the other ~250 call sites do), not the UTC
    date, which runs a day ahead every evening."""

    def test_localdate_differs_from_utc_date_in_the_evening(self, _now):
        from django.utils import timezone
        self.assertEqual(timezone.localdate(), LOCAL_DAY)
        self.assertNotEqual(timezone.now().date(), LOCAL_DAY)

    def test_restore_test_form_initial_and_future_check(self, _now):
        from backup_monitoring.forms import RestoreTestForm
        from backup_monitoring.models import ProtectedSystem
        from core.models import Organization
        orgs, systems = Organization.objects.all(), ProtectedSystem.objects.none()
        self.assertEqual(RestoreTestForm(orgs=orgs, systems=systems).fields['tested_on'].initial, LOCAL_DAY)
        tomorrow = RestoreTestForm({'tested_on': (LOCAL_DAY + timedelta(days=1)).isoformat()},
                                   orgs=orgs, systems=systems)
        self.assertIn('cannot be dated in the future', str(tomorrow.errors.get('tested_on')))
        today = RestoreTestForm({'tested_on': LOCAL_DAY.isoformat()}, orgs=orgs, systems=systems)
        self.assertNotIn('cannot be dated in the future', str(today.errors.get('tested_on')))

    def test_ai_usage_bucket_uses_local_day(self, _now):
        from core.models import Organization
        from psa_ai.models import AIUsageBucket
        from psa_ai.services.guardrails import record_usage
        org = Organization.objects.create(name='Quality audit', slug='quality-audit')
        user = get_user_model().objects.create_user('qa117', password='pw', email='qa117@example.com')
        record_usage(org, user, 10, 5)
        self.assertEqual(set(AIUsageBucket.objects.values_list('day', flat=True)), {LOCAL_DAY})


class InvisibleCharacterPatternTests(SimpleTestCase):
    """117.135: the sanitising patterns are written with \\u escapes instead of
    literal bidi/zero-width characters (PLE2502) and still strip them."""

    def test_patterns_still_strip_invisible_characters(self):
        from integrations.rem0te.jobs import _REM0TE_CLEAN
        from psa_ai.services.guardrails import sanitize_input
        sample = 'a\u200bb\u202ec\u2066d\u2069e'
        self.assertEqual(_REM0TE_CLEAN.sub('', sample), 'abcde')
        self.assertEqual(sanitize_input(sample + '\ufeff'), 'abcde')

    def test_no_literal_bidi_characters_in_the_sources(self):
        bidi = re.compile('[\u202a-\u202e\u2066-\u2069]')
        for rel in ('integrations/rem0te/jobs.py', 'psa_ai/services/guardrails.py'):
            self.assertIsNone(bidi.search((ROOT / rel).read_text(encoding='utf-8')), rel)


class CorrectnessRuleGateTests(SimpleTestCase):
    """117.131: CI keeps the corrected rule set at zero in production code."""

    def test_security_workflow_runs_the_correctness_rules(self):
        sec = (ROOT / '.github' / 'workflows' / 'security.yml').read_text()
        self.assertIn('ruff check --isolated --select F811,F601,F632,PLE2502,DTZ003,B006 --no-cache', sec)
        step = sec.split('Correctness rules in production code', 1)[1].split('- name:', 1)[0]
        self.assertNotIn('--exit-zero', step)
        self.assertNotIn('continue-on-error', step)


class ClosedHandleTests(SimpleTestCase):
    """117.133: the Office CA bundle reads certifi's file without leaving the
    handle to the garbage collector (no ResourceWarning)."""

    def test_office_ca_bundle_closes_certifi_file(self):
        import gc
        from types import SimpleNamespace
        from office.net import _Trust
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', ResourceWarning)
            trust = _Trust(SimpleNamespace(verify_tls=True, ca_bundle='-----BEGIN CERTIFICATE-----\nX\n'))
            try:
                gc.collect()
                text = Path(trust.value).read_text()
            finally:
                trust.close()
        self.assertIn('-----BEGIN CERTIFICATE-----\nX', text)
        self.assertGreater(len(text), 1000, 'the certifi bundle comes first')
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])


class DetachedChildTests(SimpleTestCase):
    """117.130: a detached child (upgrade rehearsal, mobile build) is kept by
    core.detached until it exits, so dropping the caller's reference emits no
    "subprocess N is still running" ResourceWarning, and finished children
    are reaped by the next spawn."""

    def test_no_warning_and_reaped(self):
        import gc
        import subprocess
        import sys

        from core import detached
        before = detached.reap()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            proc = detached.spawn([sys.executable, '-c', 'import time; time.sleep(0.3)'],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, start_new_session=True)
            pid = proc.pid
            del proc
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])
        kept = [p for p in detached._children if p.pid == pid]
        self.assertEqual(len(kept), 1)
        kept[0].wait(timeout=10)
        self.assertEqual(detached.reap(), before)
        self.assertFalse([p for p in detached._children if p.pid == pid])

    def test_rehearsal_start_uses_it(self):
        import inspect

        from core.upgrade import rehearsal
        self.assertIn('detached.spawn(', inspect.getsource(rehearsal.start_background))


class TestStaticRootTests(SimpleTestCase):
    """117.130: the test runner creates a missing STATIC_ROOT, so WhiteNoise
    no longer warns "No directory at: .../static_collected/"."""

    def test_created_when_missing(self):
        import tempfile

        from core.testing_runner import _ensure_static_root
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'static_collected'
            with override_settings(STATIC_ROOT=root):
                _ensure_static_root()
                _ensure_static_root()   # idempotent
            self.assertTrue(root.is_dir())

    def test_test_environment_has_it(self):
        self.assertTrue(Path(settings.STATIC_ROOT).is_dir())
