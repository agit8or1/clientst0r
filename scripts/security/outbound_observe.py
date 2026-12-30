#!/usr/bin/env python3
"""Watch which outside connections a throwaway installation attempts, without letting any data out.

    python3 scripts/security/outbound_observe.py --work FOLDER --python VENV/bin/python [--ref COMMIT] [--out FILE]

It unpacks a commit into FOLDER, creates a SQLite database with new keys and made-up data, and runs each scenario under
strace. strace makes every send call fail, so a name lookup or request is seen but never leaves the process; because no
name resolves, later requests that depend on an answer are not seen. Each scenario lists the names looked up, the
addresses connected to and the programs started. Linux only, needs strace; needs no root. Never point it at a real
installation: it refuses a folder that already holds one.

"Nothing observed" is true for the commit, the scenarios and the data below, and for nothing else.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENDS = 'sendto,sendmsg,sendmmsg'
STRACE = ['strace', '-f', '--seccomp-bpf', '-qq', '-s', '300', '-e', f'trace=connect,execve,{SENDS}',
          '-e', f'inject={SENDS}:error=ENETUNREACH', '-e', 'signal=none']

SEED = """
from django.contrib.auth import get_user_model
from core.models import Organization
from customer360.models import CustomerDomain
from docs.models import Document
from locations.models import Location
from monitoring.models import WebsiteMonitor
from psa.models import Ticket, TicketPriority, TicketStatus, TicketType, Queue
from vault.models import Password
user = get_user_model().objects.create_superuser('observer', 'observer@staff.example', 'x' * 20)
org = Organization.objects.create(name='Synthetic Customer', slug='synthetic-customer')
def first(model):
    return model.objects.order_by('pk').first()
Ticket.objects.create(organization=org, subject='Synthetic ticket', description='Made-up text', created_by=user,
                      queue=first(Queue), status=first(TicketStatus), priority=first(TicketPriority),
                      ticket_type=first(TicketType))
item = Password(organization=org, title='Synthetic item', username='nobody', created_by=user)
item.set_password('synthetic-password')
item.save()
WebsiteMonitor.objects.create(organization=org, name='Synthetic site', url='https://monitored.example/')
CustomerDomain.objects.create(organization=org, name='customer-domain.example.com', discovery_enabled=True)
Location.objects.create(organization=org, name='Synthetic site', street_address='1 Made-up Way', city='Nowhere',
                        postal_code='1', latitude=40.1, longitude=-74.1)
Document.objects.create(organization=org, title='Synthetic article', slug='synthetic-article', is_published=True,
                        content_type='html', body='<a href="https://linked.example/page">link</a>')
"""

FORCE_DUE = """
import datetime
from django.utils import timezone
from core.models import ScheduledTask
ScheduledTask.get_or_create_defaults()
past = timezone.now() - datetime.timedelta(minutes=5)
print('tasks forced due:', ScheduledTask.objects.filter(enabled=True).update(next_run_at=past, last_status='pending'))
print('tasks off by default:', ScheduledTask.objects.filter(enabled=False).count())
"""

PAGES = """
import json, pathlib
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from core.models import Organization
from psa.models import Ticket
from vault.models import Password
settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if 'Enforce2FA' not in m]
settings.SECURE_SSL_REDIRECT = False
org = Organization.objects.get(slug='synthetic-customer')
client = Client()
anonymous = Client().get(settings.LOGIN_URL if settings.LOGIN_URL.startswith('/') else reverse(settings.LOGIN_URL))
client.force_login(get_user_model().objects.get(username='observer'), backend='django.contrib.auth.backends.ModelBackend')
session = client.session
session['current_organization_id'] = org.pk
session.save()
pages = {
    'dashboard': reverse('core:dashboard'),
    'tickets': reverse('psa:ticket_list'),
    'ticket': reverse('psa:ticket_detail', args=[Ticket.objects.get(subject='Synthetic ticket').ticket_number]),
    'vault item form': reverse('vault:password_create'),
    'about': reverse('core:about'),
}
out = pathlib.Path('observed-pages')
out.mkdir(exist_ok=True)
result = {'login': anonymous.status_code}
(out / 'login.html').write_bytes(anonymous.content)
for name, url in pages.items():
    response = client.get(url, follow=True)
    result[name] = response.status_code
    (out / f'{name}.html').write_bytes(response.content)
