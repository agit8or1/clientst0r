"""Dashboard client-side refresh (153.20): static/js/dashboard.js runs one
request per widget, joins a reload of the same URL, cancels an obsolete one
(AbortController) and never lets a cancelled answer replace newer content;
an unchanged fragment or figures row is not redrawn; refreshes pause while
the tab is hidden (152.11). The request logic runs in node (skipped when node
is not installed), the rest is checked in the source."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

JS = Path(settings.BASE_DIR) / 'static' / 'js' / 'dashboard.js'

HARNESS = r"""
const fs = require('fs'); const src = fs.readFileSync(process.argv[1], 'utf8');
const body = src.slice(src.indexOf('    function slotRequest'), src.indexOf('    function loadBody'));
const lib = new Function(body + '\nreturn {slotRequest: slotRequest, isAbort: isAbort};')();
const out = {};
function deferred() { let r, j; const p = new Promise((a, b) => { r = a; j = b; }); return {p, r, j}; }
(async () => {
  // 1. The same URL joins the request in flight: one fetch.
  let st = {}; let made = 0; const d1 = deferred();
  const a = lib.slotRequest(st, '/w?x=1', () => { made++; return d1.p; });
  const b = lib.slotRequest(st, '/w?x=1', () => { made++; return deferred().p; });
  out.join = {made, joined: b.joined, same: a.promise === b.promise};
  d1.r('ok'); await a.promise; await null;
  out.cleared = st.inflight === null;

  // 2. Another URL cancels the obsolete request; only the newest is current.
  st = {}; const signals = [], currents = []; const d2 = deferred(), d3 = deferred();
  const first = lib.slotRequest(st, '/w?h=4', (sig, cur) => { signals.push(sig); currents.push(cur); return d2.p; });
  const second = lib.slotRequest(st, '/w?h=6', (sig, cur) => { signals.push(sig); currents.push(cur); return d3.p; });
  out.abort = {firstAborted: signals[0].aborted, secondAborted: signals[1].aborted,
               firstCurrent: currents[0](), secondCurrent: currents[1](), joined: second.joined};
  // The obsolete request settling late must not clear the newer one.
  const e = new Error('aborted'); e.name = 'AbortError';
  d2.j(e); await first.promise.catch(() => {}); await null;
  out.afterOld = {inflightIsSecond: st.inflight === second.promise, url: st.inflightUrl};
  d3.r('ok'); await second.promise; await null;
  out.afterNew = {inflight: st.inflight, url: st.inflightUrl};
  out.isAbort = [lib.isAbort(e), lib.isAbort(new Error('HTTP 500')), lib.isAbort(null)];
  console.log(JSON.stringify(out));
})().catch(err => { console.error(err); process.exit(1); });
"""


class DashboardRequestSlotTests(SimpleTestCase):

    def test_join_cancel_and_release(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('node is not installed')
        res = subprocess.run([node, '-e', HARNESS, str(JS)], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out['join'], {'made': 1, 'joined': True, 'same': True})
        self.assertTrue(out['cleared'])
        self.assertEqual(out['abort'], {'firstAborted': True, 'secondAborted': False, 'firstCurrent': False,
                                        'secondCurrent': True, 'joined': False})
        self.assertEqual(out['afterOld'], {'inflightIsSecond': True, 'url': '/w?h=6'})
        self.assertEqual(out['afterNew'], {'inflight': None, 'url': None})
        self.assertEqual(out['isAbort'], [True, False, False])


class DashboardRefreshSourceTests(SimpleTestCase):
    """What the browser-only parts of the refresh do, read from the source."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = JS.read_text(encoding='utf-8')

    def fn(self, name):
        start = self.src.index(f'    function {name}(')
        nxt = re.search(r'\n    function |\n    // -{10}', self.src[start + 10:])
        return self.src[start:start + 10 + nxt.start()] if nxt else self.src[start:]

    def test_widget_loads_go_through_the_request_slot_with_a_signal(self):
        body = self.fn('loadBody')
        self.assertIn('slotRequest(st, url,', body)
        self.assertIn('signal: signal', body)
        # A cancelled or superseded answer never changes the widget.
        self.assertIn("if (html == null || !current()) return;", body)
        self.assertIn('if (isAbort(err) || !current()) return;', body)
        self.assertNotIn('if (st.inflight) return st.inflight;', body)

    def test_unchanged_fragment_is_not_redrawn(self):
        body = self.fn('loadBody')
        self.assertIn('html === st.html && st.mounted', body)
        unchanged = body.index('html === st.html')
        self.assertLess(unchanged, body.index('destroy(article);'))
        self.assertLess(unchanged, body.index('body.innerHTML = html;'))

    def test_figures_row_kept_when_unchanged_and_lazy_figures_not_reset(self):
        body = self.fn('applyKpis')
        self.assertIn('if (html === kpiHtml) return lazy;', body)
        self.assertIn('ph.replaceWith(old)', body)
        self.assertNotIn('sec.innerHTML = data.kpis_html', self.src)

    def test_refresh_pauses_while_hidden_or_editing(self):
        tick = self.fn('tick')
        self.assertIn('if (document.hidden || editing) return;', tick)
        self.assertIn('st.inflight', tick)
        # One scheduler for the widgets and the figures, started once.
        self.assertEqual(self.src.count('setInterval(tick'), 1)

    def test_no_inline_script_or_style_injected(self):
        for bad in ('<script', 'eval(', 'new Function', '.setAttribute(\'style\''):
            self.assertNotIn(bad, self.src)
