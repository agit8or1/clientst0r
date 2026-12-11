"""Scan findings in integration providers (117.14): QBO query literals are
fully escaped, and ITFlow errors never log or show the API key."""
import json
from unittest import mock

from django.test import SimpleTestCase

from integrations.providers.accounting.quickbooks_online import _qbo_literal
from integrations.providers.base import ProviderError
from integrations.providers.itflow import ITFlowProvider, _redacted_url


class QboLiteralTests(SimpleTestCase):
    def test_quote_and_backslash_are_escaped(self):
        self.assertEqual(_qbo_literal("O'Brien"), "O\\'Brien")
        self.assertEqual(_qbo_literal('a\\b'), 'a\\\\b')

    def test_trailing_backslash_cannot_close_the_literal(self):
        out = _qbo_literal("x\\' or DisplayName > '")
        # Every quote in the output is preceded by an odd number of backslashes.
        for i, ch in enumerate(out):
            if ch == "'":
                n, j = 0, i - 1
                while j >= 0 and out[j] == '\\':
                    n, j = n + 1, j - 1
                self.assertEqual(n % 2, 1, out)


class ItflowRedactionTests(SimpleTestCase):
    def _provider(self):
        p = ITFlowProvider.__new__(ITFlowProvider)
        p.credentials = {'api_key': 'SECRET-KEY-123'}
        return p

    def test_redacted_url_drops_query(self):
        self.assertEqual(_redacted_url('https://itflow.example/api/v1/clients/read.php?api_key=SECRET'),
                         'https://itflow.example/api/v1/clients/read.php')

    def test_invalid_json_error_does_not_log_key_or_body(self):
        resp = mock.Mock(status_code=200, url='https://itflow.example/api?api_key=SECRET-KEY-123',
                         content=b'<html>customer secret data</html>', text='<html>customer secret data</html>')
        resp.json.side_effect = json.JSONDecodeError('x', 'y', 0)
        with self.assertLogs('integrations', level='ERROR') as logs, \
                self.assertRaises(ProviderError) as ctx:
            self._provider()._safe_json(resp)
        joined = '\n'.join(logs.output)
        self.assertNotIn('SECRET-KEY-123', joined)
        self.assertNotIn('customer secret data', joined)
        self.assertNotIn('SECRET-KEY-123', str(ctx.exception))

    def test_empty_response_error_does_not_show_key(self):
        resp = mock.Mock(status_code=404, url='https://itflow.example/api?api_key=SECRET-KEY-123', content=b'')
        with self.assertRaises(ProviderError) as ctx:
            self._provider()._safe_json(resp)
        self.assertNotIn('SECRET-KEY-123', str(ctx.exception))
