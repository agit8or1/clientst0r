"""Code-scanning triage outside the 117.80 pass (roadmap 117.83).

Form, server and stored text is no longer parsed as markup in the patch-panel
preview, the SMS credential check and the contract editor; the ITFlow request
log line never carries the API key; the dependency-remediation version check
and the cross-peer model stub's reference pattern match in linear time.
"""
import importlib.util
import logging
import re
import time
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase

ROOT = Path(__file__).resolve().parents[2]


def _read(rel):
    return (ROOT / rel).read_text()


class PreviewTextIsNotMarkupTests(SimpleTestCase):

    def test_patch_panel_preview_sets_the_prefix_as_text(self):
        text = _read('templates/monitoring/patch_panel_quick_create.html')
        script = text[text.index('function updatePreview'):]
        self.assertNotIn('innerHTML', script)
        self.assertNotIn('${prefix}', text)
        self.assertIn('node.textContent = text', text)

    def test_sms_check_builds_alerts_with_text_content(self):
        text = _read('templates/core/settings_sms.html')
        script = text[text.index('<script'):]
        for m in re.finditer(r'innerHTML\s*=\s*([^;]*);', script):
            self.assertNotIn('${', m.group(1), m.group(0))
            self.assertNotIn(' + ', m.group(1), m.group(0))
        self.assertIn('createTextNode', script)
        for value in ('provider', 'data.message', 'error.message'):
            self.assertNotRegex(script, r'innerHTML[^;]*' + re.escape(value), value)

    def test_contract_editor_loads_the_body_through_the_quill_clipboard(self):
        text = _read('static/js/contract-builder.js')
        self.assertNotIn('holder.innerHTML', text)
        self.assertIn('quill.clipboard.convert({ html: (ta.value', text)


class ITFlowRequestLogTests(SimpleTestCase):

    def test_debug_line_has_no_api_key(self):
        from integrations.providers import base
        from integrations.providers.itflow import ITFlowProvider
        provider = ITFlowProvider.__new__(ITFlowProvider)
        provider.base_url = 'https://itflow.example'
        provider.credentials = {'api_key': 'KEY-117-83-not-for-logs'}
        with mock.patch.object(base.BaseProvider, '_make_request', return_value='ok') as parent, \
                self.assertLogs('integrations', level=logging.DEBUG) as logs:
            self.assertEqual(provider._make_request('GET', '/clients/read.php'), 'ok')
        # The request itself still authenticates with the key.
        self.assertIn('api_key=KEY-117-83-not-for-logs', parent.call_args[0][1])
        joined = '\n'.join(logs.output)
        self.assertIn('/api/v1/clients/read.php', joined)
        self.assertNotIn('KEY-117-83', joined)
        self.assertNotIn('api_key', joined)


class LinearPatternTests(SimpleTestCase):

    def test_remediation_version_check(self):
        from core.security_views import _VERSION_RE, _safe_package_and_version
        for ok in ('1', '1.0', '2.31.0', '1.0rc1', '2.0.0.post1', '1.0+local', '3.2.1-1', '2024.12.1'):
            self.assertEqual(_safe_package_and_version('pkg', ok), ('pkg', ok))
        for bad in ('', 'v1', '1..0', '.1', '1.0 --index-url', '1.0;x', '1.0/2', '1' * 200):
            with self.assertRaises(ValueError, msg=bad):
                _safe_package_and_version('pkg', bad)
        with self.assertRaises(ValueError):
            _safe_package_and_version('p' * 200, '1.0')
        start = time.monotonic()
        self.assertIsNone(_VERSION_RE.match('0' + '.0' * 20000 + '!'))
        self.assertLess(time.monotonic() - start, 1.0)

    def test_cross_peer_stub_reference_pattern(self):
        path = ROOT / 'scripts' / 'e2e' / 'cross_peer' / 'llm_stub.py'
        spec = importlib.util.spec_from_file_location('llm_stub_117_83', path)
        stub = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stub)
        self.assertEqual(stub.REF.findall('see [ticket:12#body] and [endpoint:abc]'),
                         ['ticket:12#body', 'endpoint:abc'])
        start = time.monotonic()
        self.assertEqual(stub.REF.findall('[ticket:' * 20000), [])
        self.assertLess(time.monotonic() - start, 1.0)


class LaterFindingsTests(TestCase):
    """Results from code merged after the 117.80 scan, fixed in the same pass."""

    def test_service_desk_loading_line_sets_the_number_as_text(self):
        text = _read('static/js/service_desk.js')
        self.assertNotIn("Loading ' + number", text.replace("createTextNode(' Loading ' + number", ''))
        self.assertIn("createTextNode(' Loading ' + number", text)

    def test_ticket_short_forms_still_match_in_linear_time(self):
        from core.search_aliases import ticket_number
        for q, n in (('#123', 123), ('T-123', 123), ('t123', 123), ('ticket 123', 123), ('ticket # 7', 7),
                     ('PSA-0042', 42), ('  123  ', 123), ('tkt-5', 5)):
            self.assertEqual(ticket_number(q), n, q)
        for q in ('', 'abc', 'ticket', '0', '1234567', 'ticket 12 x', ' ' * 5000 + '1x'):
            self.assertIsNone(ticket_number(q), q[:20])
        start = time.monotonic()
        self.assertIsNone(ticket_number('ticket' + ' ' * 50000 + 'x'))
        self.assertLess(time.monotonic() - start, 1.0)

    def test_source_health_failure_logs_the_connection_id_only(self):
        from events import source_health_store

        class Conn:
            pk = 8317

            def __str__(self):
                return 'conn-text-117-83'

        with mock.patch.object(source_health_store, '_row_for', side_effect=RuntimeError('x')), \
                self.assertLogs(source_health_store.logger, level=logging.ERROR) as logs:
            self.assertIsNone(source_health_store.record_collection(Conn(), 'poll', mock.Mock()))
        joined = '\n'.join(logs.output)
        self.assertIn('8317', joined)
        self.assertNotIn('conn-text-117-83', joined)
