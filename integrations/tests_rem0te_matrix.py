"""
Rem0te interoperability matrix (roadmap 117.17): PIN.json states the
supported contract revisions and the Rem0te releases the cross-peer suite
must pass against (the baseline the contract was copied from, and the latest
supported release), and the cross-peer workflow tests exactly those, plus a
non-blocking leg against Rem0te main.
"""
import json
from pathlib import Path

import yaml
from django.test import SimpleTestCase

from integrations.rem0te import pairing, schema

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github' / 'workflows' / 'cross-peer-e2e.yml'


class PinSemanticsTests(SimpleTestCase):
    def setUp(self):
        self.pin = pairing.pin()

    def test_supported_revisions_match_the_implementation(self):
        rng = self.pin['supported_revisions']
        self.assertEqual((rng['min'], rng['max']), (1, schema.IMPLEMENTED_REVISION))
        self.assertEqual(self.pin['contract_revision'], schema.IMPLEMENTED_REVISION)
        self.assertEqual(pairing.version_tuple(self.pin['oldest_supported_rem0te']), pairing.MIN_VERSION)

    def test_baseline_and_latest_are_required_and_pinned_by_sha(self):
        roles = {r['role']: r for r in self.pin['tested_releases']}
        self.assertEqual(set(roles), {'baseline', 'latest'})
        for r in roles.values():
            self.assertTrue(r['required'])
            self.assertRegex(r['rem0te_sha'], r'^[0-9a-f]{40}$')
            self.assertLessEqual(r['contract_revision'], self.pin['supported_revisions']['max'])
        # The baseline is the release the vendored contract files came from.
        self.assertEqual(roles['baseline']['rem0te_sha'], self.pin['rem0te_sha'])
        self.assertGreaterEqual(pairing.version_tuple(roles['latest']['rem0te_version']),
                                pairing.version_tuple(roles['baseline']['rem0te_version']))
        self.assertFalse(self.pin['main_branch']['required'])

    def test_proposed_features_are_listed_as_inactive(self):
        self.assertTrue(any('security_findings_v1' in p for p in self.pin['proposed_inactive']))

    def test_both_tested_releases_are_known_to_the_compatibility_check(self):
        self.assertIn(pairing.version_tuple('0.154.0'), pairing.tested_versions())
        self.assertIn(pairing.version_tuple('0.68.0'), pairing.tested_versions())


class WorkflowMatrixTests(SimpleTestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()
        self.wf = yaml.safe_load(self.text)

    def test_required_legs_and_non_blocking_main(self):
        job = self.wf['jobs']['cross-peer']
        matrix = job['strategy']['matrix']['target']
        self.assertIn('"baseline","latest","main"', matrix)
        self.assertIn('"baseline","latest"]', matrix)
        self.assertEqual(job['continue-on-error'], "${{ matrix.target == 'main' }}")
        self.assertNotIn('if', job)  # always reports, so the legs can be required checks
        triggers = self.wf.get('on') or self.wf.get(True)
        self.assertIn('schedule', triggers)
        self.assertIsNone(triggers['pull_request'])  # no path filter: every PR reports the required legs

    def test_revision_is_resolved_from_the_pin(self):
        self.assertIn('tested_releases', self.text)
        self.assertIn('main_branch', self.text)
        self.assertIn('rem0te_sha', self.text)
        checkout = [s for s in self.wf['jobs']['cross-peer']['steps']
                    if (s.get('with') or {}).get('repository') == 'agit8or1/rem0te']
        self.assertEqual(checkout[0]['with']['ref'], '${{ steps.pin.outputs.sha }}')

    def test_coordination_record_names_the_matrix(self):
        text = (ROOT / 'INTEGRATION_COORDINATION.md').read_text()
        self.assertIn('## 15. 2026-12-10', text)
        self.assertIn('security_findings_v1', text)
        latest = next(r for r in pairing.pin()['tested_releases'] if r['role'] == 'latest')
        self.assertIn(latest['rem0te_version'], text)
        json.dumps(latest)
