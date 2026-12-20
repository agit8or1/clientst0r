"""117.114: HTML the Quill editor produces is never trusted.

Quill 2.0.3 is the latest release and GHSA-v3m3-f69x-jf25 (HTML export) has no fixed version, so the register
keeps an exception whose mitigation is that the server sanitizes every Quill-produced field. Documents keep the
editor's HTML as their source and sanitize it on every rendering path; these tests send a hostile export
through each path. (Contract fields, cleaned on save, are covered in contracts/tests/test_quill_fields.py.)
"""
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from core.models import Organization
from docs.models import Document

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]

# What a tampered or vulnerable editor export can contain: Quill's own markup (formula, video, code block,
# checklist, table row) carrying script, event handlers and script URLs.
QUILL_EXPORT = (
    '<p class="ql-align-center">Intro <strong>bold</strong></p>'
    '<p><img src="x" onerror="alert(1)"></p>'
    '<iframe class="ql-video" frameborder="0" allowfullscreen="true" src="javascript:alert(2)"></iframe>'
    '<p><a href="javascript:alert(3)" target="_blank">link</a> <a href="https://ok.test/">ok</a></p>'
    '<span class="ql-formula" data-value="x"><script>alert(4)</script></span>'
    '<pre data-language="plain">&lt;b&gt;code&lt;/b&gt;</pre>'
    '<ol><li data-list="checked">done</li><li data-list="javascript:alert(5)">x</li></ol>'
    '<table><tr><td data-row="row-ab12" onmouseover="alert(6)">cell</td></tr></table>'
    '<div data-action="eval" data-arg="alert(7)" style="position:fixed;width:50%">overlay</div>'
)
FORBIDDEN = ('<script', 'onerror', 'onmouseover', 'javascript:', '<iframe', 'data-action', 'data-arg',
             'position:fixed', 'alert(4)')


class _Checks:
    def assertSanitized(self, html):
        low = html.lower()
        for bad in FORBIDDEN:
            self.assertNotIn(bad, low)
        self.assertIn('<strong>bold</strong>', html)
        self.assertIn('href="https://ok.test/"', html)


class RenderingPathTests(_Checks, SimpleTestCase):
    def _doc(self, **kw):
        return Document(title='t', body=QUILL_EXPORT, content_type='html', **kw)

    def test_render_content(self):
        self.assertSanitized(self._doc().render_content())

    def test_customer_copy(self):
        self.assertSanitized(self._doc().render_for_client())

    def test_version_snapshot_rendering(self):
        from docs.views.review import _rendered
        self.assertSanitized(_rendered('t', QUILL_EXPORT, 'html'))

    def test_markdown_document_with_embedded_editor_html(self):
        self.assertSanitized(Document(title='t', body=QUILL_EXPORT, content_type='markdown').render_content())

    def test_mobile_api_never_falls_back_to_the_raw_source(self):
        from api_mobile.views_kb import _serialize_kb
        doc = self._doc(id=1, slug='t')
        with mock.patch('docs.permissions.body_source_for', return_value=QUILL_EXPORT), \
                mock.patch('docs.permissions.body_html_for', side_effect=RuntimeError('render failed')):
            out = _serialize_kb(doc, detail=True, user=object())
        self.assertNotIn('<script', out['body_html'])
        self.assertNotIn('<img', out['body_html'])
        self.assertIn('&lt;script&gt;', out['body_html'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class EditorRoundTripTests(_Checks, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Quill Co', slug='quill-co')
        cls.editor = User.objects.create_user('quill-editor', 'q@x.com', 'pw')
        Membership.objects.create(user=cls.editor, organization=cls.org, role=Role.EDITOR, is_active=True)

    def _client(self):
        c = Client()
        c.force_login(self.editor)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def test_saved_editor_html_is_sanitized_on_the_document_page(self):
        c = self._client()
        r = c.post(reverse('docs:document_create'),
                   {'title': 'Quill export', 'body': QUILL_EXPORT, 'content_type': 'html', 'is_published': 'on'})
        self.assertIn(r.status_code, (302, 303), r.content[:500])
        doc = Document.objects.get(organization=self.org, title='Quill export')
        # The source keeps what the editor sent (so it can be edited again); rendering is what sanitizes.
        self.assertEqual(doc.body, QUILL_EXPORT)
        page = c.get(reverse('docs:document_detail', args=[doc.slug]))
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        article = body.split('Intro', 1)[1].split('overlay', 1)[0]
        for bad in FORBIDDEN:
            self.assertNotIn(bad, article.lower())
        self.assertIn('href="https://ok.test/"', article)

    def test_html_export(self):
        from docs.services.document_export import export_html
        doc = Document.objects.create(organization=self.org, title='Export', slug='export', body=QUILL_EXPORT,
                                      content_type='html')
        self.assertSanitized(export_html(doc).decode('utf-8').split('<body', 1)[1])
