"""Development status (scripts/roadmap_dashboard.py): categories, completion %, areas, activity, validation,
deterministic output, the committed docs/dev-status.* files, and the in-app page and JSON feed reading the same numbers.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.roadmap_stats import dashboard_module
from core.views import roadmap_status_json

ROOT = Path(settings.BASE_DIR)
TEST_MIDDLEWARE = [m for m in settings.MIDDLEWARE if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m]
rd = dashboard_module()


def phase(num, marker='[planned]', record='ws=B', body=''):
    return (f'<a id="phase-{num}"></a>\n\n## Phase {num} — Phase {num} title **(M)** {marker}\n'
            f'<!-- phase: {record} -->\n{body}\n')


def doc(*phases):
    return '# Roadmap\n\n' + '\n'.join(phases) + '\n## After\n\ntext *(shipped v3.17.99)*\n'


def real_outputs():
    def read(name):
        return (ROOT / name).read_text(encoding='utf-8')
    return rd.outputs(read('docs/ROADMAP.md'), rd.current_version(), read('docs/ROADMAP_HISTORY.md'),
                      json.loads(read('docs/feature-inventory.json')), read('README.md'))


def status(text, version='3.17.100'):
    return rd.dev_status(text, version)


class CategoryTests(SimpleTestCase):
    def cat(self, marker, record='ws=B'):
        return status(doc(phase(1, marker, record)))['phases'][0]['category']

    def test_every_category(self):
        self.assertEqual(self.cat('[complete]'), 'completed')
        self.assertEqual(self.cat('[shipped — v3.17.5]'), 'completed')
        self.assertEqual(self.cat('**— shipped**'), 'completed')
        self.assertEqual(self.cat('**— complete**'), 'completed')
        self.assertEqual(self.cat('[complete]', 'ws=B state=verify'), 'awaiting_verification')
        self.assertEqual(self.cat('[in progress]', 'ws=B state=operational'), 'operational')
        self.assertEqual(self.cat('[in progress]'), 'in_progress')
        self.assertEqual(self.cat('[in progress]', 'ws=B state=verify'), 'in_progress')
        self.assertEqual(self.cat('[in progress]', 'ws=B state=partial'), 'partial')
        self.assertEqual(self.cat('[in progress]', 'ws=B state=blocked'), 'blocked')
        self.assertEqual(self.cat('[planned]', 'ws=B state=deferred'), 'deferred')
        self.assertEqual(self.cat('[planned]'), 'planned')
        self.assertEqual(self.cat(''), 'planned')

    def test_categories_are_exclusive_and_sum_to_total(self):
        st = status(doc(phase(1, '[complete]'), phase(2, '[in progress]', 'ws=B state=partial'),
                        phase(3), phase(4, '[complete]', 'ws=B state=verify')))
        self.assertEqual(sum(st['overall']['counts'].values()), st['overall']['total'])
        self.assertEqual(st['overall']['counts']['completed'], 1)
        self.assertEqual(st['overall']['counts']['awaiting_verification'], 1)
        self.assertEqual(st['overall']['completed'], 1)


class PercentTests(SimpleTestCase):
    def test_formula_and_rounding(self):
        self.assertEqual(rd.fmt_pct(0, 0), '0.0')
        self.assertEqual(rd.fmt_pct(1, 3), '33.3')
        self.assertEqual(rd.fmt_pct(2, 3), '66.7')
        self.assertEqual(rd.fmt_pct(1, 8), '12.5')
        self.assertEqual(rd.fmt_pct(1, 16), '6.3')  # half up, not half even
        self.assertEqual(rd.fmt_pct(3, 3), '100.0')

    def test_zero_phases(self):
        st = status('# Roadmap\n')
        self.assertEqual(st['overall']['total'], 0)
        self.assertEqual(st['overall']['percent_complete'], 0.0)
        self.assertTrue(all(a['percent_complete'] == 0.0 for a in st['areas']))
        self.assertIn('<svg', rd.render_svg(st))

    def test_verification_is_not_complete(self):
        st = status(doc(phase(1, '[complete]'), phase(2, '[complete]', 'ws=B state=verify'), phase(3)))
        self.assertEqual(st['overall']['percent_complete'], 33.3)
        self.assertIn('completed / total', st['method']['completion'])


class AreaTests(SimpleTestCase):
    def areas(self, record):
        return status(doc(phase(1, '[planned]', record)))['phases'][0]['areas']

    def test_workstream_defaults(self):
        for ws, area in {'B': 'billing', 'C': 'documentation', 'D': 'integrations', 'E': 'crm',
                         'F': 'security', 'H': 'reporting'}.items():
            self.assertEqual(self.areas(f'ws={ws}'), [area])
        for ws in 'AGI':
            self.assertEqual(self.areas(f'ws={ws}'), [])

    def test_explicit_area_overrides_and_lists(self):
        self.assertEqual(self.areas('ws=A area=ticketing'), ['ticketing'])
        self.assertEqual(self.areas('ws=D area=security,integrations'), ['security', 'integrations'])

    def test_area_metrics(self):
        st = status(doc(phase(1, '[complete]', 'ws=A area=psa'), phase(2, '[planned]', 'ws=A area=psa,ticketing')))
        by = {a['key']: a for a in st['areas']}
        self.assertEqual((by['psa']['total'], by['psa']['completed'], by['psa']['percent_complete']), (2, 1, 50.0))
        self.assertEqual((by['ticketing']['total'], by['ticketing']['completed']), (1, 0))
        self.assertEqual(by['billing']['total'], 0)


class ActivityTests(SimpleTestCase):
    def act(self, marker='[in progress]', record='ws=B', body='', version='3.17.100'):
        return status(doc(phase(1, marker, record, body)), version)['phases'][0]['activity']

    def test_rules(self):
        self.assertEqual(self.act(record='ws=B view=now'), 'active')
        self.assertEqual(self.act(body='- item *(shipped v3.17.90)*'), 'active')
        self.assertEqual(self.act(body='- item *(partial — x shipped v3.17.95; y later)*'), 'active')
        self.assertEqual(self.act(body='- item *(shipped v3.17.80)*'), 'inactive')  # outside the 20-release window
        self.assertEqual(self.act(body='- item *(shipped v3.16.99)*'), 'inactive')
        self.assertEqual(self.act(record='ws=B view=next'), 'inactive')
        self.assertEqual(self.act('[planned]'), 'not_started')
        self.assertEqual(self.act('[planned]', body='- item *(shipped v3.17.10)*'), 'inactive')
        self.assertEqual(self.act('[complete]', body='- item *(shipped v3.17.99)*'), 'closed')

    def test_annotation_wrapped_over_lines(self):
        body = '- item *(partial — x shipped\n  v3.17.95; y\n  planned)* — text'
        self.assertEqual(self.act(body=body), 'active')

    def test_annotation_after_the_phase_does_not_count(self):
        # doc() puts a *(shipped v3.17.99)* under a later "## After" heading
        self.assertEqual(self.act(), 'inactive')


class ValidationTests(SimpleTestCase):
    def errs(self, text):
        return '\n'.join(rd.problems(text, '3.17.100'))

    def test_valid_roadmap_has_no_problems(self):
        self.assertEqual(self.errs(doc(phase(1), phase(2, '[in progress]', 'ws=A area=psa state=operational'))), '')

    def test_duplicate_phase(self):
        self.assertIn('duplicate phase number', self.errs(doc(phase(1), phase(1))))

    def test_bad_state_view_area_key(self):
        self.assertIn('unknown state=done', self.errs(doc(phase(1, record='ws=B state=done'))))
        self.assertIn('unknown view=soon', self.errs(doc(phase(1, record='ws=B view=soon'))))
        self.assertIn('unknown area sales', self.errs(doc(phase(1, record='ws=B area=sales'))))
        self.assertIn('unknown record key owner=', self.errs(doc(phase(1, record='ws=B owner=me'))))

    def test_missing_area(self):
        self.assertIn('Phase 1: no area', self.errs(doc(phase(1, record='ws=G'))))

    def test_contradictions(self):
        self.assertIn('header says shipped/complete but state=partial',
                      self.errs(doc(phase(1, '[complete]', 'ws=B state=partial'))))
        self.assertIn('state=operational needs the [in progress]',
                      self.errs(doc(phase(1, '[planned]', 'ws=B state=operational'))))

    def test_malformed_record_and_header(self):
        bad_record = doc(phase(1)).replace('<!-- phase: ws=B -->', '<!-- phase: ws=B')
        self.assertIn('malformed phase record', self.errs(bad_record))
        junk = doc(phase(1, record='ws=B ??'))
        self.assertIn('unreadable text in the record', self.errs(junk))
        self.assertIn('phase header does not match', self.errs(doc(phase(1)) + '\n## Phase X: nope\n'))

    def test_complete_phase_with_unfinished_items(self):
        self.assertIn('counted complete but still lists 1 planned',
                      self.errs(doc(phase(1, '[complete]', body='- **1.1 A** *(shipped v3.17.9)*\n- **1.2 B** *(planned)*'))))
        self.assertEqual(self.errs(doc(phase(1, '[in progress]', body='- **1.2 B** *(planned)*'))), '')

    def test_check_mode_fails_on_invalid_or_stale(self):
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'roadmap_dashboard.py'), '--check'],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class OutputTests(SimpleTestCase):
    def test_deterministic(self):
        a, b = real_outputs(), real_outputs()
        self.assertEqual(a, b)
        js = a[rd.DEV_STATUS_JSON]
        self.assertNotRegex(js, r'\d{4}-\d{2}-\d{2}T\d{2}:')  # no timestamps
        self.assertEqual(js, json.dumps(json.loads(js), indent=2, sort_keys=True, ensure_ascii=False) + '\n')

    def test_committed_files_are_current(self):
        files = real_outputs()
        for path in (rd.DEV_STATUS_JSON, rd.DEV_STATUS_SVG, rd.README, rd.ROADMAP):
            self.assertEqual(path.read_text(encoding='utf-8'), files[path],
                             f'{path.name} is stale: run python3 scripts/roadmap_dashboard.py')

    def test_real_roadmap_counts(self):
        data = json.loads((ROOT / 'docs' / 'dev-status.json').read_text(encoding='utf-8'))
        nums = re.findall(r'^## Phase (\d+) — ', (ROOT / 'docs' / 'ROADMAP.md').read_text(encoding='utf-8'), re.M)
        o = data['overall']
        self.assertEqual(o['total'], len(nums))
        self.assertEqual(sum(o['counts'].values()), o['total'])
        self.assertEqual(o['percent_complete'], float(rd.fmt_pct(o['counts']['completed'], o['total'])))
        self.assertEqual([a['key'] for a in data['areas']], list(rd.AREAS))
        self.assertTrue(all(p['areas'] for p in data['phases']))
        self.assertIn('method', data)

    def test_svg_accessible_and_themed(self):
        svg = (ROOT / 'docs' / 'dev-status.svg').read_text(encoding='utf-8')
        self.assertIn('role="img"', svg)
        self.assertIn('<title id="ds-title">', svg)
        self.assertIn('<desc id="ds-desc">', svg)
        self.assertIn('prefers-color-scheme:dark', svg)
        import xml.etree.ElementTree as ET
        ET.fromstring(svg)  # well-formed XML (an unescaped & breaks the image on GitHub)

    def test_allocate_fills_width_exactly(self):
        self.assertEqual(sum(rd.allocate([1, 1, 1], 100)), 100)
        self.assertEqual(rd.allocate([0, 0], 50), [0, 0])
        self.assertEqual(rd.allocate([1, 1], 3), [2, 1])

    def test_readme_shows_graphic(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('](docs/dev-status.svg)](docs/ROADMAP.md)', readme)


class FeedAndPageTests(TestCase):
    def test_json_feed_is_additive(self):
        resp = roadmap_status_json(RequestFactory().get('/core/roadmap.json'))
        data = json.loads(resp.content)
        for key in ('generated_at', 'current_version', 'phase_count', 'shipped_count', 'phases'):
            self.assertIn(key, data)
        committed = json.loads((ROOT / 'docs' / 'dev-status.json').read_text(encoding='utf-8'))
        self.assertEqual(data['dev_status']['overall'], committed['overall'])
        self.assertEqual(data['dev_status']['areas'], committed['areas'])
        self.assertEqual(data['dev_status']['features'], committed['features'])
        row = data['phases'][0]
        self.assertTrue({'number', 'title', 'size', 'status', 'version', 'category', 'areas', 'activity'} <= set(row))

    @override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
    def test_roadmap_page_shows_status(self):
        su = get_user_model().objects.create_user('ds_su', 'ds@x.com', 'pw', is_superuser=True, is_staff=True)
        self.client.force_login(su)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()
        resp = self.client.get(reverse('core:roadmap'))
        self.assertEqual(resp.status_code, 200)
        committed = json.loads((ROOT / 'docs' / 'dev-status.json').read_text(encoding='utf-8'))
        body = resp.content.decode()
        self.assertIn('Development status', body)
        self.assertIn(f'{committed["overall"]["percent_complete"]:.1f}%', body)
        self.assertIn('Development status by area', body)
        f = committed['features']['overall']
        for label, key in (('Development completion', 'development_pct'), ('Testing &amp; validation', 'testing_pct'),
                           ('Production readiness', 'readiness_pct')):
            self.assertIn(label, body)
            self.assertIn(f'{f[key]:.1f}%', body)
        for a in committed['areas']:
            self.assertIn(a['label'], body)


class ReconcileTests(SimpleTestCase):
    """--compare: nothing unfinished disappears to lift the percentage; history is kept."""
    BASE = doc(phase(1, '[in progress]', body='- **1.1 Done** *(shipped v3.17.9)*\n- **1.2 Todo** *(planned)*'),
               phase(2, '[planned]', body='- **2.1 Later** *(planned)*'))
    HIST = '# History\n\n### Phase 0 — Old\n- **0.1 x** *(shipped v3.17.1)*\n'

    def rec(self, roadmap, history=HIST):
        return '\n'.join(rd.reconcile(self.BASE, self.HIST, roadmap, history))

    def test_unchanged_and_status_changes_pass(self):
        self.assertEqual(self.rec(self.BASE), '')
        moved = self.BASE.replace('*(planned)*\n', '*(shipped v3.17.10)*\n', 1)
        self.assertEqual(self.rec(moved), '')
        dropped = self.BASE.replace('**1.2 Todo** *(planned)*', '**1.2 Todo** *(dropped — owner decision)*')
        self.assertEqual(self.rec(dropped), '')

    def test_removed_phase(self):
        only_one = doc(phase(1, '[in progress]', body='- **1.1 Done** *(shipped v3.17.9)*\n- **1.2 Todo** *(planned)*'))
        out = self.rec(only_one)
        self.assertIn('Phase 2 (Phase 2 title) was removed', out)
        self.assertIn('Sub-item 2.1 disappeared', out)

    def test_removed_subitem_unless_moved_to_history(self):
        cut = self.BASE.replace('- **1.2 Todo** *(planned)*', '')
        self.assertIn('Sub-item 1.2 disappeared', self.rec(cut))
        hist = self.HIST + '\n### Phase 1 — Phase 1 title\n- **1.2 Todo** *(shipped v3.17.11)*\n'
        self.assertEqual(self.rec(cut, hist), '')

    def test_removed_history(self):
        self.assertIn('Phase 0 was removed from docs/ROADMAP_HISTORY.md', self.rec(self.BASE, '# History\n'))
        self.assertIn('Sub-item 0.1 disappeared', self.rec(self.BASE, '# History\n'))

    def test_newly_complete_with_unfinished_history(self):
        done = self.BASE.replace('## Phase 1 — Phase 1 title **(M)** [in progress]',
                                 '## Phase 1 — Phase 1 title **(M)** [complete]').replace(
                                 '- **1.2 Todo** *(planned)*', '')
        hist = self.HIST + '\n### Phase 1 — Phase 1 title\n- **1.2 Todo** *(planned)*\n'
        self.assertIn('Phase 1: newly marked complete', self.rec(done, hist))

    def test_cli_compare_and_ref(self):
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'roadmap_dashboard.py'), '--ref', 'HEAD',
                            '--compare', 'HEAD'], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_github_annotations(self):
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        buf = io.StringIO()
        with mock.patch.dict('os.environ', {'GITHUB_ACTIONS': 'true', 'GITHUB_STEP_SUMMARY': ''}), \
                redirect_stdout(buf):
            rd.report(['Phase 9 was removed'])
        self.assertIn('::error title=Roadmap reconciliation::Phase 9 was removed', buf.getvalue())
