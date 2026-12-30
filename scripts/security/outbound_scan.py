#!/usr/bin/env python3
"""Outbound drift check: a new external host or a new network call site needs a review.

    python3 scripts/security/outbound_scan.py            compare the tracked source with the allow-list
    python3 scripts/security/outbound_scan.py --list     print what the scanner sees, as JSON
    python3 scripts/security/outbound_scan.py --limits   print what this scanner cannot see

The allow-list is security/trust/outbound-allowlist.json. Every entry names the connection ids of
security/trust/inputs/connections.json it belongs to, or says why it is not a connection.

Exit 0: nothing new. Exit 1: something is not reviewed. Exit 2: the scan could not run, which is never a pass.
Standard library only; it runs no project code and makes no connection.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = 'security/trust/outbound-allowlist.json'
CONNECTIONS = 'security/trust/inputs/connections.json'

LIMITS = """\
This scanner reads source text. It cannot see:
- destinations an administrator types in (integration addresses, webhooks, mail servers, monitored sites);
- which program a variable names (the file that starts it is still listed as using subprocess);
- hosts built at run time from parts, read from the database, or returned by another service (redirects, next-page links);
- what a third-party Python package, a child process (pip-audit, apt, snyk, git) or the operating system contacts;
- network calls made through a module it does not know, through getattr/importlib, or from compiled code;
- hosts inside comments and docstrings, tests, Markdown, migrations, translations, bundled libraries under static/vendor,
  and the developer tooling folders listed in SKIP;
