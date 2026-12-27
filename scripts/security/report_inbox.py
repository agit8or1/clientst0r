#!/usr/bin/env python3
"""Daily check of incoming security reports (docs/standards, "Security reports").

    python3 scripts/security/report_inbox.py                 # print, exit 1 when something needs an answer
    python3 scripts/security/report_inbox.py --write FILE    # also store the result (mode 0600; private advisories)

Reads the repository's private advisories and security-related open issues with
the signed-in `gh` account. Read-only: it never replies, publishes or closes.
Exit 0: nothing waiting. 1: something waits. 2: the check itself failed, which
is never the same as nothing waiting."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = 'agit8or1/clientst0r'
REPLY_HOURS = 48      # SECURITY.md: initial response
UPDATE_DAYS = 7       # SECURITY.md: status update
SECURITY_ISSUE = re.compile(r'GHSA-|CVE-|vulnerab|security (?:advisory|issue|report|hole|flaw)|exploit', re.I)


def when(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def classify(author, created, comments, owner, now):
    """(state, since) of one report; comments are (login, time) in any order.
    'answer': the reporter waits for us. 'update': answered, but silent for
    longer than the promised status update. 'ok': neither."""
    ours = [t for login, t in comments if login == owner]
    theirs = [t for login, t in comments if login != owner]
    if author == owner and not theirs:
        return 'ok', created
    if not ours:
        return 'answer', created
    unanswered = [t for t in theirs if t > max(ours)]
    if unanswered:
        return 'answer', min(unanswered)
    return ('update' if (now - max(ours)).days >= UPDATE_DAYS else 'ok'), max(ours)


def line(ref, title, state, since, now):
    hours = int((now - since).total_seconds() // 3600)
    age = f'{hours} h' if hours < 48 else f'{hours // 24} days'
    if state == 'answer':
        late = ' OVERDUE' if hours >= REPLY_HOURS else ''
        return f'ANSWER{late}: {ref}, waiting {age}: {title}'
    return f'UPDATE: {ref}, last reply {age} ago: {title}'


def gh(path):
    out = subprocess.run(['gh', 'api', '--paginate', '--slurp', path], capture_output=True, text=True,
                         timeout=120, check=True).stdout
    return [row for page in json.loads(out) for row in page]


def comments_of(path):
    return [((c.get('user') or {}).get('login', ''), when(c['created_at'])) for c in gh(path)]


def collect(repo, now, owner=None):
    owner = owner or repo.split('/')[0]
    lines, watched = [], 0

    def add(ref, title, author, created, path):
        nonlocal watched
        watched += 1
        state, since = classify(author, when(created), comments_of(path), owner, now)
        if state != 'ok':
            lines.append(line(ref, title, state, since, now))

    base = f'repos/{repo}'
    for a in gh(f'{base}/security-advisories?per_page=100'):
        if a['state'] in ('triage', 'draft'):
            add(a['ghsa_id'], a['summary'], (a.get('author') or {}).get('login', ''), a['created_at'],
                f"{base}/security-advisories/{a['ghsa_id']}/comments?per_page=100")
    for i in gh(f'{base}/issues?state=open&per_page=100'):
        if 'pull_request' not in i and SECURITY_ISSUE.search(f"{i['title']}\n{i.get('body') or ''}"):
            add(f"#{i['number']}", i['title'], i['user']['login'], i['created_at'],
                f"{base}/issues/{i['number']}/comments?per_page=100")
    return sorted(lines), watched


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--repo', default=REPO)
    parser.add_argument('--write', type=Path)
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    try:
        lines, watched = collect(args.repo, now)
        head = f'{len(lines)} of {watched} open security reports need attention' if lines else \
            f'Nothing waiting: {watched} open security reports, all answered'
        code = 1 if lines else 0
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        lines, head, code = [], f'CHECK FAILED ({type(exc).__name__}): report state unknown', 2
    text = '\n'.join([f'{now:%Y-%m-%d %H:%M} UTC. {head}.', *lines]) + '\n'
    if args.write:
        tmp = args.write.with_suffix('.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        tmp.replace(args.write)
    sys.stdout.write(text)
    return code


if __name__ == '__main__':
    sys.exit(main())
