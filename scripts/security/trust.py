#!/usr/bin/env python3
"""Security claims as data: build, validate and watch security/trust-v1.json (format: security/trust/README.md).

    trust.py build [--runs]      write security/trust-v1.json and docs/security/trust/EVIDENCE.md
    trust.py check               CI: valid inputs, generated files current, no unreviewed change to watched code
    trust.py review PATH --note  record that a watched file was reviewed in its present form
    trust.py validate FILE       check any file against the shared contract

Standard library only. Results of GitHub runs are read only with --runs, through `gh`, and are accepted only for the
same repository, workflow, event and commit.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ROOT / 'security' / 'trust' / 'inputs'
OUT = ROOT / 'security' / 'trust-v1.json'
DOC = ROOT / 'docs' / 'security' / 'trust' / 'EVIDENCE.md'
REPO = 'agit8or1/clientst0r'
BLOB = f'https://github.com/{REPO}/blob/'
HOSTS = {'github.com', 'api.scorecard.dev', 'scorecard.dev', 'ghcr.io', 'mspzero.com'}
STATUSES = {'verified', 'partial', 'failed', 'unknown', 'stale', 'not_applicable'}
RESULTS = {'pass', 'fail', 'skipped', 'cancelled', 'unavailable', 'pending'}
DEFAULTS = {'on', 'off', 'conditional', 'unknown'}
CONCLUSIONS = {'success': 'pass', 'failure': 'fail', 'timed_out': 'fail', 'startup_failure': 'fail',
               'skipped': 'skipped', 'cancelled': 'cancelled'}
SHA = re.compile(r'^[0-9a-f]{40}$')
SHA256 = re.compile(r'^(sha256:)?[0-9a-f]{64}$')
ID = re.compile(r'^[a-z0-9][a-z0-9._-]{1,79}$')
TIME = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$')
STR, NULLSTR = (str,), (str, type(None))
COMMON = {'id': STR, 'version': NULLSTR, 'commit': NULLSTR, 'reviewedAt': NULLSTR, 'evidence': (list,), 'status': STR,
          'limitations': STR}
FIELDS = {
    'claims': dict.fromkeys(('title', 'summary', 'defaultState', 'setup', 'method'), STR),
    'checks': {'name': STR, 'scope': STR, 'result': STR, 'runUrl': NULLSTR},
    'connections': {**dict.fromkeys(('component', 'destination', 'purpose', 'trigger', 'data', 'disable',
                                     'offlineImpact'), STR), 'enabledByDefault': (bool, type(None))},
    'artifacts': dict.fromkeys(('kind', 'url', 'sha256', 'verification'), NULLSTR),
}
ENUMS = {'status': STATUSES, 'result': RESULTS, 'defaultState': DEFAULTS}


class TrustError(Exception):
    """An input that can't be published."""


# -- the shared contract ---------------------------------------------------------------------

def https(url) -> bool:
    try:
        parts = urlsplit(url)
    except (ValueError, AttributeError, TypeError):
        return False
    return parts.scheme == 'https' and bool(parts.hostname) and not parts.username


def parse_time(value):
    """A UTC time, or None for anything else (a well-formed but impossible date included)."""
    if not isinstance(value, str) or not TIME.match(value):
        return None
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None


def _evidence_problems(item):
    for url in item['evidence'] if isinstance(item.get('evidence'), list) else ():
        if not https(url):
            yield f'evidence is not an HTTPS address: {url!r}'
        elif urlsplit(url).hostname not in HOSTS:
            yield f'evidence host not allowed: {urlsplit(url).hostname}'


def _verified_problems(item):
    if item.get('status') != 'verified':
        return
    if not item.get('evidence'):
        yield 'verified without evidence'
    if not item.get('commit'):
        yield 'verified without an exact commit'
    if not item.get('reviewedAt'):
        yield 'verified without a review date'
    if item.get('result', 'pass') != 'pass':
        yield f'verified with result {item["result"]}'


def _shape_problems(item, fields):
    for name, types in fields.items():
        if name not in item:
            yield f'{name} is missing'
        elif not isinstance(item[name], types):
            yield f'{name} has the wrong type'
        elif name in ENUMS and item[name] not in ENUMS[name]:
            yield f'{name} is not an accepted value: {item[name]!r}'


def _time_problems(when, now):
    parsed = parse_time(when)
    if parsed is None:
        yield 'reviewedAt is not a UTC time'
    elif parsed > now + dt.timedelta(minutes=10):
        yield 'reviewedAt is in the future'


