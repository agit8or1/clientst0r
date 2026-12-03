"""Records that later work depends on stay in place: the UX audit and its
re-runnable benchmark scripts (roadmap 113.1), and the Rem0te cross-peer run
and coordination record (roadmap 63.10)."""
from __future__ import annotations

import json
import py_compile
import re
from pathlib import Path

import yaml
from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


class UXAuditRecordTests(SimpleTestCase):
    DOCS = ('UX_AUDIT.md', 'COMPONENT_INVENTORY.md', 'WORKFLOW_BENCHMARKS.md')

    def test_audit_documents_exist(self):
        for name in self.DOCS:
            text = (ROOT / 'docs' / 'ux' / name).read_text()
            self.assertGreater(len(text), 2000, name)

    def test_benchmark_scripts_named_in_the_docs_exist_and_compile(self):
        text = (ROOT / 'docs' / 'ux' / 'WORKFLOW_BENCHMARKS.md').read_text()
        scripts = set(re.findall(r'scripts/[\w/]+\.py', text))
        self.assertTrue({'scripts/ux/page_baseline.py', 'scripts/ux/workflow_benchmarks.py'} <= scripts)
        for path in scripts:
            with self.subTest(script=path):
                self.assertTrue((ROOT / path).is_file())
                py_compile.compile(str(ROOT / path), doraise=True, cfile=None, optimize=-1)


class Rem0teCoordinationRecordTests(SimpleTestCase):
    def test_coordination_record_exists(self):
        self.assertIn('Rem0te', (ROOT / 'INTEGRATION_COORDINATION.md').read_text())

    def test_cross_peer_run_uses_the_pinned_rem0te_revision(self):
        pin = json.loads((ROOT / 'integrations' / 'rem0te' / 'contract' / 'PIN.json').read_text())
        self.assertRegex(pin['rem0te_sha'], r'^[0-9a-f]{40}$')
        text = (ROOT / '.github' / 'workflows' / 'cross-peer-e2e.yml').read_text()
        wf = yaml.safe_load(text)
        self.assertTrue(wf['jobs'])
        self.assertIn('PIN.json', text)
        self.assertIn('rem0te_sha', text)
