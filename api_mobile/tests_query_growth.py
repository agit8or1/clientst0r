"""153.13 (OPT-005): the mobile asset list runs the same number of queries
whatever the number of assets on the page (each row read its customer: 58
queries, 47 duplicates, in the baseline)."""
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from accounts.models import Membership
from api_mobile.models import MobileAuthToken
from core.models import Organization
from core.tests._r681_fixture import TEST_MIDDLEWARE, R681Base

_seq = [0]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MobileAssetListQueriesDoNotGrowTests(R681Base):

    def _grow(self, user, n):
        from assets.models import Asset
        template = self.cust_admin.memberships.first().role_template
        for _ in range(n):
            _seq[0] += 1
            i = _seq[0]
            org = Organization.objects.create(name=f'Mobile Growth {i:03d}', slug=f'mobile-growth-{i}')
            Membership.objects.create(user=user, organization=org, role='admin', is_active=True,
                                      role_template=template)
            for k in range(2):
                Asset.objects.create(organization=org, name=f'mobile-{i}-{k}')

    def _count(self, user):
        token = MobileAuthToken.issue(user)[0]
        c = Client()
        c.get('/api/mobile/v1/assets/', HTTP_AUTHORIZATION=f'Token {token}')
        with CaptureQueriesContext(connection) as ctx:
            r = c.get('/api/mobile/v1/assets/', HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(r.status_code, 200, r.content)
        return len(ctx.captured_queries), len(r.json()['results'])

    def _assert_flat(self, user):
        self._grow(user, 3)
        small, s_rows = self._count(user)
        self._grow(user, 9)
        large, l_rows = self._count(user)
        self.assertGreater(l_rows, s_rows)
        self.assertEqual(small, large)

    def test_customer_user_member_of_many_customers(self):
        self._assert_flat(self.cust_admin)

    def test_technician_member_of_many_customers(self):
        # Like the benchmark's mobile viewer: a technician who is a member of
        # every customer it works for.
        self._assert_flat(self.l1)