def _value_problems(item, now):
    if not ID.match(str(item.get('id') or '')):
        yield 'id is not a short lower-case name'
    if item.get('commit') is not None and not SHA.match(str(item['commit'])):
        yield 'commit is not a full SHA'
    if item.get('sha256') and not SHA256.match(str(item['sha256'])):
        yield 'sha256 is not a SHA-256 value'
    for name in ('runUrl', 'url'):
        if item.get(name) and not https(item[name]):
            yield f'{name} is not an HTTPS address'
    if item.get('reviewedAt') is not None:
        yield from _time_problems(item['reviewedAt'], now)


def _item_problems(kind, item, now):
    if not isinstance(item, dict):
        yield 'is not an object'
        return
    yield from _shape_problems(item, {**COMMON, **FIELDS[kind]})
    yield from _value_problems(item, now)
    yield from _evidence_problems(item)
    yield from _verified_problems(item)


def _root_problems(data, repo):
    if type(data.get('schemaVersion')) is not int or data['schemaVersion'] != 1:
        yield 'schemaVersion must be the integer 1'
    if data.get('repo') != repo:
        yield f'repo must be {repo}'
    for name in ('policyUrl', 'reportUrl'):
        if name not in data or (data[name] is not None and not https(data[name])):
            yield f'{name} must be an HTTPS address or null'


def validate(data, repo=REPO, now=None) -> list:
    """Everything wrong with a trust-v1 document; an empty list when it meets the contract."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if not isinstance(data, dict):
        return ['the document is not an object']
    found = list(_root_problems(data, repo))
    for kind in FIELDS:
        rows = data.get(kind)
        if not isinstance(rows, list):
            found.append(f'{kind} must be an array')
            continue
        seen = set()
        for n, item in enumerate(rows):
            name = item.get('id', n) if isinstance(item, dict) else n
            found += [f'{kind}[{name}]: {p}' for p in _item_problems(kind, item, now)]
            if name in seen:
                found.append(f'{kind}[{name}]: id used twice')
            seen.add(name)
    return found


# -- reviewed inputs -> document ---------------------------------------------------------------

def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=False)


def blob(commit, path):
    """The file's text at a commit, or None."""
    done = git('show', f'{commit}:{path}')
    return done.stdout if done.returncode == 0 else None


def _range(lines, text, where):
    match = re.fullmatch(r'(\d+)(?:-(\d+))?', str(lines))
    if not match:
        raise TrustError(f'{where}: lines must look like 12 or 12-40')
    first, last = int(match[1]), int(match[2] or match[1])
    if not 1 <= first <= last <= len(text.splitlines()):
        raise TrustError(f'{where}: lines {lines} are outside the file')
    return f'#L{first}-L{last}' if last > first else f'#L{first}'


def _test_line(name, text, where):
    method = re.escape(name.rsplit('.', 1)[-1])
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(rf'\s*(?:async\s+)?(?:def|class)\s+{method}\b', line):
            return f'#L{n}'
    raise TrustError(f'{where}: no test named {name}')


def evidence_url(entry, commit, where):
    if 'url' in entry:
        return entry['url']
    path = entry['path']
    text = blob(commit, path)
    if text is None:
        raise TrustError(f'{where}: {path} is not in {commit[:12]}')
    anchor = ''
    if entry.get('lines'):
        anchor = _range(entry['lines'], text, f'{where} {path}')
    elif entry.get('test'):
        anchor = _test_line(entry['test'], text, f'{where} {path}')
    return f'{BLOB}{commit}/{path}{anchor}'


def changed_since(item, release):
    """Cited files that differ between the review and the release now published."""
    paths = {e['path'] for e in item.get('evidence', ()) if 'path' in e}
    commit = item.get('reviewedCommit')
    if not paths or not commit or commit == release:
        return []
    return sorted(p for p in paths if blob(commit, p) != blob(release, p))


def publish(kind, item, release):
    """One input item as the contract wants it. Carries nothing over to changed code."""
    where = f'{kind}[{item.get("id")}]'
    out = {name: item.get(name) for name in ('id', 'version', *FIELDS[kind])}
    commit = item.get('reviewedCommit')
    out.update(commit=commit, reviewedAt=item.get('reviewedAt'), status=item.get('status', 'unknown'),
               limitations=item.get('limitations', ''),
               evidence=[evidence_url(e, commit, where) for e in item.get('evidence', ())])
    changed = changed_since(item, release)
    if changed and out['status'] in ('verified', 'partial'):
        out['status'] = 'stale'
        out['limitations'] = f'Reviewed before these files changed: {", ".join(changed)}. {out["limitations"]}'.strip()
    return out


