"""API key per-resource scopes (roadmap 51.85, SR-34).

A key can be limited to resources on top of its organization reach and its
Permission Level. Keys made before stay unrestricted until edited; endpoints
that name no resource are refused to a limited key (fail closed).
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import URLResolver, get_resolver, include, path
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Membership, Role
from api import resources as R
from api.authentication import APIKeyAuthentication
from api.models import APIKey
from api.tests_view_permissions import TEST_MIDDLEWARE, _password
from api_access import policy as P
from assets.models import Asset
from audit.models import AuditLog
from core.models import Organization


# -- test endpoints for resources that have no key-accepting endpoint yet --

class _TicketsView(APIView):
    api_resource = 'tickets'

    def get(self, request):
        return Response({'ok': True})

    def post(self, request):
        return Response({'ok': True}, status=201)


class _InvoicesView(APIView):
    api_resource = 'billing'

    def get(self, request):
        return Response({'ok': True})

    def post(self, request):
        return Response({'ok': True}, status=201)


class _UnmappedView(APIView):
    def get(self, request):
        return Response({'ok': True})


urlpatterns = [
    path('rs-test/tickets/', _TicketsView.as_view()),
    path('rs-test/invoices/', _InvoicesView.as_view()),
    path('rs-test/unmapped/', _UnmappedView.as_view()),
    path('', include('config.urls')),
]


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False,
                   ROOT_URLCONF='api.tests_resource_scopes')
class _Base(TestCase):
    def setUp(self):
        P.reset_cache()
        cache.clear()
        self.org = Organization.objects.create(name='RS-A', slug='rs-a')
        self.user = User.objects.create_user('rs-owner', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.asset = Asset.objects.create(organization=self.org, name='a1', asset_type='server')
        self.pw = _password(self.org, 'pw1')

    def key(self, resource_scopes, role=Role.EDITOR):
        obj, plain = APIKey.create_key(self.org, self.user, 'rs', role=role,
                                       resource_scopes=resource_scopes)
        return obj, Client(HTTP_AUTHORIZATION=f'Bearer {plain}')


class TicketsReadKeyTests(_Base):
    def setUp(self):
        super().setUp()
        self.obj, self.c = self.key({'tickets': R.READ})

    def test_ticket_reads_allowed(self):
        self.assertEqual(self.c.get('/rs-test/tickets/').status_code, 200)

    def test_ticket_writes_refused(self):
        r = self.c.post('/rs-test/tickets/', {}, content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertIn('may not change Tickets', r.json()['detail'])

    def test_vault_refused(self):
        self.assertEqual(self.c.get('/api/passwords/').status_code, 403)
        self.assertEqual(self.c.get(f'/api/passwords/{self.pw.pk}/').status_code, 403)
        r = self.c.post(f'/api/passwords/{self.pw.pk}/reveal/')
        self.assertEqual(r.status_code, 403)
        self.assertNotIn('s3cret-value', r.content.decode())
        self.assertEqual(self.c.delete(f'/api/passwords/{self.pw.pk}/').status_code, 403)

    def test_invoice_write_refused(self):
        self.assertEqual(self.c.post('/rs-test/invoices/', {}, content_type='application/json').status_code, 403)
        self.assertEqual(self.c.get('/rs-test/invoices/').status_code, 403)

    def test_asset_writes_refused(self):
        r = self.c.post('/api/assets/', {'name': 'new', 'asset_type': 'server'},
                        content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.patch(f'/api/assets/{self.asset.pk}/', {'name': 'x'},
                                      content_type='application/json').status_code, 403)
        self.assertEqual(self.c.delete(f'/api/assets/{self.asset.pk}/').status_code, 403)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.name, 'a1')
        self.assertEqual(Asset.objects.filter(organization=self.org).count(), 1)

    def test_refusal_is_audited(self):
        self.c.get('/api/passwords/')
        entry = AuditLog.objects.filter(object_type='APIKey', object_id=self.obj.pk,
                                        extra_data__refused='resource_scope').first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.extra_data['resource'], 'vault')

    def test_unmapped_route_denied(self):
        r = self.c.get('/rs-test/unmapped/')
        self.assertEqual(r.status_code, 403)
        self.assertIn('limited to specific resources', r.json()['detail'])

    def test_api_root_readable(self):
        self.assertEqual(self.c.get('/api/').status_code, 200)


class ReadWriteTests(_Base):
    def test_write_includes_read_and_level_still_applies(self):
        _, c = self.key({'assets': R.WRITE})
        self.assertEqual(c.get('/api/assets/').status_code, 200)
        self.assertEqual(c.post('/api/assets/', {'name': 'new', 'asset_type': 'server'},
                                content_type='application/json').status_code, 201)
        # Editor level still cannot delete, whatever the resource scope says.
        self.assertEqual(c.delete(f'/api/assets/{self.asset.pk}/').status_code, 403)
        # A Read-Only key with write on assets still cannot write.
        _, ro = self.key({'assets': R.WRITE}, role=Role.READONLY)
        self.assertEqual(ro.post('/api/assets/', {'name': 'n2', 'asset_type': 'server'},
                                 content_type='application/json').status_code, 403)

    def test_assets_read_key_reads_assets_not_documents(self):
        _, c = self.key({'assets': R.READ})
        self.assertEqual(c.get('/api/assets/').status_code, 200)
        self.assertEqual(c.get('/api/documents/').status_code, 403)

    def test_malformed_scopes_refuse_the_key(self):
        obj, c = self.key({'assets': R.READ})
        APIKey.objects.filter(pk=obj.pk).update(resource_scopes={'assets': 'everything'})
        self.assertEqual(c.get('/api/assets/').status_code, 401)
        APIKey.objects.filter(pk=obj.pk).update(resource_scopes=['assets'])
        self.assertEqual(c.get('/api/assets/').status_code, 401)


class LegacyKeyTests(_Base):
    def test_legacy_key_unchanged(self):
        obj, c = self.key(None)
        self.assertIsNone(obj.resource_scopes)
        self.assertEqual(c.get('/api/passwords/').status_code, 200)
        self.assertEqual(c.get('/rs-test/tickets/').status_code, 200)
        self.assertEqual(c.get('/rs-test/unmapped/').status_code, 200)
        self.assertEqual(c.post('/api/assets/', {'name': 'new', 'asset_type': 'server'},
                                content_type='application/json').status_code, 201)

    def test_create_key_default_is_unrestricted(self):
        obj, _ = APIKey.create_key(self.org, self.user, 'plain')
        self.assertIsNone(obj.resource_scopes)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class KeyFormTests(TestCase):
    def setUp(self):
        P.reset_cache()
        cache.clear()
        self.org = Organization.objects.create(name='RS-W', slug='rs-w')
        self.user = User.objects.create_user('rs-web', password='pw')
        Membership.objects.create(user=self.user, organization=self.org, role=Role.OWNER, is_active=True)
        self.c = Client()
        self.c.force_login(self.user)
        s = self.c.session
        s['current_organization_id'] = self.org.pk
        s.save()

    def test_create_form_starts_with_no_resources(self):
        # Least privilege (51.92): nothing is preselected, the vault included.
        r = self.c.get('/api/keys/create/')
        self.assertEqual(r.status_code, 200)
        rows = {v: cur for v, _, _, cur in r.context['resource_rows']}
        self.assertEqual(set(rows.values()), {R.NONE})
        self.assertContains(r, 'name="resource_vault"')

    def test_create_saves_scopes_and_audits(self):
        post = {'name': 'scoped', 'role': 'editor', 'scope': 'single'}
        post.update({f'resource_{v}': 'none' for v in R.RESOURCE_VALUES})
        post.update({'resource_tickets': 'read', 'resource_assets': 'write'})
        r = self.c.post('/api/keys/create/', post)
        self.assertEqual(r.status_code, 200)
        key = APIKey.objects.get(name='scoped')
        self.assertEqual(key.resource_scopes, {'tickets': 'read', 'assets': 'write'})
        entry = AuditLog.objects.get(object_type='APIKey', object_id=key.pk, description__contains='created')
        self.assertEqual(entry.extra_data['resource_scopes'], {'tickets': 'read', 'assets': 'write'})

    def test_create_without_fields_is_refused(self):
        # A form or script that sends no resource choice gets no key (51.92);
        # before, it got read access to seven resources.
        self.c.post('/api/keys/create/', {'name': 'oldform', 'role': 'readonly', 'scope': 'single'})
        self.assertFalse(APIKey.objects.filter(name='oldform').exists())

    def test_create_with_nothing_picked_is_refused(self):
        post = {'name': 'empty', 'role': 'readonly', 'scope': 'single'}
        post.update({f'resource_{v}': 'none' for v in R.RESOURCE_VALUES})
        self.c.post('/api/keys/create/', post)
        self.assertFalse(APIKey.objects.filter(name='empty').exists())

    def test_edit_legacy_key_keeps_unrestricted_until_limited(self):
        key, _ = APIKey.create_key(self.org, self.user, 'legacy')
        base = {'name': 'legacy', 'expiry': 'keep', 'resource_tickets': 'read'}
        self.c.post(f'/api/keys/{key.pk}/edit/', base)
        key.refresh_from_db()
        self.assertIsNone(key.resource_scopes)
        self.assertFalse(AuditLog.objects.filter(object_id=key.pk, description__contains='resources').exists())

        self.c.post(f'/api/keys/{key.pk}/edit/', dict(base, limit_resources='1'))
        key.refresh_from_db()
        self.assertEqual(key.resource_scopes, {'tickets': 'read'})
        entry = AuditLog.objects.get(object_type='APIKey', object_id=key.pk,
                                     description__contains='resources')
        self.assertEqual(entry.extra_data['resource_scopes'], {'tickets': 'read'})
        self.assertIsNone(entry.extra_data['previous_resource_scopes'])

        # A limited key stays limited: the form cannot widen it back.
        self.c.post(f'/api/keys/{key.pk}/edit/', {'name': 'legacy', 'expiry': 'keep',
                                                  'resource_tickets': 'read', 'resource_vault': 'write'})
        key.refresh_from_db()
        self.assertEqual(key.resource_scopes, {'tickets': 'read', 'vault': 'write'})

    def test_list_shows_scopes(self):
        APIKey.create_key(self.org, self.user, 'lim', resource_scopes={'tickets': 'read'})
        APIKey.create_key(self.org, self.user, 'old')
        r = self.c.get('/api/keys/')
        self.assertContains(r, 'Tickets: read')
        self.assertContains(r, 'All (unrestricted)')

    def test_rotation_keeps_scopes(self):
        from api import key_lifecycle as L
        key, _ = APIKey.create_key(self.org, self.user, 'rot', resource_scopes={'assets': 'read'})
        new, _ = L.rotate(key, self.user, 24)
        self.assertEqual(new.resource_scopes, {'assets': 'read'})


class RouteMappingTests(SimpleTestCase):
    """Every endpoint that accepts an API key names its resource; a new
    endpoint without one is caught here (it would be refused to every
    limited key)."""

    def _key_views(self):
        out = []

        def walk(patterns, prefix=''):
            for p in patterns:
                if isinstance(p, URLResolver):
                    walk(p.url_patterns, prefix + str(p.pattern))
                    continue
                cls = getattr(p.callback, 'cls', None)
                if cls is None or not isinstance(cls, type) or not issubclass(cls, APIView):
                    continue
                auth = getattr(cls, 'authentication_classes', None) or []
                if any(isinstance(a, type) and issubclass(a, APIKeyAuthentication) for a in auth):
                    out.append((prefix + str(p.pattern), cls, p.callback))
        walk(get_resolver().url_patterns)
        return out

    def test_every_api_key_route_has_a_resource(self):
        views = self._key_views()
        self.assertGreater(len(views), 20)
        missing = sorted({f'{route} -> {cls.__module__}.{cls.__qualname__}'
                          for route, cls, cb in views if R.view_resource(cb) is None})
        self.assertEqual(missing, [], 'API routes without an api_resource (api/resources.py)')
        unknown = sorted({R.view_resource(cb) for _, _, cb in views}
                         - set(R.RESOURCE_VALUES) - {R.INDEX})
        self.assertEqual(unknown, [])

    def test_vault_and_assets_mapped(self):
        by_route = {route: R.view_resource(cb) for route, _, cb in self._key_views()}
        self.assertEqual(by_route['api/^passwords/$'], 'vault')
        self.assertEqual(by_route['api/^assets/$'], 'assets')

    def test_plain_key_endpoint_mapped(self):
        from crm.views import lead_capture_api
        self.assertEqual(R.view_resource(lead_capture_api), 'leads')

    def test_unknown_resource_name_rejected(self):
        with self.assertRaises(ValueError):
            R.api_resource_view('nope')
