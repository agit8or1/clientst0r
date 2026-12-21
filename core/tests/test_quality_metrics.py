"""Code metrics, quality ratchet and endpoint benchmark tooling (roadmap 153.1-153.5).

Runs the stdlib tests of scripts/quality and scripts/bench in the Django suite too (they are not apps), and checks
that every endpoint the benchmark measures still resolves, so a renamed URL shows up here instead of as a
NOT RUN row in the next baseline.
"""
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import NoReverseMatch, reverse

ROOT = Path(settings.BASE_DIR)
sys.path.insert(0, str(ROOT / 'scripts' / 'quality'))
sys.path.insert(0, str(ROOT / 'scripts' / 'bench'))
from test_code_metrics import (  # noqa: E402,F401
    CategoryTests as CodeMetricsCategoryTests,
    ComplexityTests as CodeMetricsComplexityTests,
    DuplicationTests as CodeMetricsDuplicationTests,
    EndToEndTests as CodeMetricsEndToEndTests,
    ImportGraphTests as CodeMetricsImportGraphTests,
    StructureTests as CodeMetricsStructureTests,
)
from test_quality_ratchet import QualityRatchetTests, RepositoryQualityRatchetTests  # noqa: E402,F401
from test_bench_profiles import BenchGuardTests, BenchStatisticsTests  # noqa: E402,F401
from test_restore_drill import (  # noqa: E402,F401
    RestoreDrillFileHelperTests, RestoreDrillGuardTests, RestoreDrillReportTests,
)
import endpoint_bench  # noqa: E402


class EndpointBenchUrlTests(SimpleTestCase):
    SAMPLE_ARGS = {'org': [1], 'ticket': ['PSA-2026-000001'], 'asset': [1], 'invoice': [1], 'quote': [1],
                   'document': ['a-doc']}

    def test_every_benchmarked_endpoint_resolves(self):
        missing = []
        for label, name, arg_key, viewer, _qs in endpoint_bench.ENDPOINTS:
            self.assertIn(viewer, endpoint_bench.VIEWERS, label)
            try:
                reverse(name, args=self.SAMPLE_ARGS[arg_key] if arg_key else None)
            except NoReverseMatch:
                missing.append(f'{label}: {name}')
        self.assertEqual(missing, [])

    def test_labels_are_unique(self):
        labels = [e[0] for e in endpoint_bench.ENDPOINTS]
        self.assertEqual(len(labels), len(set(labels)))


class OptimizationBaselineDocsTests(SimpleTestCase):
    """docs/optimization holds a complete, measured baseline (153.4): the register has its columns, the metrics
    report matches the current rules, and every benchmark row is either a measurement or says why it is not."""
    DIR = ROOT / 'docs' / 'optimization'
    COLUMNS = ['ID', 'Component', 'File', 'Description', 'Severity', 'Impact', 'Proposed solution', 'Status',
               'Baseline', 'Updated', '% change', 'Test evidence', 'Commit', 'Limitations']

    def test_register_has_every_column(self):
        text = (self.DIR / 'FINDINGS.md').read_text()
        header = next(ln for ln in text.splitlines() if ln.startswith('| ID |'))
        self.assertEqual([c.strip() for c in header.strip('|').split('|')], self.COLUMNS)

    def test_metrics_report_matches_the_rules(self):
        import json
        import code_metrics
        import quality_ratchet
        doc = json.loads((self.DIR / 'baseline-metrics.json').read_text())
        self.assertEqual(doc['rules_version'], code_metrics.RULES_VERSION)
        self.assertEqual(set(doc['ratchet']), set(quality_ratchet.METRICS))
        self.assertTrue(doc['commit'])

    def test_benchmark_rows_are_measurements_or_explained(self):
        import json
        doc = json.loads((self.DIR / 'baseline-bench.json').read_text())
        self.assertTrue(doc['profiles'])
        for name, run in doc['profiles'].items():
            if run.get('state') == 'NOT RUN':
                self.assertTrue(run.get('reason'), name)
                continue
            self.assertTrue(run['meta']['commit'], name)
            for row in run['endpoints']:
                if row['state'] == 'MEASURED':
                    for k in ('median_ms', 'p95_ms', 'p99_ms', 'cold_ms', 'queries', 'duplicate_queries',
                              'sql_ms', 'peak_mb', 'bytes'):
                        self.assertIn(k, row, f'{name} {row["label"]}')
                else:
                    self.assertTrue(row.get('reason') or row.get('status'), f'{name} {row["label"]}')