def read_inputs(kind) -> list:
    files = sorted(INPUTS.glob('claims-*.json')) if kind == 'claims' else [INPUTS / f'{kind}.json']
    rows = []
    for path in files:
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
            rows += data if isinstance(data, list) else data[kind]
    return rows


def release_commit(at='HEAD') -> str:
    tags = git('tag', '--list', 'v[0-9]*', '--merged', at, '--sort=-version:refname').stdout.split()
    if not tags:
        raise TrustError('no release tag in this history (fetch the tags)')
    return git('rev-parse', f'{tags[0]}^{{commit}}').stdout.strip()


def releases_to_check() -> list:
    """The newest release and, on the release commit itself, also the one before: a
    commit can't hold a review that names its own id, so that follows in the next commit."""
    newest = release_commit()
    if newest != git('rev-parse', 'HEAD').stdout.strip() or git('rev-parse', '-q', '--verify', 'HEAD^').returncode:
        return [newest]
    try:
        return [newest, release_commit('HEAD^')]
    except TrustError:
        return [newest]


def build(results=None, release=None) -> dict:
    release = release or release_commit()
    data = {'schemaVersion': 1, 'repo': REPO, 'policyUrl': f'https://github.com/{REPO}/blob/main/SECURITY.md',
            'reportUrl': f'https://github.com/{REPO}/security/advisories/new'}
    for kind in FIELDS:
        data[kind] = [publish(kind, item, release) for item in read_inputs(kind)]
    for check in data['checks']:
        check.update((results or {}).get(check['id'], {}))
    return data


# -- results of GitHub runs --------------------------------------------------------------------

def matching_run(check, runs, commit):
    """The newest run of exactly this repository, workflow, event and commit."""
    path = f'.github/workflows/{check["workflow"]}'
    fits = [r for r in runs if r.get('head_sha') == commit and r.get('event') == check['event']
            and str(r.get('path', '')).split('@')[0] == path
            and (r.get('repository') or {}).get('full_name') == REPO]
    return max(fits, key=lambda r: r['created_at'], default=None)


def overlay(check, runs, commit, version):
    """What a check's row says about `commit`. Nothing but a completed success is a pass."""
    run = matching_run(check, runs, commit)
    out = {'version': version, 'commit': commit, 'evidence': [], 'runUrl': None, 'reviewedAt': None,
           'result': 'unavailable', 'status': 'unknown'}
    if run is None:
        return out
    done = run.get('status') == 'completed'
    result = CONCLUSIONS.get(run.get('conclusion') or '', 'unavailable') if done else 'pending'
    out.update(result=result, runUrl=run['html_url'], evidence=[run['html_url']], reviewedAt=run['updated_at'],
               status={'pass': 'verified', 'fail': 'failed'}.get(result, 'unknown'))
    return out


def live_results(checks, commit, version):
    found = subprocess.run(['gh', 'api', f'repos/{REPO}/actions/runs?head_sha={commit}&per_page=100'],
                           capture_output=True, text=True, check=False, timeout=60)
    runs = json.loads(found.stdout)['workflow_runs'] if found.returncode == 0 else []
    return {c['id']: overlay(c, runs, commit, version) for c in checks if c.get('workflow')}


def _carried(check, release):
    row = {k: check[k] for k in ('version', 'commit', 'evidence', 'runUrl', 'reviewedAt', 'result', 'status')}
    if row['commit'] != release and row['status'] == 'verified':
        row['status'] = 'stale'
    return row


def carried_results(release=None):
    """The dated results already published, for builds that don't ask GitHub."""
    if not OUT.exists():
        return {}
    release = release or release_commit()
    known = {c['id'] for c in read_inputs('checks') if c.get('workflow')}
    published = json.loads(OUT.read_text(encoding='utf-8'))['checks']
    return {c['id']: _carried(c, release) for c in published if c['id'] in known}


# -- the page people read ------------------------------------------------------------------------

LABEL = {'verified': 'Verified', 'partial': 'Partly verified', 'failed': 'Failed', 'unknown': 'Unknown',
         'stale': 'Stale: needs a new review', 'not_applicable': 'Not applicable'}


def _cell(value):
    return str(value if value not in (None, '') else '—').replace('|', '\\|').replace('\n', ' ')


def _links(item):
    return ' '.join(f'[{n}]({u})' for n, u in enumerate(item['evidence'], 1)) or '—'


def _table(head, rows):
    lines = ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)]
    return '\n'.join(lines + ['| ' + ' | '.join(_cell(c) for c in row) + ' |' for row in rows])


