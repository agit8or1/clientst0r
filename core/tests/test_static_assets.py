"""Static asset loading (Phase 153.62).

* DataTables (12 KB stylesheet, 90 KB of script) is loaded only by the pages
  that build a DataTable, through base.html's vendor_css / vendor_js blocks,
  which sit where the global tags were, so the cascade and script order on those
  pages are unchanged.
* No page loads the same script or stylesheet twice (template, the templates it
  extends and the ones it includes).
* Every first-party stylesheet and script under static/ is referenced from code,
  so an unused file cannot linger.
"""
import collections
import re
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings

ROOT = Path(django_settings.BASE_DIR)
TEMPLATES = ROOT / 'templates'
DT_JS = 'vendor/datatables/1.13.7/js/jquery.dataTables.min.js'
DT_CSS = 'vendor/datatables/1.13.7/css/dataTables.bootstrap5.min.css'
STATIC_RE = re.compile(r"""\{%\s*static\s+['"]([^'"]+\.(?:js|css))['"]\s*%\}""")
INCLUDE_RE = re.compile(r"""\{%\s*include\s+['"]([^'"]+)['"]""")
EXTENDS_RE = re.compile(r"""\{%\s*extends\s+['"]([^'"]+)['"]""")
USES_DT_RE = re.compile(r"""\.(?:DataTable|dataTable)\(""")

# The same stylesheet linked twice on one page: the browser fetches it once.
# These partials are also rendered on their own (portal, summary tag), so each
# keeps its own link.
ALLOWED_REPEATS = {
    'css/threat_exposure.css': 'threat_exposure overview partials (_body, _summary) are also rendered standalone',
}

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


def _templates():
    found = {}
    dirs = [TEMPLATES] + [p for p in ROOT.glob('*/templates') if p.parent.name != 'venv']
    for base in dirs:
        for path in base.rglob('*.html'):
            found.setdefault(str(path.relative_to(base)), path.read_text(errors='ignore'))
    return found


def _chain(src, name, seen=None):
    """The template, the ones it includes (recursively) and its parents."""
    seen = seen if seen is not None else set()
    if name in seen or name not in src:
        return []
    seen.add(name)
    out = [name]
    for inc in INCLUDE_RE.findall(src[name]):
        out += _chain(src, inc, seen)
    m = EXTENDS_RE.search(src[name])
    if m:
        out += _chain(src, m.group(1), seen)
    return out


class StaticLoadingTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = _templates()

    def test_base_does_not_load_datatables_for_every_page(self):
        base = self.src['base.html']
        self.assertNotIn(DT_JS, base)
        self.assertNotIn(DT_CSS, base)
        # The blocks sit where the global tags were: DataTables CSS before the
        # app's stylesheets, its script after jQuery and before Select2.
        self.assertLess(base.index('{% block vendor_css %}'), base.index("css/tokens.css"))
        self.assertLess(base.index('vendor/jquery/3.7.0/jquery-3.7.0.min.js'), base.index('{% block vendor_js %}'))
        self.assertLess(base.index('{% block vendor_js %}'), base.index('vendor/select2/4.1.0-rc.0/js/select2.min.js'))

    def test_every_page_that_builds_a_datatable_loads_it(self):
        pages = [n for n, s in self.src.items() if EXTENDS_RE.search(s)]
        users = []
        for name in pages:
            chain = _chain(self.src, name)
            if any(USES_DT_RE.search(self.src[t]) for t in chain if t != 'base.html'):
                users.append(name)
                assets = [a for t in chain for a in STATIC_RE.findall(self.src[t])]
                self.assertIn(DT_JS, assets, name)
                self.assertIn(DT_CSS, assets, name)
                body = self.src[name]
                self.assertRegex(body, r'\{% block vendor_js %\}\{% include "includes/_datatables_js.html" %\}', name)
                self.assertRegex(body, r'\{% block vendor_css %\}\{% include "includes/_datatables_css.html" %\}', name)
        self.assertGreaterEqual(len(users), 16)

    def test_no_page_loads_a_file_twice(self):
        for name, text in self.src.items():
            if not EXTENDS_RE.search(text) and name != 'base.html':
                continue
            counts = collections.Counter(a for t in _chain(self.src, name) for a in STATIC_RE.findall(self.src[t]))
            repeated = {a: n for a, n in counts.items() if n > 1 and a not in ALLOWED_REPEATS}
            self.assertEqual(repeated, {}, name)

    def test_every_first_party_stylesheet_and_script_is_referenced(self):
        corpus = []
        skip = ('venv', 'static_collected', 'node_modules', '.git', 'mobile', 'mobile-app')
        for path in ROOT.rglob('*'):
            rel = path.relative_to(ROOT).parts
            if not rel or rel[0] in skip or not path.is_file():
                continue
            if path.suffix in ('.html', '.py', '.js', '.css', '.webmanifest') and 'tests' not in rel \
                    and not path.name.startswith('test'):
                corpus.append((path, path.read_text(errors='ignore')))
        unreferenced = []
        for static_dir in (ROOT / 'static', ROOT / 'hardware' / 'static'):
            for f in static_dir.rglob('*'):
                if f.suffix not in ('.css', '.js') or 'vendor' in f.parts or not f.is_file():
                    continue
                rel = str(f.relative_to(static_dir))
                if not any(rel in text for p, text in corpus if p != f):
                    unreferenced.append(rel)
        self.assertEqual(unreferenced, [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class StaticLoadingRenderTests(TestCase):

    def setUp(self):
        user = User.objects.create_superuser('staticload', 's@x.com', 'pw')
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def test_a_datatables_page_loads_it_in_the_old_order(self):
        html = self.client.get('/api/keys/').content.decode()
        # The page's own script (extra_js) comes after every vendor script.
        order = [html.index(x) if x != 'nonce=' else html.rindex(x) for x in ('vendor/datatables/1.13.7/css/dataTables.bootstrap5.min.css',
                                         'css/tokens.css', 'vendor/jquery/3.7.0/jquery-3.7.0.min.js',
                                         DT_JS, 'vendor/datatables/1.13.7/js/dataTables.bootstrap5.min.js',
                                         'vendor/select2/4.1.0-rc.0/js/select2.min.js', 'nonce=')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(html.count(DT_JS), 1)

    def test_other_pages_do_not_load_it(self):
        html = self.client.get('/core/help/').content.decode()
        self.assertNotIn('datatables', html.lower())
        self.assertIn('vendor/select2/4.1.0-rc.0/js/select2.min.js', html)
