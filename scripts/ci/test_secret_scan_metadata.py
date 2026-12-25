"""Tests for the redacted history scan diagnostics and comment parsing."""
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scanner_exceptions_doc as doc  # noqa: E402
import secret_scan_metadata as metadata  # noqa: E402


class SecretMetadataTests(unittest.TestCase):
    def test_only_non_secret_location_fields(self):
        commit = 'a' * 40
        report = [{'Commit': commit, 'RuleID': 'generic-api-key', 'File': 'example/private.txt', 'StartLine': 8,
                   'Match': 'SYNTHETIC_MATCH', 'Secret': 'SYNTHETIC_VALUE', 'Message': 'SYNTHETIC_MESSAGE',
                   'Fingerprint': 'SYNTHETIC_FINGERPRINT'}]
        digest = hashlib.sha256(b'example/private.txt').hexdigest()
        self.assertEqual(metadata.metadata(report), [
            'Gitleaks findings: 1', f'commit={commit} rule=generic-api-key line=8 path_sha256={digest}'])

    def test_malformed_metadata_cannot_inject_log_commands(self):
        self.assertEqual(metadata.metadata([{'Commit': 'unexpected\n::error::unexpected'}]),
                         ['Gitleaks findings: 1', 'Finding metadata incomplete'])
        with self.assertRaises(ValueError):
            metadata.metadata({'Secret': 'SYNTHETIC_VALUE'})

    def test_no_findings(self):
        self.assertEqual(metadata.metadata([]), ['Gitleaks findings: 0'])


class CommentTerminatorTests(unittest.TestCase):
    def test_first_terminator_and_no_terminator(self):
        for closer in ('#}', '-->', '--!>', '*/'):
            with self.subTest(closer=closer):
                self.assertEqual(doc.comment_reason(' reason ' + closer + ' trailing'), 'reason')
        self.assertEqual(doc.comment_reason('reason */ extra #}'), 'reason')
        self.assertEqual(doc.comment_reason('  reason  '), 'reason')
        self.assertEqual(doc.comment_reason(' #} trailing'), '')