def _day(item):
    return item['reviewedAt'][:10] if item['reviewedAt'] else 'not reviewed'


def page(data) -> str:
    intro = ((DOC.parent / 'EVIDENCE_INTRO.md').read_text(encoding='utf-8').rstrip()
             if (DOC.parent / 'EVIDENCE_INTRO.md').exists() else '# Security evidence')
    checks = _table(('Check', 'What it covers', 'Result', 'Date', 'Commit', 'Run', 'Limits'), [
        (c['name'], c['scope'], f'{c["result"]} ({LABEL[c["status"]]})', _day(c), (c['commit'] or '')[:12],
         f'[run]({c["runUrl"]})' if c['runUrl'] else '—', c['limitations']) for c in data['checks']])
    artifacts = _table(('Artifact', 'Status', 'Reviewed', 'SHA-256', 'How to verify', 'Limits'), [
        (f'[{a["kind"]}]({a["url"]})' if a['url'] else a['kind'], LABEL[a['status']], _day(a), a['sha256'],
         a['verification'], a['limitations']) for a in data['artifacts']])
    claims = _table(('Statement', 'Default', 'Status', 'Reviewed', 'Setup', 'Limits', 'Evidence'), [
        (f'**{c["title"]}.** {c["summary"]}', c['defaultState'], LABEL[c['status']], f'{c["version"]}, {_day(c)}',
         c['setup'], c['limitations'], _links(c)) for c in data['claims']])
    return (f'{intro}\n\n<!-- Generated by scripts/security/trust.py from security/trust/inputs. Do not edit. -->\n\n'
            f'## Checks\n\n{checks}\n\n## Release files\n\n{artifacts}\n\n## Statements\n\n{claims}\n')


# -- watched code --------------------------------------------------------------------------------

def digest(path) -> str:
    file = ROOT / path
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else 'missing'


def watch_problems() -> list:
    path = INPUTS / 'watch.json'
    rows = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    return [f'{name} changed since its last security review. Check the statements that cite it, then run '
            f'"python3 scripts/security/trust.py review {name} --note \'what you checked\'"'
            for name, row in sorted(rows.items()) if digest(name) != row['sha256']]


def review(name, note):
    path = INPUTS / 'watch.json'
    rows = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if digest(name) == 'missing':
        raise TrustError(f'{name} is not a file here')
    rows[name] = {'sha256': digest(name), 'reviewedAt': f'{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}',
                  'note': note}
    path.write_text(json.dumps(dict(sorted(rows.items())), indent=1, ensure_ascii=False) + '\n', encoding='utf-8')


# -- commands ------------------------------------------------------------------------------------

def dump(data) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + '\n'


def do_build(args) -> list:
    release = release_commit()
    version = git('describe', '--tags', '--abbrev=0', release).stdout.strip().lstrip('v')
    data = build(live_results(read_inputs('checks'), release, version) if args.runs else carried_results())
    found = validate(data)
    if not found:
        OUT.write_text(dump(data), encoding='utf-8')
        DOC.parent.mkdir(parents=True, exist_ok=True)
        DOC.write_text(page(data), encoding='utf-8')
    return found


def do_check(_args) -> list:
    found = []
    for release in reversed(releases_to_check()):  # what the newest release needs is reported last
        data = build(carried_results(release), release)
        found = validate(data)
        for path, text in ((OUT, dump(data)), (DOC, page(data))):
            if not path.exists() or path.read_text(encoding='utf-8') != text:
                found.append(f'{path.relative_to(ROOT)} is out of date: run python3 scripts/security/trust.py build')
        if not found:
            break
    return found + watch_problems()


def do_review(args) -> list:
    review(args.path, args.note)
    return []


def do_validate(args) -> list:
    return validate(json.loads(Path(args.file).read_text(encoding='utf-8')))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(required=True)
    one = sub.add_parser('build')
    one.add_argument('--runs', action='store_true', help='read the latest results from GitHub')
    one.set_defaults(run=do_build)
    sub.add_parser('check').set_defaults(run=do_check)
    one = sub.add_parser('review')
    one.add_argument('path')
    one.add_argument('--note', required=True)
    one.set_defaults(run=do_review)
    one = sub.add_parser('validate')
    one.add_argument('file')
    one.set_defaults(run=do_validate)
    args = parser.parse_args(argv)
    try:
        found = args.run(args)
    except (TrustError, json.JSONDecodeError) as exc:
        found = [str(exc)]
    for line in found:
        print(f'::error::{line}')
    if not found:
        print('trust: OK')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
