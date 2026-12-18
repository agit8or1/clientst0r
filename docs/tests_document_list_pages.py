"""153.13: the documents list renders one page of 100, in the same category
group order as before, with a read cost that does not grow with the result."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Organization
from docs.kb_grouping import group_document_page, group_documents_by_category
from docs.models import Document, DocumentCategory
from docs.tests import _TEST_MIDDLEWARE
from psa.tests._base import _make_msp_tech


@override_settings(MIDDLEWARE=_TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DocumentListPageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Pages Docs', slug='pages-docs')
        cls.tech = _make_msp_tech(User.objects.create_user('pages-docs-tech', password='pw'))
        cls.a = DocumentCategory.objects.create(organization=cls.org, name='Alpha', slug='alpha', order=1)
        cls.b = DocumentCategory.objects.create(organization=cls.org, name='Beta', slug='beta', order=2)
        cls.b_sub = DocumentCategory.objects.create(organization=cls.org, name='Sub', slug='beta-sub',
                                                    order=1, parent=cls.b)
        now = timezone.now()
        cats = [cls.b, None, cls.a, cls.b_sub]
        for i in range(230):
            d = Document.objects.create(
                organization=cls.org, title=f'Doc {i:03d}', slug=f'doc-{i:03d}', body='x',
                content_type='markdown', is_published=True, created_by=cls.tech, category=cats[i % 4])
            Document.objects.filter(pk=d.pk).update(updated_at=now - timedelta(minutes=i))

    def setUp(self):
        self.c = Client()
        self.c.force_login(self.tech)
        s = self.c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()

    def get(self, **params):
        r = self.c.get(reverse('docs:document_list'), params)
        self.assertEqual(r.status_code, 200)
        return r

    def test_pages_hold_the_whole_grouped_list_in_order(self):
        qs = Document.objects.filter(organization=self.org).order_by('-updated_at')
        expected, _ = group_documents_by_category(qs.select_related('category__parent'))
        seen = []
        for page in (1, 2, 3):
            r = self.get(page=page)
            docs = r.context['org_docs']
            self.assertLessEqual(len(docs), 100)
            seen += [(d.pk, d.cat_index, d.cat_label) for d in docs]
        self.assertEqual(seen, [(d.pk, d.cat_index, d.cat_label) for d in expected])
        self.assertEqual(r.context['doc_total'], 230)
        self.assertContains(r, 'Showing 201–230 of 230 documents')

    def test_filters_carry_onto_the_page_links(self):
        r = self.get(q='Doc', category=self.b.pk)
        self.assertEqual(r.context['doc_total'], 58)
        self.assertNotContains(r, 'Document pages')        # one page: no pager
        r = self.get(q='Doc')
        self.assertContains(r, 'href="?q=Doc&amp;page=2"')

    def test_reads_do_not_grow_with_the_documents(self):
        self.get()                                          # warm caches
        with CaptureQueriesContext(connection) as small:
            self.get()
        for i in range(230, 530):
            Document.objects.create(organization=self.org, title=f'More {i}', slug=f'more-{i}', body='x',
                                    content_type='markdown', is_published=True, created_by=self.tech,
                                    category=self.a)
        with CaptureQueriesContext(connection) as big:
            r = self.get()
        self.assertEqual(len(r.context['org_docs']), 100)
        self.assertEqual(len(big), len(small))

    def test_page_out_of_range_shows_the_last_page(self):
        r = self.get(page=99)
        self.assertEqual(r.context['page_obj'].number, 3)

    def test_deleted_between_the_reads_is_skipped(self):
        qs = Document.objects.filter(organization=self.org).order_by('-updated_at')
        real_filter = qs.filter

        class Gone:
            def filter(self_inner, **kw):
                Document.objects.filter(slug='doc-000').delete()
                return real_filter(**kw)

            def values_list(self_inner, *a):
                return qs.values_list(*a)
        docs, page = group_document_page(Gone(), 1)
        self.assertNotIn('doc-000', [d.slug for d in docs])
        self.assertEqual(len(docs), 99)
