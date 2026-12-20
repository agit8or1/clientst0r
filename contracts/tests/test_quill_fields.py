"""117.114: every contract field the Quill editor fills is sanitized on the server when it is saved.

The editor (static/js/contract-builder.js) writes Quill's HTML export into the clause body, the template section
bodies and the contract section bodies. Quill 2.0.3 has an advisory without a fix (GHSA-v3m3-f69x-jf25, HTML
export), so nothing from it is trusted: each save path below receives a hostile export and must store clean HTML.
(The contract builder's own save path is covered by test_security.SanitizeAndPdfTests.)
"""
from contracts.models import ContractClause, ContractTemplate

from .base import ContractTestCase

QUILL_EXPORT = (
    '<p class="ql-align-center">Clause <strong>text</strong></p>'
    '<p><img src="x" onerror="alert(1)"></p>'
    '<iframe class="ql-video" src="javascript:alert(2)"></iframe>'
    '<p><a href="javascript:alert(3)">bad</a> <a href="https://ok.test/">ok</a></p>'
    '<span class="ql-formula" data-value="x"><script>alert(4)</script></span>'
    '<table><tr><td data-row="row-ab12" onmouseover="alert(5)">cell</td></tr></table>'
    '<p style="background:url(https://evil.test/y)">styled</p>'
)
FORBIDDEN = ('<script', 'alert(', 'onerror', 'onmouseover', 'javascript:', '<iframe', '<img', 'style=',
             'evil.test')


class QuillFieldSanitizingTests(ContractTestCase):
    def assertClean(self, html):
        low = html.lower()
        for bad in FORBIDDEN:
            self.assertNotIn(bad, low)
        self.assertIn('<p class="ql-align-center">Clause <strong>text</strong></p>', html)
        self.assertIn('<a href="https://ok.test/" target="_blank" rel="noopener noreferrer">ok</a>', html)
        self.assertIn('<td data-row="row-ab12">cell</td>', html)

    def test_clause_body(self):
        r = self.client.post('/contracts/clauses/new/', {
            'title': 'Liability', 'category': 'legal', 'scope': '', 'body': QUILL_EXPORT,
            'is_optional': 'on', 'is_active': 'on'})
        self.assertEqual(r.status_code, 302, r.content[:400])
        self.assertClean(ContractClause.objects.get(title='Liability').body)

    def test_template_section_bodies(self):
        r = self.client.post('/contracts/templates/new/', {
            'name': 'Hostile template', 'kind': 'msa', 'scope': '', 'description': '', 'sections_present': '1',
            'billing_frequency': 'monthly', 'term_type': 'month_to_month', 'payment_terms': '',
            'section-0-key': '', 'section-0-title': 'Services', 'section-0-type': 'text',
            'section-0-body': QUILL_EXPORT, 'section-0-include': 'on', 'section-0-order': '1',
            'section-1-key': '', 'section-1-title': 'Signatures', 'section-1-type': 'signatures',
            'section-1-body': '', 'section-1-include': 'on', 'section-1-order': '2'})
        self.assertIn(r.status_code, (200, 302), r.content[:400])
        tpl = ContractTemplate.objects.get(name='Hostile template')
        self.assertClean(tpl.latest_version.data['sections'][0]['body'])
