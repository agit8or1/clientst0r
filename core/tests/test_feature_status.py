"""Feature inventory and the three progress indicators (scripts/feature_status.py, scripts/feature_extract.py):
credit levels, scope exclusion, separate testing and readiness, evidence checks, consistency with the roadmap, and
the committed inventory covering every roadmap feature. Method: docs/DEVELOPMENT_STATUS.md.
"""
import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from core.roadmap_stats import dashboard_module

ROOT = Path(settings.BASE_DIR)
rd = dashboard_module()
fs, fx = rd.fs, rd.fx


def entry(phase='1', impl='complete', test='automated', ready='ready', scope='current', **kw):
    e = {'phase': phase, 'implementation': impl, 'testing': test, 'readiness': ready, 'scope': scope,
         'implementation_evidence': ['core/roadmap_stats.py'] if impl != 'not_started' else [],
         'test_evidence': ['core/tests/test_feature_status.py::CreditTests'] if test == 'automated' else []}
    if scope != 'current':
        e['scope_reason'] = 'optional'
    if ready == 'not_ready':
        e['readiness_gap'] = 'not verified'
    e.update(kw)
    return e


def files():
    def exists(rel):
        return (ROOT / rel).exists()

    def read(rel):
        p = ROOT / rel
        return p.read_text(encoding='utf-8') if p.is_file() else None
    return exists, read


class CreditTests(SimpleTestCase):
    def test_credit_levels(self):
        inv = {'features': {f'1.{i}': entry(impl=k, test='none', ready='not_ready')
                            for i, k in enumerate(fs.CREDIT, 1)}}
        o = fs.metrics(inv, {}, {})['overall']
        self.assertEqual(o['development_pct'], 50.0)  # (100 + 75 + 50 + 25 + 0) / 5
        self.assertEqual(o['testing_pct'], 0.0)
        self.assertEqual(o['readiness_pct'], 0.0)
        self.assertEqual(o['implemented_untested'], 1)

    def test_untested_complete_feature_is_fully_developed(self):
        inv = {'features': {'1.1': entry(test='none', ready='not_ready')}}
        o = fs.metrics(inv, {}, {})['overall']
        self.assertEqual((o['development_pct'], o['testing_pct'], o['readiness_pct']), (100.0, 0.0, 0.0))

    def test_future_and_withdrawn_are_excluded(self):
        inv = {'features': {'1.1': entry(), '1.2': entry(impl='not_started', test='none', ready='not_ready',
                                                         scope='future'),
                            '1.3': entry(impl='not_started', test='none', ready='not_ready', scope='withdrawn')}}
        o = fs.metrics(inv, {}, {})['overall']
        self.assertEqual(o['features'], 1)
        self.assertEqual(o['development_pct'], 100.0)
        self.assertEqual(o['scope'], {'current': 1, 'future': 1, 'withdrawn': 1})

    def test_areas(self):
        inv = {'features': {'1.1': entry(), '2.1': entry(phase='2', impl='partial', test='none', ready='not_ready')}}
        m = fs.metrics(inv, {'1': ['psa'], '2': ['psa', 'billing']}, {'psa': 'PSA', 'billing': 'Billing'})
        a = {x['key']: x for x in m['areas']}
        self.assertEqual(a['psa']['development_pct'], 75.0)
        self.assertEqual(a['billing']['development_pct'], 50.0)


