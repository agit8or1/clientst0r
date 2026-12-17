"""Characterization of the help pages (Phase 153.60).

The help content used to be Python strings in core/help_views.py; it now lives
in templates under templates/core/help/. This test renders every help page and
compares the normalised HTML of the page's <main> region (breadcrumb, search,
table of contents, help content, section navigation) with a snapshot recorded before
the move: a SHA-256 of the normalised token stream, plus a readable record of
the headings, ids, aria-labels, SVG titles and links.

Normalisation: the HTML is parsed into a token stream (start tags with their
attributes in source order, end tags, text with runs of whitespace collapsed,
comments); whitespace-only text between tags is dropped. Anything else that
changes, a word, an attribute, an id, an aria-label, a link, changes the hash.

Regenerate the snapshot only for a deliberate content change:
    HELP_SNAPSHOT_WRITE=1 manage.py test core.tests.test_help_characterization
"""
import hashlib
import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]

SNAPSHOT = Path(__file__).with_name('help_pages_snapshot.json')

PAGES = ('', 'getting-started/', 'features/', 'assets/', 'vehicles/', 'vault/', 'monitoring/',
         'security/', 'api/', 'reports/', 'workflows/', 'documentation/', 'locations/',
         'search/?q=wan')



class _Tokens(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens = []
        self.headings, self.ids, self.labels, self.titles, self.links = [], [], [], [], []
        self._in = None
        self._buf = []

    def handle_starttag(self, tag, attrs):
        self.tokens.append(('s', tag, tuple(attrs)))
        a = dict(attrs)
        if a.get('id'):
            self.ids.append(a['id'])
        if a.get('aria-label'):
            self.labels.append(a['aria-label'])
        if a.get('alt') is not None:
            self.labels.append('alt:' + a['alt'])
        if tag == 'a' and a.get('href'):
            self.links.append(a['href'])
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'title'):
            self._in, self._buf = tag, []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.tokens.append(('e', tag))

    def handle_endtag(self, tag):
        self.tokens.append(('e', tag))
        if self._in == tag:
            text = ' '.join(''.join(self._buf).split())
            (self.titles if tag == 'title' else self.headings).append(text)
            self._in = None

    def handle_data(self, data):
        text = ' '.join(data.split())
        if text:
            self.tokens.append(('t', text))
        if self._in:
            self._buf.append(data)

    def handle_comment(self, data):
        self.tokens.append(('c', ' '.join(data.split())))


def _body(html):
    # The page's <main> region: everything the help templates render.
    start = html.index('<main')
    end = html.index('</main>', start)
    body = html[start:end]
    # Per-request values never belong to the comparison.
    body = re.sub(r'nonce="[^"]*"', 'nonce=""', body)
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]*"', 'name="csrfmiddlewaretoken"', body)


def describe(html):
    p = _Tokens()
    p.feed(_body(html))
    p.close()
    digest = hashlib.sha256(json.dumps(p.tokens, ensure_ascii=False).encode()).hexdigest()
    return {
        'sha256': digest,
        'tokens': len(p.tokens),
        'headings': p.headings,
        'ids': p.ids,
        'aria_labels': p.labels,
        'svg_titles': p.titles,
        'links': p.links,
    }


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class HelpPagesCharacterizationTests(TestCase):

    def setUp(self):
        user = User.objects.create_superuser('helpchar', 'hc@x.com', 'pw')
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s.save()

    def _render_all(self):
        out = {}
        for page in PAGES:
            r = self.client.get(f'/core/help/{page}')
            self.assertEqual(r.status_code, 200, page)
            out[page or 'index'] = describe(r.content.decode())
        return out

    def test_help_pages_match_the_recorded_snapshot(self):
        current = self._render_all()
        if os.environ.get('HELP_SNAPSHOT_WRITE'):
            SNAPSHOT.write_text(json.dumps(current, indent=1, ensure_ascii=False) + '\n')
        expected = json.loads(SNAPSHOT.read_text())
        self.assertEqual(sorted(current), sorted(expected))
        for page, want in expected.items():
            got = current[page]
            # Readable fields first so a failure says what moved.
            for key in ('headings', 'ids', 'aria_labels', 'svg_titles', 'links', 'tokens'):
                self.assertEqual(got[key], want[key], (page, key))
            self.assertEqual(got['sha256'], want['sha256'], page)
