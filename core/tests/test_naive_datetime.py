"""117.137 — timezone-correct date and time parsing in production code.

`date.today()` follows the process TZ (which Django sets from TIME_ZONE), and a
`datetime.strptime()` without %z returns a naive datetime that Django reads in
the install's zone when it is saved. Production code uses
`timezone.localdate()` and aware datetimes; a parse that is deliberately a
calendar date or a time of day carries `# noqa: DTZ007` with the reason.

The scan below is the guard (no linter is a project dependency): it fails when
a new `date.today()` or zone-less `strptime()` appears outside tests.
"""
import ast
import os
from datetime import timezone as dt_timezone

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

SKIP_DIRS = {'venv', '.venv', 'node_modules', 'migrations', 'tests', 'static', 'staticfiles', 'static_collected',
             'media', 'mobile', 'mobile-app', 'local_apps', '__pycache__', 'docs', 'locale', 'templates'}


def _production_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')]
        for name in filenames:
            if name.endswith('.py') and not (name.startswith('test') or name.startswith('tests_')
                                              or name == 'conftest.py'):
                yield os.path.join(dirpath, name)


def _is_date_today(node):
    f = node.func
    if not (isinstance(f, ast.Attribute) and f.attr == 'today' and not node.args):
        return False
    v = f.value
    if isinstance(v, ast.Name):
        return v.id in ('date', '_date', '_d')
    return isinstance(v, ast.Attribute) and v.attr == 'date' and isinstance(v.value, ast.Name) \
        and v.value.id in ('datetime', 'dt')


def _zone_less_strptime(node):
    f = node.func
    if not (isinstance(f, ast.Attribute) and f.attr == 'strptime' and len(node.args) >= 2):
        return False
    v = f.value
    is_dt = (isinstance(v, ast.Name) and v.id in ('datetime', '_datetime', '_dt')) or (
        isinstance(v, ast.Attribute) and v.attr == 'datetime')
    fmt = node.args[1]
    return is_dt and isinstance(fmt, ast.Constant) and isinstance(fmt.value, str) and '%z' not in fmt.value


def _parents(tree):
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _finding_code(node, parents):
    """DTZ011 for date.today(), DTZ007 for a zone-less strptime() not made aware, else None."""
    if _is_date_today(node):
        return 'DTZ011'
    if not _zone_less_strptime(node):
        return None
    # datetime.strptime(...).replace(tzinfo=...) is aware.
    p = parents.get(node)
    if isinstance(p, ast.Attribute) and p.attr == 'replace':
        call = parents.get(p)
        if isinstance(call, ast.Call) and any(k.arg == 'tzinfo' for k in call.keywords):
            return None
    return 'DTZ007'


def _noqa(node, parents, lines, code):
    """Whether the statement holding `node` carries `noqa: <code>` on one of its lines."""
    stmt = node
    while stmt in parents and not isinstance(stmt, ast.stmt):
        stmt = parents[stmt]
    span = lines[node.lineno - 1:max(node.end_lineno, getattr(stmt, 'end_lineno', node.end_lineno))]
    return any(f'noqa: {code}' in line for line in span)


def findings(path):
    with open(path, encoding='utf-8') as fh:
        source = fh.read()
    if 'today()' not in source and 'strptime' not in source:
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines()
    parents = _parents(tree)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        code = _finding_code(node, parents)
        if code is None or _noqa(node, parents, lines, code):
            continue
        out.append(f'{os.path.relpath(path, settings.BASE_DIR)}:{node.lineno} {code}')
    return out


class NaiveDateTimeScanTests(SimpleTestCase):
    def test_scanner_detects_both_patterns(self):
        import tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False) as fh:
            fh.write('from datetime import date, datetime, timezone\n'
                     'a = date.today()\n'
                     'b = datetime.strptime(x, "%Y-%m-%d %H:%M")\n'
                     'c = datetime.strptime(x, "%Y-%m-%d").replace(tzinfo=timezone.utc)\n'
                     'd = datetime.strptime(x, "%Y-%m-%d").date()  # noqa: DTZ007 - a date\n'
                     'e = datetime.strptime(x, "%Y-%m-%dT%H:%M:%S%z")\n')
        self.addCleanup(os.unlink, fh.name)
        found = [f.split(' ')[1] for f in findings(fh.name)]
        self.assertEqual(found, ['DTZ011', 'DTZ007'])

    def test_production_code_has_no_naive_today_or_strptime(self):
        found = []
        for path in _production_files(str(settings.BASE_DIR)):
            found.extend(findings(path))
        self.assertEqual(found, [], 'Use timezone.localdate() / an aware datetime (117.137): ' + ', '.join(found))


class ProviderTimestampTests(SimpleTestCase):
    """PSA ticket timestamps were naive and saved in the install's zone, off by
    its UTC offset; they are UTC (117.137)."""

    def test_autotask_and_connectwise_z_times_are_utc(self):
        from integrations.providers.autotask import AutotaskProvider
        from integrations.providers.connectwise import ConnectWiseManageProvider
        for value in (AutotaskProvider._parse_datetime(None, '2023-01-15T10:30:00.000Z'),
                      AutotaskProvider._parse_datetime(None, '2023-01-15T10:30:00Z'),
                      ConnectWiseManageProvider._parse_datetime(None, '2023-01-15T10:30:00Z')):
            self.assertEqual(value.tzinfo, dt_timezone.utc)
            self.assertEqual((value.hour, value.minute), (10, 30))
        self.assertIsNone(AutotaskProvider._parse_datetime(None, 'nonsense'))
        self.assertIsNone(ConnectWiseManageProvider._parse_datetime(None, ''))

    def test_halo_zone_less_time_is_utc(self):
        from integrations.providers.halo import HaloPSAProvider
        value = HaloPSAProvider._parse_datetime(None, '2023-01-15T10:30:00.123')
        self.assertEqual(value.tzinfo, dt_timezone.utc)
        self.assertEqual(value.hour, 10)
        self.assertIsNone(HaloPSAProvider._parse_datetime(None, 'x'))

    @override_settings(TIME_ZONE='America/New_York')
    def test_datto_install_date_is_local_midnight_aware(self):
        from integrations.providers.rmm.datto import DattoRMMProvider
        sw = DattoRMMProvider.normalize_software(None, {'name': 'x', 'installDate': '2025-12-15'})
        value = sw['install_date']
        self.assertTrue(timezone.is_aware(value))
        local = timezone.localtime(value)
        self.assertEqual((local.year, local.month, local.day, local.hour), (2025, 12, 15, 0))

    def test_nessus_host_end_carries_utc(self):
        from threat_exposure.connectors.scanners import _nessus_time
        self.assertEqual(_nessus_time('Mon Dec 14 10:00:00 2026'), '2026-12-14T10:00:00+00:00')
        self.assertEqual(_nessus_time('garbage'), '')

    def test_mdm_date_only_is_utc(self):
        from mdm.providers.base import as_dt
        value = as_dt('2026-05-01')
        self.assertEqual(value.tzinfo, dt_timezone.utc)
        self.assertEqual((value.year, value.month, value.day, value.hour), (2026, 5, 1, 0))


@override_settings(TIME_ZONE='Pacific/Auckland')
class LocalFormValueTests(SimpleTestCase):
    def test_routing_datetime_local_value_is_aware_in_install_zone(self):
        from psa.routing.views import _dt
        value = _dt('2026-03-01T09:15')
        self.assertTrue(timezone.is_aware(value))
        self.assertEqual(timezone.localtime(value).hour, 9)
        self.assertIsNone(_dt('nope'))
