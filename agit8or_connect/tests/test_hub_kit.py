"""The clientst0r hub kit (agit8or-connect catalog 0.4.0) generated from the
pinned upstream commit: every kit file present matches the kit's own
SHA256SUMS.json, the adopted SDK modules are byte-identical to the kit's
copies, and host.json keeps the hub topology and an empty, disabled
customer directory (docs/agit8or-connect/PIN.json "hub_kit")."""
import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs' / 'agit8or-connect'


class HubKitPinTests(unittest.TestCase):
    def setUp(self):
        self.pin = json.loads((DOCS / 'PIN.json').read_text())['hub_kit']
        self.kit = ROOT / self.pin['path']
        self.sums = json.loads((self.kit / 'SHA256SUMS.json').read_text())

    def test_pin_names_a_commit_and_catalog(self):
        self.assertRegex(self.pin['commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(self.pin['catalog_version'], '0.4.0')
        manifest = json.loads((self.kit / 'catalog' / 'manifest.json').read_text())
        self.assertEqual(manifest['catalog_version'], self.pin['catalog_version'])

    def test_every_kit_file_matches_its_checksum(self):
        present = {p.relative_to(self.kit).as_posix() for p in self.kit.rglob('*') if p.is_file()}
        present.discard('SHA256SUMS.json')
        self.assertTrue(present)
        for name in sorted(present):
            self.assertIn(name, self.sums, name)
            self.assertEqual(hashlib.sha256((self.kit / name).read_bytes()).hexdigest(), self.sums[name], name)

    def test_only_sdk_sources_are_omitted(self):
        present = {p.relative_to(self.kit).as_posix() for p in self.kit.rglob('*') if p.is_file()}
        missing = set(self.sums) - present
        self.assertTrue(all(m.startswith('python/agit8or_connect/') for m in missing), sorted(missing)[:5])

    def test_adopted_modules_are_byte_identical(self):
        self.assertTrue(self.pin['adopted_modules'])
        for kit_name, local in self.pin['adopted_modules'].items():
            digest = hashlib.sha256((ROOT / local).read_bytes()).hexdigest()
            self.assertEqual(digest, self.sums[kit_name], local)

    def test_host_json_is_the_disabled_hub_configuration(self):
        host = json.loads((self.kit / 'host.json').read_text())
        self.assertEqual(host['app'], 'clientst0r')
        self.assertEqual(host['role'], 'hub')
        self.assertEqual(sorted(host['allowed_peers']), ['opnmgr', 'rem0te', 'st0r'])
        self.assertFalse(host['enabled'])
        self.assertEqual(host['grants'], [])
        self.assertEqual(host['directory'], {'enabled': False, 'scope': 'customers:discover', 'shared_ids': []})
        self.assertEqual(host['catalog_sha256'], self.pin['catalog_sha256'])
        self.assertEqual(host['candidate_extensions']['customer-directory'], [1])


if __name__ == '__main__':
    unittest.main()