class ValidationTests(SimpleTestCase):
    def check(self, e, ann='shipped', fid='1.1'):
        exists, read = files()
        return fs.validate({'features': {fid: e}}, {fid: ('1', ann)}, exists, read)

    def test_valid(self):
        self.assertEqual(self.check(entry()), [])

    def test_missing_and_extra(self):
        out = fs.validate({'features': {'1.9': entry()}}, {'1.1': ('1', 'shipped')})
        self.assertTrue(any('missing from' in x for x in out))
        self.assertTrue(any('not in the roadmap' in x for x in out))

    def test_test_evidence_must_exist(self):
        out = self.check(entry(test_evidence=['core/tests/test_feature_status.py::NoSuchTests']))
        self.assertTrue(any('NoSuchTests not found' in x for x in out))
        out = self.check(entry(test_evidence=[]))
        self.assertTrue(any('needs test_evidence' in x for x in out))

    def test_implementation_evidence_must_exist(self):
        out = self.check(entry(implementation_evidence=['core/no_such_module.py']))
        self.assertTrue(any('does not exist' in x for x in out))
        self.assertEqual(self.check(entry(implementation_evidence=['external: mobile app'])), [])

    def test_manual_verification_needs_a_record(self):
        out = self.check(entry(test='manual', test_evidence=[]))
        self.assertTrue(any('verification' in x for x in out))
        ok = entry(test='manual', test_evidence=[], verification={'date': '2026-11-30', 'by': 'owner',
                                                                  'note': 'checked on staging'})
        self.assertEqual(self.check(ok), [])

    def test_ready_needs_complete_and_evidence(self):
        out = self.check(entry(test='none', test_evidence=[]))
        self.assertTrue(any('ready needs' in x for x in out))
        out = self.check(entry(impl='substantial'), ann='partial')
        self.assertTrue(any('ready needs' in x for x in out))

    def test_roadmap_consistency(self):
        out = self.check(entry(impl='substantial', ready='not_ready'), ann='shipped')
        self.assertTrue(any('mark the roadmap item *(partial' in x for x in out))
        out = self.check(entry(), ann='planned')
        self.assertTrue(any('*(shipped' in x for x in out))
        out = self.check(entry(), ann='dropped')
        self.assertTrue(any('scope is current' in x for x in out))
        self.assertEqual(self.check(entry(impl='not_started', test='none', ready='not_ready', scope='future'),
                                    ann='shipped'), [])

    def test_scope_needs_reason(self):
        e = entry(impl='not_started', test='none', ready='not_ready', scope='future')
        e['scope_reason'] = ''
        self.assertTrue(any('scope_reason' in x for x in self.check(e, ann='planned')))


class ClosedPhaseTests(SimpleTestCase):
    def test_closed_phase_with_unfinished_feature(self):
        text = ('<a id="phase-1"></a>\n\n## Phase 1 — One **(M)** [complete]\n<!-- phase: ws=B -->\n'
                '- x *(shipped v3.17.1)* <!-- f:1.1 -->\n')
        inv = {'features': {'1.1': entry(impl='partial', test='none', ready='not_ready')}}
        self.assertTrue(rd.closed_phase_problems(text, inv))
        inv['features']['1.1'] = entry()
        self.assertEqual(rd.closed_phase_problems(text, inv), [])


class ExtractTests(SimpleTestCase):
    def test_ids_and_status(self):
        text = ('## Phase 7 — Seven **(M)** [in progress]\n<!-- phase: ws=B -->\n'
                '- **7.1 Numbered** *(shipped v3.17.1)*\n'
                '- Unnumbered *(partial — a shipped v3.17.2; b planned)*\n'
                '- Plain note without status\n'
                '- Later *(planned)*\n')
        new, _h, added = fx.assign_ids(text, '')
        self.assertEqual(added, 2)
        f = {x['id']: x['status'] for x in fx.features(new, 'roadmap')}
        self.assertEqual(f, {'7.1': 'shipped', '7.2': 'partial', '7.3': 'planned'})
        self.assertEqual(fx.assign_ids(new, '')[2], 0)  # stable

    def test_reconcile_protects_feature_markers(self):
        self.assertEqual(rd.subitem_ids('- x *(planned)* <!-- f:9.4 -->'), {'9.4'})


class CommittedInventoryTests(SimpleTestCase):
    def test_inventory_covers_the_roadmap_and_is_valid(self):
        roadmap = (ROOT / 'docs' / 'ROADMAP.md').read_text(encoding='utf-8')
        history = (ROOT / 'docs' / 'ROADMAP_HISTORY.md').read_text(encoding='utf-8')
        inv = json.loads((ROOT / 'docs' / 'feature-inventory.json').read_text(encoding='utf-8'))
        expected = fs.expected_ids(fx.all_features(roadmap, history), rd.phases_without_features(roadmap, history))
        exists, read = files()
        self.assertEqual(fs.validate(inv, expected, exists, read), [])
        self.assertEqual(rd.closed_phase_problems(roadmap, inv), [])
        self.assertTrue(all(fx.all_features(roadmap, history)[i]['id'] for i in range(3)))
