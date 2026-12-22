"""Roadmap 79.76: the in-repository agit8or_connect modules listed in
docs/agit8or-connect/PIN.json hub_kit "aligned_modules" are byte-identical to
the public SDK at the pinned kit commit (their digests in
docs/agit8or-connect/kit/SHA256SUMS.json). A module that keeps a local
difference is named, with its reason, in hub_kit "local_differences" and is
never listed as aligned."""
import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs' / 'agit8or-connect'


class SdkAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.pin = json.loads((DOCS / 'PIN.json').read_text())['hub_kit']
        self.sums = json.loads((ROOT / self.pin['path'] / 'SHA256SUMS.json').read_text())

    def test_aligned_modules_match_the_sdk(self):
        aligned = self.pin['aligned_modules']
        self.assertTrue(aligned)
        for kit_name, local in aligned.items():
            with self.subTest(module=local):
                self.assertTrue(kit_name.startswith('python/agit8or_connect/'), kit_name)
                self.assertIn(kit_name, self.sums, kit_name)
                digest = hashlib.sha256((ROOT / local).read_bytes()).hexdigest()
                self.assertEqual(digest, self.sums[kit_name], f'{local} differs from the SDK {kit_name}')

    def test_local_differences_are_explained_and_not_aligned(self):
        aligned_local = {Path(p).name for p in self.pin['aligned_modules'].values()}
        for module, reason in self.pin['local_differences'].items():
            with self.subTest(module=module):
                self.assertTrue(isinstance(reason, str) and len(reason) > 20, module)
                self.assertNotIn(Path(module).name, aligned_local, module)
                self.assertTrue((ROOT / module).is_file(), module)
                kit_name = 'python/' + module
                self.assertIn(kit_name, self.sums, kit_name)
                digest = hashlib.sha256((ROOT / module).read_bytes()).hexdigest()
                self.assertNotEqual(digest, self.sums[kit_name], f'{module} is identical: list it as aligned')


if __name__ == '__main__':
    unittest.main()
