#!/usr/bin/env python3
"""Write docs/security/trust/OUTBOUND_CONNECTIONS.md from the reviewed connection list.

    python3 scripts/security/outbound_doc.py           write the page
    python3 scripts/security/outbound_doc.py --check   exit 1 when the page is not current, 2 when it can't be built

Inputs: security/trust/inputs/connections.json and security/trust/outbound-observation.json. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONNECTIONS = 'security/trust/inputs/connections.json'
OBSERVATION = 'security/trust/outbound-observation.json'
PAGE = 'docs/security/trust/OUTBOUND_CONNECTIONS.md'
BLOB = 'https://github.com/agit8or1/clientst0r/blob'
DEFAULTS = {True: 'Yes', False: 'No', None: 'Depends'}
FIELDS = (('Destination', 'destination'), ('Purpose', 'purpose'), ('Started by', 'component'), ('When', 'trigger'),
          ('What is sent', 'data'), ('How to turn it off', 'disable'), ('Without it', 'offlineImpact'),
          ('Limits', 'limitations'))
INTRO = """\
# Outbound connections

Every connection that Clientst0r can start, from the server or from the browser of a user. This page is generated from
`security/trust/inputs/connections.json`; edit that file and run `python3 scripts/security/outbound_doc.py`.

* Reviewed version: {version}, commit [`{short}`]({blob}).
* **On after installation** means that nobody has to turn it on. It still waits for its trigger: the password
  check, for example, does nothing until a password is stored.
* "Partial" means that the entry comes from reading the source. "Verified" means that the attempt was also seen on a
  throwaway installation, described at the end.
* Use the search of your browser or `grep` on this file to find a host, a feature or a data type.

The review found no component that reports usage, errors or customer data to the project by itself. It covered the source
and the names of the locked Python requirements of this version; none was seen in the scenarios below either. The hosts that
do answer a request see what every web server sees: the address of the server or user, and the time.
"""


class PageError(Exception):
    """An input the page can't be built from."""


def cell(text: object) -> str:
    return str(text).replace('|', '\\|').replace('\n', ' ')


def overview(rows: list[dict]) -> list[str]:
    out = ['## Overview', '', '| Connection | Destination | On after installation | Status |', '|---|---|---|---|']
    for row in rows:
        out.append(f'| [{row["id"]}](#{row["id"]}) | {cell(row["destination"])} | {DEFAULTS[row["enabledByDefault"]]} '
                   f'| {row["status"].capitalize()} |')
    return out


def evidence(row: dict) -> str:
    links = []
    for item in row['evidence']:
        first, _, last = item.get('lines', '').partition('-')
        anchor = f'#L{first}' + (f'-L{last}' if last else '') if first else ''
        links.append(f'[{item["path"]}]({BLOB}/{row["reviewedCommit"]}/{item["path"]}{anchor})')
    return ', '.join(links)


def detail(row: dict) -> list[str]:
    out = [f'### {row["id"]}', '', '| | |', '|---|---|']
    out += [f'| {title} | {cell(row[name])} |' for title, name in FIELDS]
    out += [f'| On after installation | {DEFAULTS[row["enabledByDefault"]]} |', f'| Source | {evidence(row)} |', '']
    return out


def groups(rows: list[dict]) -> list[str]:
    out = []
    for name in dict.fromkeys(row['group'] for row in rows):
        out += [f'## {name}', '']
        for row in (r for r in rows if r['group'] == name):
            out += detail(row)
    return out


def names(items: list[str]) -> str:
    return ', '.join(f'`{i}`' for i in items) or 'none'


def observation(seen: dict) -> list[str]:
    out = ['## Observed on a throwaway installation', '', seen['summary'], '', f'* Commit: `{seen["commit"]}`',
           f'* Date: {seen["observedAt"]}', f'* System: {seen["system"]}', '* Command: `scripts/security/outbound_observe.py`',
           '', '| Scenario | What ran | Outside names looked up | Outside addresses |', '|---|---|---|---|']
    out += [f'| {s["name"]} | {cell(s["what"])} | {names(s["names"])} | {names(s["addresses"])} |' for s in seen['scenarios']]
    out += ['', '| Page as sent by the server | Outside hosts the page loads from | Hosts in the scripts and styles it uses |',
            '|---|---|---|']
    out += [f'| {p["name"]} | {names(p["markup"])} | {names(p["assets"])} |' for p in seen['pages']]
    return out + ['', 'Limits of this observation:', '', *[f'* {limit}' for limit in seen['limits']]]


def render(rows: list[dict], seen: dict) -> str:
    commits = {row['reviewedCommit'] for row in rows}
    if len(commits) != 1:
        raise PageError('the entries were reviewed at different commits; this page describes one version')
    commit = commits.pop()
    lines = [INTRO.format(version=rows[0]['version'], short=commit[:12], blob=f'{BLOB}/{commit}'.replace('/blob/', '/tree/'))]
    lines += overview(rows) + [''] + groups(rows) + observation(seen)
    lines += ['', '## Keeping this list current', '',
              '`python3 scripts/security/outbound_scan.py` compares the source with `security/trust/outbound-allowlist.json` and',
              'fails when a new host or a new place that can open a connection appears. `--limits` prints what it can\'t see, for',
              'example addresses an administrator enters and what other programs contact.', '']
    return '\n'.join(lines)


def build(root: Path) -> str:
    rows = json.loads((root / CONNECTIONS).read_text(encoding='utf-8'))
    if not rows:
        raise PageError('the connection list is empty')
    return render(rows, json.loads((root / OBSERVATION).read_text(encoding='utf-8')))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args(argv)
    page = args.root / PAGE
    try:
        text = build(args.root)
        current = page.read_text(encoding='utf-8') if page.exists() else ''
    except (OSError, ValueError, KeyError, TypeError, PageError) as exc:
        print(f'UNAVAILABLE: {type(exc).__name__}: {exc}')
        return 2
    if args.check:
        print(f'PASS: {PAGE} is current' if text == current else f'FAIL: {PAGE} is not current; run {Path(__file__).name}')
        return 0 if text == current else 1
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(text, encoding='utf-8')
    print(f'wrote {PAGE}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
