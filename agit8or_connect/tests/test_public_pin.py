"""Roadmap 79.21: the vendored specification files match the released public
standard Clientst0r is pinned to (docs/agit8or-connect/PIN.json)."""
import hashlib
import json
import unittest
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / 'docs' / 'agit8or-connect'


class PublicStandardPinTests(unittest.TestCase):
    def setUp(self):
        self.pin = json.loads((DOCS / 'PIN.json').read_text())

    def test_pin_names_a_released_tag(self):
        self.assertEqual(self.pin['repository'], 'https://github.com/agit8or1/agit8or-connect')
        self.assertRegex(self.pin['tag'], r'^v\d+\.\d+\.\d+$')
        self.assertRegex(self.pin['commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(self.pin['protocol'], 'agit8or-connect/1')

    def test_vendored_vectors_match_the_pinned_release(self):
        vendored = sorted(p.name for p in (DOCS / 'test-vectors').glob('*.json'))
        self.assertEqual(vendored, sorted(self.pin['vectors']))
        for name, digest in self.pin['vectors'].items():
            data = (DOCS / 'test-vectors' / name).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name)

    def test_vectors_not_vendored_are_explained(self):
        for name, reason in self.pin.get('not_vendored', {}).items():
            self.assertFalse((DOCS / 'test-vectors' / name).exists(), name)
            self.assertTrue(reason.strip(), name)


if __name__ == '__main__':
    unittest.main()
