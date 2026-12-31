"""Reads the official pages behind the bundled policies and notes a change (158.6).

Only addresses that came with this release are read, and only on the hosts
below: an imported policy can't make the server fetch anything. Nothing about
this installation is sent. A change asks a person to look; no rule changes.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path

from django.utils import timezone

from core import safe_http

from . import policies, switches
from .models import SourceCheck

log = logging.getLogger('crypto_security.sources')
HOSTS = frozenset({'csrc.nist.gov', 'www.nist.gov', 'www.bsi.bund.de', 'www.ncsc.gov.uk'})
TYPES = frozenset({'text/html', 'application/xhtml+xml', 'application/json', 'application/pdf'})
EVERY = timedelta(days=7)
MAX_BYTES = 8 * 1024 * 1024
PER_RUN = 3


def titles():
    """{address: title} of the official sources that came with this release."""
    return {source['url']: source['title'] for key in policies.BUNDLED
            for source in policies._bundled(key)['sources'].values()}


class _Text(HTMLParser):
    """The readable text: scripts and styles change with every visit."""
    SKIP = frozenset({'script', 'style', 'noscript', 'template', 'svg'})

    def __init__(self):
        super().__init__()
        self.depth, self.parts = 0, []

    def handle_starttag(self, tag, attrs):
        self.depth += tag in self.SKIP

    def handle_endtag(self, tag):
        self.depth -= bool(self.depth and tag in self.SKIP)

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def digest(body: bytes, content_type: str) -> str:
    if content_type in ('text/html', 'application/xhtml+xml'):
        parser = _Text()
        parser.feed(body.decode('utf-8', 'replace'))
        body = re.sub(r'\s+', ' ', ' '.join(parser.parts)).strip().encode()
    if not body:
        raise safe_http.DownloadError('The page held no text')
    return hashlib.sha256(body).hexdigest()


def _read(url):
    with safe_http.download_to_file(url, max_bytes=MAX_BYTES, allowed_types=TYPES, allowed_hosts=HOSTS,
                                    timeout=40, retries=1) as got:
        return digest(Path(got.path).read_bytes(), got.content_type)


def check(url, now=None):
    now = now or timezone.now()
    row = SourceCheck.objects.filter(url=url).first() or SourceCheck(url=url)
    row.tried_at = now
    try:
        found = _read(url)
    except (safe_http.UnsafeURLError, safe_http.FetchError) as exc:
        log.info('Official source not readable: %s (%s)', url, type(exc).__name__)
        # A change nobody has looked at stays visible.
        if row.status != SourceCheck.CHANGED:
            row.status = SourceCheck.FAILED
    else:
        if row.digest and row.digest != found:
            row.status, row.changed_at = SourceCheck.CHANGED, now
        elif row.status != SourceCheck.CHANGED:
            row.status = SourceCheck.SAME
        row.digest, row.read_at = found, now
    row.save()
    return row


def run_due(now=None, limit=PER_RUN):
    """Weekly, a few pages at a time. Off unless an administrator switched it on."""
    if not switches.feature_enabled('standards_updates_enabled'):
        return 0
    now = now or timezone.now()
    fresh = set(SourceCheck.objects.filter(tried_at__gt=now - EVERY).values_list('url', flat=True))
    due = [url for url in titles() if url not in fresh][:limit]
    for url in due:
        check(url, now)
    return len(due)


def seen(row, user):
    """Someone read the changed page and decided what follows from it."""
    row.status, row.seen_by, row.seen_at = SourceCheck.SAME, user, timezone.now()
    row.save()


def rows():
    known = {row.url: row for row in SourceCheck.objects.select_related('seen_by')}
    return [{'url': url, 'title': title, 'check': known.get(url)} for url, title in titles().items()]


def waiting():
    return SourceCheck.objects.filter(status=SourceCheck.CHANGED, url__in=titles()).count()