- the mobile app, whose source is not in this repository.
"No new destination" means only: no new literal host and no new known call site in the files it read."""

SKIP = re.compile(
    r'(^|/)(tests?|migrations|fixtures|test_?data|node_modules|locale)/|(^|/)(tests?_[^/]*|[^/]*_tests?|tests?|conftest)\.py$'
    r'|\.test\.ts$|^static/vendor/|^docs/(?!.*\.py$)|^\.github/|^user-guide/|^\.oss-scanner/'
    r'|^scripts/(bench|browser_tests|ci|connect_interop|demo|dev|e2e|oidc|office|quality|security|upgrade_rehearsal|ux)/'
    r'|^scripts/[^/]*(screenshot|walkthrough|gallery|demo_video|feature_graphic|iso3166)[^/]*$|^deploy/test-idp/')
WEB = {'.html', '.js', '.mjs', '.ts', '.css', '.svg', '.webmanifest'}
SHELL = {'.sh', '.service', '.timer', '.yml', '.yaml', '.conf', '.toml', '.example'}

# Top-level names (or dotted prefixes) whose import means "this file can open a connection", itself or through a program
# it starts (subprocess).
NETWORK_MODULES = (
    'aiohttp', 'anthropic', 'azure', 'boto3', 'botocore', 'django.core.mail', 'django_auth_ldap', 'dns', 'docker',
    'elasticsearch', 'exponent_server_sdk', 'firebase_admin', 'ftplib', 'geoip2', 'google', 'googleapiclient',
    'http.client', 'httpx', 'imaplib', 'kombu', 'ldap', 'ldap3', 'msal', 'netmiko', 'nmap', 'openai', 'paramiko',
    'pika', 'poplib', 'posthog', 'pysnmp', 'pywebpush', 'redis', 'requests', 'segment', 'sentry_sdk', 'slack_sdk',
    'smtplib', 'socket', 'socketserver', 'stripe', 'subprocess', 'telnetlib', 'twilio', 'urllib.request', 'urllib3', 'websocket',
    'websockets', 'whois', 'xmlrpc', 'opentelemetry', 'newrelic', 'ddtrace', 'mixpanel', 'analytics',
    'nexmo', 'plivo', 'telnyx', 'vonage',
)
# This project's own guarded clients: a file that uses one can reach the network without importing `requests`.
WRAPPERS = (
    'core.safe_http', 'core.github_api', 'core.sms', 'core.webhook_sender', 'agit8or_connect.http',
    'agit8or_connect.adapters.safe_http', 'integrations.m365docs.http', 'oidc_sso.http', 'security_alerts.adapters.http',
    'threat_exposure.http', 'backup_monitoring.providers._http', 'imports.migration.transport', 'office.net',
    'psa.webpush', 'psa.graph_outbound', 'docs.services.llm_providers',
)
COMMANDS = ('apt', 'apt-get', 'curl', 'dig', 'docker', 'eas', 'nmap', 'npm', 'npx', 'nslookup', 'ping', 'pip', 'pip3',
            'pip-audit', 'rsync', 'scp', 'sftp', 'snyk', 'ssh', 'ssh-keyscan', 'traceroute', 'wget', 'whois')
GIT_REMOTE = ('clone', 'fetch', 'ls-remote', 'pull', 'push')

URL = re.compile(r'(?:https?|wss?|ldaps?|ftps?|smtps?|imaps?)://(?:[^\s/@"\'<>]*@)?([A-Za-z0-9{}$%*_.-]+)', re.IGNORECASE)
PROTOCOL_RELATIVE = re.compile(r'(?:src|href)\s*=\s*["\']//([A-Za-z0-9.-]+\.[A-Za-z]{2,})', re.IGNORECASE)
HOST = re.compile(r'^(?=.{4,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$')
BARE_HOST = re.compile(r'^(?:[a-z0-9-]+\.)+(?:com|net|org|io|cloud|dev|date|gov|eu|us|test|ai|co|app)$')
RESERVED = re.compile(r'(^|\.)(example|test|invalid|localhost|local)$|(^|\.)example\.(com|net|org)$')

# Places in a page or script where the browser itself fetches the address.
LOADS = re.compile(
    r'<(?:script|img|iframe|source|video|audio|embed|object|track)\b[^>]*?\b(?:src|srcset|data)\s*=\s*["\']?$'
    r'|<link\b[^>]*?\bhref\s*=\s*["\']?$|<form\b[^>]*?\baction\s*=\s*["\']?$|url\(\s*["\']?$|@import\s+["\']?$'
    r'|(?:fetch|importScripts|import|WebSocket|EventSource|sendBeacon|tileLayer|open)\(\s*(?:["\'][A-Z]+["\']\s*,\s*)?["\'`]$'
    r'|\bfrom\s+["\']$|\.(?:src|action)\s*=\s*["\'`]$', re.IGNORECASE | re.DOTALL)


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, check=True)
    return [f for f in out.stdout.decode().split('\0') if f and not SKIP.search(f) and (root / f).is_file()]


def clean_host(raw: str) -> str:
    """A literal public host name, a `*.` pattern for a run-time first label, or '' for anything else."""
    host = raw.lower().rstrip('.')
    host = re.sub(r'^(?:[^.]*[{}$%*][^.]*\.)+', '*.', host)
    bare = host.removeprefix('*.')
    if not HOST.match(bare) or RESERVED.search(bare):
        return ''
    return host


def hosts_in(text: str) -> set[str]:
    return {h for h in map(clean_host, URL.findall(text)) if h}


def _matches(module: str, names: tuple[str, ...]) -> str:
    return next((n for n in names if module == n or module.startswith(n + '.')), '')


def _imports(node: ast.AST, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = node.module or ''
    if node.level:
        parts = package.split('.')
        base = '.'.join(parts[:len(parts) - node.level + 1] + ([base] if base else []))
    return [base] + [f'{base}.{a.name}' for a in node.names]


def _words(nodes: list[ast.expr]) -> list[str]:
    """Literal strings in a list, a path reduced to its last part."""
    return [n.value.rsplit('/', 1)[-1] for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _command(node: ast.AST) -> set[str]:
    """Network programs named in a literal argument list, such as ['git', '-C', path, 'fetch']."""
    if not isinstance(node, ast.List) or not node.elts:
        return set()
    words = _words(node.elts)
    found = {f'command:{w}' for w in words if w in COMMANDS}
    if 'git' in words or not isinstance(node.elts[0], ast.Constant):
        found |= {f'command:git {w}' for w in words if w in GIT_REMOTE}
    return found


def _git_call(node: ast.AST) -> set[str]:
    """A project helper called as git('fetch', ...) or self._git('push', ...)."""
    if not isinstance(node, ast.Call):
        return set()
    name = getattr(node.func, 'id', getattr(node.func, 'attr', ''))
    if name.strip('_') not in ('git', 'run_git'):
        return set()
    return {f'command:git {a.value}' for a in node.args if isinstance(a, ast.Constant) and a.value in GIT_REMOTE}


def _docstrings(tree: ast.AST) -> set[int]:
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, owners) and n.body and isinstance(n.body[0], ast.Expr)}


def _text_hosts(node: ast.AST, docstrings: set[int]) -> set[str]:
    if isinstance(node, ast.JoinedStr):
        joined = ''.join(p.value if isinstance(p, ast.Constant) else '{}' for p in node.values)
        return hosts_in(joined)
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in docstrings:
        return set()
    text = node.value
    if BARE_HOST.match(text) and not RESERVED.search(text):
        return {text}
    return hosts_in(text)


def _primitives(module: str) -> set[str]:
    network, wrapper = _matches(module, NETWORK_MODULES), _matches(module, WRAPPERS)
    return ({network} if network else set()) | ({f'wrapper:{wrapper}'} if wrapper else set())


def scan_python(path: str, text: str) -> dict:
    tree = ast.parse(text, filename=path)
    package = path.removesuffix('.py').removesuffix('/__init__').replace('/', '.')
    package = package if path.endswith('/__init__.py') else package.rpartition('.')[0]
    docstrings = _docstrings(tree)
    hosts, primitives = set(), set()
    for node in ast.walk(tree):
        hosts |= _text_hosts(node, docstrings)
        primitives |= _command(node) | _git_call(node)
        for module in _imports(node, package):
            primitives |= _primitives(module)
    return {'hosts': hosts, 'loads': set(), 'primitives': primitives}


def _strip_web_comments(text: str) -> str:
    text = re.sub(r'<!--.*?-->|\{#.*?#\}|\{%\s*comment.*?endcomment\s*%\}|/\*.*?\*/', '', text, flags=re.DOTALL)
    return re.sub(r'(?m)^\s*//.*$', '', text)


def scan_web(path: str, text: str) -> dict:
    text = _strip_web_comments(text)
    loads = {clean_host(h) for h in PROTOCOL_RELATIVE.findall(text)}
    hosts = set(loads)
    for match in URL.finditer(text):
        host = clean_host(match.group(1))
        hosts.add(host)
        if LOADS.search(text[max(0, match.start() - 400):match.start()]):
            loads.add(host)
    return {'hosts': hosts - {''}, 'loads': loads - {''}, 'primitives': set()}


def scan_shell(path: str, text: str) -> dict:
    lines = [line for line in text.splitlines() if not line.lstrip().startswith('#')]
    body = '\n'.join(lines)
    words = '|'.join(re.escape(c) for c in sorted(COMMANDS, key=len, reverse=True))
    found = {f'command:{w}' for w in re.findall(rf'(?:^|[\s;|&("\'/])({words})(?=\s+\S)', body, re.MULTILINE)}
    found |= {f'command:git {w}' for w in re.findall(rf'\bgit\b[^\n;|&]*?\s({"|".join(GIT_REMOTE)})\b', body)}
    images = {'docker.io'} if re.search(r'(?m)^\s*(?:image:|FROM)\s', body) else set()
    return {'hosts': hosts_in(body) | images, 'loads': set(), 'primitives': found}


def _is_shell(path: str, text: str) -> bool:
    name = path.rsplit('/', 1)[-1]
    return Path(path).suffix in SHELL or name.startswith('Dockerfile') or text.startswith('#!')


def scan_file(path: str, text: str) -> dict | None:
    if path.endswith('.py') or re.match(r'#!.*python', text):
        return scan_python(path, text)
    if Path(path).suffix in WEB:
        return scan_web(path, text)
    return scan_shell(path, text) if _is_shell(path, text) else None


def scan_tree(root: Path, files: list[str]) -> tuple[dict, list[str]]:
    """({path: findings}, [files that could not be read]). An unreadable file is an error, never "nothing found"."""
    seen, errors = {}, []
    for path in files:
        try:
            result = scan_file(path, (root / path).read_text(encoding='utf-8'))
        except UnicodeDecodeError:
            continue  # images, fonts and other binary files
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f'{path}: could not be scanned ({type(exc).__name__})')
            continue
        if result and any(result.values()):
            seen[path] = result
    return seen, errors


def _check_ids(kind: str, name: str, entry: dict, ids: set[str]) -> list[str]:
    linked = entry.get('connections', [])
    problems = [f'{kind} {name}: unknown connection id "{c}"' for c in linked if c not in ids]
    if not linked and not entry.get('reason'):
        problems.append(f'{kind} {name}: needs a connection id or a reason')
    return problems


def check_allowlist(allow: dict, ids: set[str]) -> list[str]:
    problems = []
    for name, entry in allow['hosts'].items():
        problems += _check_ids('host', name, entry, ids)
    for name, entry in allow['callSites'].items():
        problems += _check_ids('call site', name, entry, ids)
    return problems


def _host_problems(path: str, found: dict, allow: dict) -> list[str]:
    problems = [f'{path}: new external host {h}' for h in sorted(found['hosts']) if h not in allow['hosts']]
    for host in sorted(found['loads']):
        entry = allow['hosts'].get(host)
        if entry is not None and not entry.get('connections'):
            problems.append(f'{path}: the browser loads from {host}, which is reviewed only as "{entry["reason"]}"')
    return problems


def _site_problems(path: str, found: dict, allow: dict) -> list[str]:
    if not found['primitives']:
        return []
    entry = allow['callSites'].get(path)
    if entry is None:
        return [f'{path}: new network call site ({", ".join(sorted(found["primitives"]))})']
    problems = [f'{path}: new network primitive {p}' for p in sorted(found['primitives'] - set(entry['primitives']))]
    # A host reviewed elsewhere is still a new destination for this call site.
    return problems + [f'{path}: host {h} is new in this call site'
                       for h in sorted(found['hosts'] - set(entry.get('hosts', []))) if h in allow['hosts']]


def compare(seen: dict, allow: dict) -> list[str]:
    problems = []
    for path in sorted(seen):
        problems += _host_problems(path, seen[path], allow) + _site_problems(path, seen[path], allow)
    return problems


def unused(seen: dict, allow: dict) -> list[str]:
    hosts = set().union(*(f['hosts'] for f in seen.values())) if seen else set()
    sites = {p for p, f in seen.items() if f['primitives']}
    return ([f'host {h}' for h in sorted(set(allow['hosts']) - hosts)]
            + [f'call site {p}' for p in sorted(set(allow['callSites']) - sites)])


def as_json(seen: dict) -> str:
    return json.dumps({p: {k: sorted(v) for k, v in f.items()} for p, f in sorted(seen.items())}, indent=1)


def report(seen: dict, problems: list[str], leftovers: list[str], files: int) -> int:
    for line in problems:
        print(f'FAIL  {line}')
    for line in leftovers:
        print(f'WARNING  {line} is in the allow-list but was not found')
    hosts = len(set().union(*(f['hosts'] for f in seen.values()))) if seen else 0
    sites = sum(1 for f in seen.values() if f['primitives'])
    print(f'{"FAIL" if problems else "PASS"}: {files} files read, {hosts} literal hosts and {sites} call sites seen, '
          f'{len(problems)} not reviewed. Run with --limits for what this scanner cannot see.')
    if problems:
        print(f'Review each one, describe it in {CONNECTIONS}, then add it to {ALLOWLIST}.')
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--limits', action='store_true')
    args = parser.parse_args(argv)
    if args.limits:
        print(LIMITS)
        return 0
    try:
        files = tracked_files(args.root)
        seen, errors = scan_tree(args.root, files)
        if args.list:
            print(as_json(seen))
            return 2 if errors else 0
        allow = json.loads((args.root / ALLOWLIST).read_text(encoding='utf-8'))
        ids = {c['id'] for c in json.loads((args.root / CONNECTIONS).read_text(encoding='utf-8'))}
        problems = check_allowlist(allow, ids) + compare(seen, allow)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f'UNAVAILABLE: the scan could not run ({type(exc).__name__}: {exc})')
        return 2
    if errors or not files:
        print('\n'.join(errors) or 'no files to read')
        print('UNAVAILABLE: the scan is incomplete')
        return 2
    return report(seen, problems, unused(seen, allow), len(files))


if __name__ == '__main__':
    sys.exit(main())
