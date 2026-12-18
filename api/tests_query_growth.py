"""Phase 153.13: REST API list endpoints run the same number of queries
whatever the number of rows.

Before 153.13 every serialized row read its customer (organization_name),
and assets / documents / passwords also their tags and creator, one query
each: /api/assets/ ran 27 queries for 7 assets and 72 for 22 (three per asset),
/api/contacts/ 16 and 31 (one per contact). Checked for a superuser, an MSP
technician with a global role and a customer user (the customer user's rows
stay limited to their own customer).
"""
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base

_seq = [0]


def _grow(org, users, n):
    from assets.models import Asset, Contact
    from core.models import Tag
    from docs.models import Document
    from vault.models import Password
    for i in range(n):
        _seq[0] += 1
        k = _seq[0]
        tag = Tag.objects.create(organization=org, name=f'qzx growth tag {k}')
        author = users[i % len(users)]
        asset = Asset.objects.create(organization=org, name=f'qzx-growth-{k}', hostname=f'g{k}.local',
                                     created_by=author)
        asset.tags.add(tag)
        Contact.objects.create(organization=org, first_name='Growth', last_name=f'Qzx{k}', email=f'g{k}@x.test')
        doc = Document.objects.create(organization=org, title=f'qzx growth doc {k}', body='b',
                                      is_published=True, is_client_visible=True, created_by=author)
        doc.tags.add(tag)
        pw = Password(organization=org, title=f'qzx growth pw {k}', username='u')
        pw.set_password('Growth-Secret-1!')
        pw.save()
        pw.tags.add(tag)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class APIListQueriesDoNotGrowWithRowsTests(R681Base):

    PATHS = ('/api/assets/', '/api/contacts/', '/api/documents/', '/api/passwords/')

    def _counts(self, user, org=None):
        c = self.login(user, org)
        out = {}
        for path in self.PATHS:
            c.get(path)   # warm per-process caches
            with CaptureQueriesContext(connection) as ctx:
                r = c.get(path)
            body = r.json() if r.status_code == 200 else None
            rows = body.get('results', body) if isinstance(body, dict) else body
            out[path] = (r.status_code, len(ctx.captured_queries), len(rows or []))
        return out

    def _assert_flat(self, user, org=None):
        authors = [self.l1, self.l2, self.manager]
        _grow(self.a, authors, 5)
        small = self._counts(user, org)
        _grow(self.a, authors, 15)
        large = self._counts(user, org)
        for path in self.PATHS:
            with self.subTest(path=path):
                (s_status, s_queries, s_rows), (l_status, l_queries, l_rows) = small[path], large[path]
                self.assertEqual(s_status, l_status)
                if s_status == 200 and l_rows:
                    self.assertGreater(l_rows, s_rows, 'the second size must return more rows')
                self.assertEqual(s_queries, l_queries, f'{path}: queries grew with the number of rows')

    def test_superuser(self):
        self._assert_flat(self.su)

    def test_technician(self):
        self._assert_flat(self.l2)

    def test_customer_user_sees_own_customer_only(self):
        self._assert_flat(self.cust_admin, self.a)
        c = self.login(self.cust_admin, self.a)
        r = c.get('/api/assets/')
        if r.status_code == 200:
            rows = r.json().get('results', r.json()) if isinstance(r.json(), dict) else r.json()
            self.assertTrue(rows)
            self.assertEqual({row['organization'] for row in rows}, {self.a.pk})
