"""The redacted report: one dictionary behind the printable page and the JSON export.

Built from named fields only: the ``details`` of a check, the reason, owner
and author of an exception, and everything else that can hold a name are never
read here. ``scrub`` is a second line of defence for the remaining text."""
from __future__ import annotations

import re
from datetime import UTC
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone

from . import engine
from .base import STATES, UNKNOWN

SCHEMA_VERSION = 1
STATEMENT = ('This report states what Clientst0r could observe about its own configuration at the times shown. It is '
             'not a certification, an audit, a penetration test or a statement of compliance.')
SCOPE = ('This Clientst0r installation: its settings, accounts, stored results and records. Customer systems and '
         'their health are not covered. Evidence about the released product is published separately.')
LIMITATIONS = (
    'Unknown means not measured. It is never counted as a pass.',
    ('Disk encryption, the database connection, the web server or proxy, network firewalls and backups made by other '
     'means are outside what Clientst0r can see.'),
    'Each check reads stored settings and records. It does not attack the installation or test staff.',
    'Results can change after the time shown for each check.',
    'Names, addresses, hosts, paths and the text of exceptions are left out of this version.',
)
WITHHELD = '[removed]'
_PATTERNS = (
    re.compile(r'\b[a-z][a-z0-9+.-]*://\S+', re.IGNORECASE),                              # URLs
    re.compile(r'[^\s@<>"\']+@[^\s@<>"\']+\.[^\s@<>"\']+'),                       # e-mail addresses
    re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b(?:/\d{1,2})?'),                      # IPv4
    re.compile(r'(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])', re.IGNORECASE),  # IPv6
    re.compile(r'(?<![\w/])~?(?:/[\w.@+-]+){2,}/?'),                              # absolute paths
)


def _own_hosts():
    from core.models import SystemSetting
    row = SystemSetting.get_settings()
    hosts = {urlsplit((row.site_url or '').strip()).hostname, (row.portal_hostname or '').strip()}
    hosts |= {h.lstrip('.') for h in settings.ALLOWED_HOSTS if h not in ('*', 'testserver')}
    return sorted((h for h in hosts if h and len(h) > 3), key=len, reverse=True)


def scrub(text, hosts=()):
    for pattern in _PATTERNS:
        text = pattern.sub(WITHHELD, text)
    for host in hosts:
        text = re.sub(re.escape(host), WITHHELD, text, flags=re.IGNORECASE)
    return text


def _iso(when):
    return when.astimezone(UTC).isoformat(timespec='seconds')


def _exception(e):
    """No reason, owner or author: they are free text or names."""
    return {'checkId': e.check_id, 'status': e.status(), 'stateWhenAccepted': e.state_at_start,
            'acceptedAt': _iso(e.created_at), 'expiresAt': _iso(e.expires_at),
            'endedAt': _iso(e.ended_at) if e.ended_at else None,
            'reasonRecorded': bool(e.reason), 'ownerRecorded': bool(e.owner_name)}


def _check(row, hosts):
    check, result = row['check'], row['result']
    return {'id': check.id, 'area': check.area, 'title': check.title, 'severity': check.severity,
            'state': row['state'], 'affectedScope': scrub(result['scope'], hosts),
            'observed': scrub(result['observed'], hosts), 'reason': scrub(result['reason'], hosts),
            'checkedAt': _iso(row['checked_at']), 'recommendedSteps': list(check.steps), 'verification': check.verify,
            'rollback': check.rollback, 'coveredByException': row['exception'] is not None}


def build():
    data, hosts = engine.overview(), _own_hosts()
    rows = [_check(r, hosts) for r in data['rows']]
    return {
        'schemaVersion': SCHEMA_VERSION, 'kind': 'clientst0r-security-center', 'product': 'Clientst0r',
        'version': data['version'], 'commit': data['commit'] or None,
        'generatedAt': _iso(timezone.now()), 'oldestCheckAt': _iso(data['checked_at']),
        'redacted': True, 'statement': STATEMENT, 'scope': SCOPE, 'limitations': list(LIMITATIONS),
        'stateMeanings': {state: meaning for state, (_l, _t, meaning) in STATES.items()},
        'summary': {**data['counts'], 'total': len(rows), 'coveredByException': data['covered']},
        'checks': rows, 'exceptions': [_exception(e) for e in data['history']],
        'notMeasured': [r['id'] for r in rows if r['state'] == UNKNOWN],
    }
