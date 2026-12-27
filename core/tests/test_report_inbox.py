"""The daily security report check (scripts/security/report_inbox.py)."""
import importlib.util
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

_spec = importlib.util.spec_from_file_location(
    'report_inbox', Path(settings.BASE_DIR) / 'scripts/security/report_inbox.py')
inbox = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inbox)

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)


def ago(**kw):
    return NOW - timedelta(**kw)


class ReportInboxTests(SimpleTestCase):
    def state(self, comments, author='reporter'):
        return inbox.classify(author, ago(days=20), comments, 'owner', NOW)[0]

    def test_who_is_waiting(self):
        self.assertEqual(self.state([]), 'answer')
        self.assertEqual(self.state([('reporter', ago(days=3))]), 'answer')
        self.assertEqual(self.state([('owner', ago(days=2))]), 'ok')
        self.assertEqual(self.state([('owner', ago(days=2)), ('reporter', ago(days=1))]), 'answer')
        self.assertEqual(self.state([('reporter', ago(days=9)), ('owner', ago(days=8))]), 'update')
        self.assertEqual(self.state([], author='owner'), 'ok')

    def test_reports_are_collected(self):
        old = ago(days=5).isoformat()
        pages = {
            'security-advisories?': [
                {'ghsa_id': 'GHSA-a', 'state': 'triage', 'summary': 'One', 'author': {'login': 'r'}, 'created_at': old},
                {'ghsa_id': 'GHSA-b', 'state': 'published', 'summary': 'Two', 'author': {'login': 'r'}, 'created_at': old}],
            'issues?': [
                {'number': 1, 'title': 'Security advisory unanswered', 'user': {'login': 'r'}, 'created_at': old},
                {'number': 2, 'title': 'Button colour', 'user': {'login': 'r'}, 'created_at': old}]}

        def gh(path):
            return next((v for k, v in pages.items() if k in path), [])
        with mock.patch.object(inbox, 'gh', gh):
            lines, watched = inbox.collect('owner/repo', NOW)
        self.assertEqual(watched, 2)
        self.assertEqual([x.split(',')[0] for x in lines], ['ANSWER OVERDUE: #1', 'ANSWER OVERDUE: GHSA-a'])

    def test_a_failed_check_is_not_an_empty_one(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(
                inbox, 'gh', side_effect=subprocess.CalledProcessError(1, 'gh')), mock.patch('sys.stdout'):
            out = Path(d) / 'reports.txt'
            self.assertEqual(inbox.main(['--write', str(out)]), 2)
            self.assertIn('CHECK FAILED', out.read_text())
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
