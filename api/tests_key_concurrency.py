"""Per-key concurrency limits (roadmap 81.4): a database lease per in-flight
request, shared by every worker, released when the response is produced."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from api import concurrency as C
from api import key_lifecycle as L
from api.models import APIKey, APIKeyLease
from api_access import policy as P
from api_access.models import ApiAccessDecision
from api_access.tests import MIDDLEWARE as _ACCESS_MIDDLEWARE
from core.models import Organization

MIDDLEWARE = list(_ACCESS_MIDDLEWARE) + ['api.concurrency.ApiKeyConcurrencyMiddleware']


@override_settings(MIDDLEWARE=MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):
    def setUp(self):
        P.reset_cache()
        cache.clear()
        self.org = Organization.objects.create(name='CC-A', slug='cc-a')
        self.user = User.objects.create_user('cc-owner', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.key, self.plain = APIKey.create_key(self.org, self.user, 'integration')

    def tearDown(self):
        P.reset_cache()

    def api(self, plain=None):
        return Client(HTTP_AUTHORIZATION=f'Bearer {plain or self.plain}',
                      REMOTE_ADDR='198.51.100.1').get('/api/assets/')

    def limit(self, n):
        APIKey.objects.filter(pk=self.key.pk).update(max_concurrent_requests=n)
        self.key.refresh_from_db()

    def hold(self, n=1, expires_in=300):
        now = timezone.now()
        for _ in range(n):
            APIKeyLease.objects.create(api_key=self.key, acquired_at=now,
                                       expires_at=now + timedelta(seconds=expires_in))


class ParsingTests(TestCase):
    def test_parse_concurrency(self):
        self.assertIsNone(L.parse_concurrency(''))
        self.assertEqual(L.parse_concurrency('4'), 4)
        for bad in ('0', '-1', 'x', str(C.MAX_CONCURRENT + 1)):
            with self.assertRaises(ValidationError):
                L.parse_concurrency(bad)


class LeaseTests(_Base):
    def test_no_limit_takes_no_lease(self):
        self.assertIsNone(C.acquire(self.key))
        self.assertEqual(self.api().status_code, 200)
        self.assertFalse(APIKeyLease.objects.exists())

    def test_acquire_until_full_then_refuse(self):
        self.limit(2)
        a, b = C.acquire(self.key), C.acquire(self.key)
        self.assertTrue(a and b)
        with self.assertRaises(C.LimitReached):
            C.acquire(self.key)
        C.release(a)
        self.assertTrue(C.acquire(self.key))

    def test_expired_leases_are_ignored_and_removed(self):
        self.limit(1)
        self.hold(1, expires_in=-1)  # left behind by a crashed worker
        lease = C.acquire(self.key)
        self.assertTrue(lease)
        self.assertEqual(list(APIKeyLease.objects.values_list('pk', flat=True)), [lease])

    def test_other_keys_do_not_count(self):
        other, _ = APIKey.create_key(self.org, self.user, 'other')
        other.max_concurrent_requests = 1
        other.save()
        self.limit(1)
        self.hold(1)
        self.assertTrue(C.acquire(other))


class RequestTests(_Base):
    def test_request_releases_its_lease(self):
        self.limit(1)
        self.assertEqual(self.api().status_code, 200)
        self.assertEqual(self.api().status_code, 200)
        self.assertFalse(APIKeyLease.objects.exists())

    def test_over_limit_is_429_with_retry_after_and_logged(self):
        self.limit(1)
        self.hold(1)  # another worker is busy with this key
        r = self.api()
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r['Retry-After'], str(C.RETRY_AFTER_SECONDS))
        self.assertEqual(APIKeyLease.objects.count(), 1)
        row = ApiAccessDecision.objects.get(reason=P.CONCURRENCY_LIMITED)
        self.assertEqual(row.api_key_id, self.key.pk)
        self.assertNotIn(self.plain, str(list(ApiAccessDecision.objects.values())))

    def test_lease_released_when_view_raises(self):
        self.limit(1)
        request = RequestFactory().get('/x')
        lease = C.acquire(self.key)
        C.attach(request, lease)

        def boom(_req):
            raise RuntimeError('view failed')
        with self.assertRaises(RuntimeError):
            C.ApiKeyConcurrencyMiddleware(boom)(request)
        self.assertFalse(APIKeyLease.objects.exists())

    def test_refused_credentials_take_no_slot(self):
        self.limit(1)
        APIKey.objects.filter(pk=self.key.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.api().status_code, 401)
        self.assertFalse(APIKeyLease.objects.exists())

    def test_release_survives_database_error(self):
        from django.db import DatabaseError
        with mock.patch.object(APIKeyLease.objects, 'filter', side_effect=DatabaseError):
            C.release(123)  # logged, never raised


class FormTests(_Base):
    def _web(self):
        c = Client()
        c.force_login(self.user)
        s = c.session
        s['current_organization_id'] = self.org.pk
        s.save()
        return c

    def test_edit_sets_limit_and_audits(self):
        from audit.models import AuditLog
        r = self._web().post(f'/api/keys/{self.key.pk}/edit/', {'name': 'integration', 'expiry': 'keep',
                                                               'max_concurrent_requests': '3'})
        self.assertEqual(r.status_code, 302)
        self.key.refresh_from_db()
        self.assertEqual(self.key.max_concurrent_requests, 3)
        self.assertTrue(AuditLog.objects.filter(description__contains='concurrency limit').exists())

    def test_bad_limit_refused(self):
        self._web().post(f'/api/keys/{self.key.pk}/edit/', {'name': 'integration', 'expiry': 'keep',
                                                           'max_concurrent_requests': '0'})
        self.key.refresh_from_db()
        self.assertIsNone(self.key.max_concurrent_requests)

    def test_rotation_keeps_limit(self):
        self.limit(5)
        new, _plain = L.rotate(self.key, self.user, 24)
        self.assertEqual(new.max_concurrent_requests, 5)