print('PAGES ' + json.dumps(result))
"""


def prepare(work: Path, ref: str, python: str) -> tuple[Path, dict]:
    src = work / 'src'
    if src.exists():
        raise SystemExit(f'{src} already exists: use an empty folder')
    src.mkdir(parents=True)
    archive = work / 'source.tar'
    subprocess.run(['git', '-C', str(ROOT), 'archive', '-o', str(archive), ref], check=True)
    subprocess.run(['tar', '-xf', str(archive), '-C', str(src)], check=True)
    env = {'PATH': f'{Path(python).parent}:/usr/local/bin:/usr/bin:/bin', 'HOME': str(work), 'LANG': 'C.UTF-8',
           'APP_MASTER_KEY': base64.b64encode(secrets.token_bytes(32)).decode(), 'SECRET_KEY': secrets.token_urlsafe(48),
           'API_KEY_SECRET': secrets.token_urlsafe(48), 'DEBUG': 'False', 'ALLOWED_HOSTS': 'localhost,testserver',
           'DB_ENGINE': 'sqlite3', 'UPLOAD_ROOT': str(work / 'uploads'), 'PYTHONUNBUFFERED': '1'}
    return src, env


def stop_after(proc: subprocess.Popen, seconds: int) -> None:
    time.sleep(seconds)
    subprocess.run(['pkill', '-TERM', '-P', str(proc.pid)], check=False)
    try:
        proc.wait(30)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


class Watcher:
    def __init__(self, work: Path, src: Path, env: dict):
        self.logs, self.src, self.env, self.results = work / 'logs', src, env, {}
        self.logs.mkdir()

    def run(self, name: str, command: list[str], seconds: int = 0) -> str:
        log, out = self.logs / f'{name}.strace', self.logs / f'{name}.out'
        with out.open('wb') as sink:
            proc = subprocess.Popen([*STRACE, '-o', str(log), *command], cwd=self.src, env=self.env, stdout=sink,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            if seconds:
                stop_after(proc, seconds)
            proc.wait()
        text = out.read_text(errors='replace')
        self.results[name] = {'exitCode': proc.returncode, **read_trace(log.read_text(errors='replace'))}
        return text


def dns_names(line: str) -> set[str]:
    """Names in the DNS questions of one traced send call (strace prints the packet as an escaped string)."""
    names = set()
    for raw in re.findall(r'iov_base="((?:[^"\\]|\\.)*)"', line) + re.findall(r'sendto\([^,]+, "((?:[^"\\]|\\.)*)"', line):
        packet = raw.encode('latin-1').decode('unicode_escape').encode('latin-1')
        name = question(packet)
        if name:
            names.add(name)
    return names


def question(packet: bytes) -> str:
    labels, at = [], 12
    if len(packet) < 17 or packet[2:3] not in (b'\1', b'\0'):
        return ''
    while at < len(packet) and packet[at]:
        size = packet[at]
        label = packet[at + 1:at + 1 + size]
        if size > 63 or len(label) != size or not re.fullmatch(rb'[A-Za-z0-9_-]+', label):
            return ''
        labels.append(label.decode())
        at += size + 1
    return '.'.join(labels) if len(labels) > 1 else ''


def read_trace(text: str) -> dict:
    names, addresses, programs = set(), set(), set()
    for line in text.splitlines():
        if ' execve(' in line and line.rstrip().endswith('= 0'):
            programs.add(re.search(r'execve\("([^"]*)"', line)[1].rsplit('/', 1)[-1])
        elif 'send' in line:
            names |= dns_names(line)
        address = re.search(r'sin6?_port=htons\((\d+)\).*?"([0-9a-fA-F.:]+)"', line)
        if address and not address[2].startswith('127.') and address[2] != '::1' and address[1] not in ('0', '53'):
            addresses.add(f'{address[2]}:{address[1]}')
    return {'names': sorted(names), 'addresses': sorted(addresses), 'programs': sorted(programs)}


def without_search_suffix(names: list[str], suffixes: list[str]) -> list[str]:
    """The resolver retries a failed name with the machine's own search domain; that is not another destination."""
    return sorted({n for n in names if not any(n.endswith('.' + s) for s in suffixes)})


def search_domains() -> list[str]:
    lines = [ln.split() for ln in Path('/etc/resolv.conf').read_text().splitlines() if ln.startswith(('search', 'domain'))]
    return [d.strip('.') for line in lines for d in line[1:] if d != '.']


def page_hosts(src: Path) -> dict:
    """Hosts the browser would load from in the rendered pages, and in the scripts and styles those pages use."""
    sys.path.insert(0, str(Path(__file__).parent))
    from outbound_scan import scan_web
    pages = {}
    for page in sorted((src / 'observed-pages').glob('*.html')):
        text = page.read_text(errors='replace')
        assets = {src / 'static_collected' / p for p in re.findall(r'(?:src|href|data-[a-z-]+)="/static/([^"?]+\.(?:js|css))', text)}
        in_assets = {}
        for asset in sorted(a for a in assets if a.is_file()):
            loads = scan_web(str(asset), asset.read_text(errors='replace'))['loads']
            if loads:
                in_assets[str(asset.relative_to(src))] = sorted(loads)
        pages[page.stem] = {'markup': sorted(scan_web(page.name, text)['loads']), 'assets': in_assets,
                            'assetFiles': len(assets)}
    return pages


def shell(python: str, code: str) -> list[str]:
    return [python, 'manage.py', 'shell', '-c', code]


def observe_fresh(watch: Watcher, python: str) -> dict:
    """Installation, start and a scheduler pass without any customer data."""
    manage = [python, 'manage.py']
    watch.run('install-database', [*manage, 'migrate', '--noinput', '-v', '0'])
    for command in ('populate_doc_categories', 'seed_templates', 'seed_diagram_templates', 'populate_msp_kb'):
        watch.run(f'install-{command}', [*manage, command])
    watch.run('install-static', [*manage, 'collectstatic', '--noinput', '-v', '0'])
    watch.run('startup', [str(Path(python).parent / 'gunicorn'), '--workers', '2', '--bind',
                          f'unix:{watch.src}/observe.sock', 'config.wsgi:application'], seconds=30)
    return {'fresh': watch.run('prepare-fresh-pass', shell(python, FORCE_DUE)),
            'schedulerFresh': watch.run('scheduler-fresh', [*manage, 'run_scheduler'])}


def observe_data(watch: Watcher, python: str) -> dict:
    """Page views and a scheduler pass with made-up customer data."""
    watch.run('seed-service-desk', [python, 'manage.py', 'psa_seed_defaults'])
    watch.run('seed', shell(python, SEED))
    pages = watch.run('pages', shell(python, PAGES))
    watch.run('prepare-data-pass', shell(python, FORCE_DUE))
    return {'pages': pages, 'schedulerData': watch.run('scheduler-data', [python, 'manage.py', 'run_scheduler'])}


def task_lines(text: str) -> dict:
    return {'summary': re.findall(r'Scheduler completed:.*', text), 'forced': re.findall(r'tasks (?:forced|off).*', text),
            'failed': re.findall(r'✗ Failed: ([^\n]{0,160})', text)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--ref', default='HEAD')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    commit = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', f'{args.ref}^{{commit}}'], capture_output=True,
                            text=True, check=True).stdout.strip()
    src, env = prepare(args.work.resolve(), commit, args.python)
    watch = Watcher(args.work.resolve(), src, env)
    notes = observe_fresh(watch, args.python) | observe_data(watch, args.python)
    for result in watch.results.values():
        result['names'] = without_search_suffix(result['names'], search_domains())
    record = {'commit': commit, 'observedAt': dt.datetime.now(dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ'),
              'scenarios': watch.results, 'pages': page_hosts(src), 'notes': {
                  'pageStatus': re.findall(r'PAGES (.*)', notes['pages']), 'fresh': task_lines(notes['fresh']),
                  'schedulerFresh': task_lines(notes['schedulerFresh']), 'schedulerData': task_lines(notes['schedulerData'])}}
    text = json.dumps(record, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 1 if any(r['exitCode'] and n != 'startup' for n, r in watch.results.items()) else 0


if __name__ == '__main__':
    sys.exit(main())
