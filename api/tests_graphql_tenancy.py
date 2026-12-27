"""GraphQL never crosses the customer boundary: every resolver and mutation.

Until v3.17.593 the resolvers required a sign-in and nothing else.
"""
import json
from datetime import timedelta
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, UserType
from api.tests_view_permissions import HAS_GRAPHENE, TEST_MIDDLEWARE, _password, _role
from assets.models import Asset, AssetType
from core.models import Organization
from docs.models import Diagram, Document
from locations.models import Location
from monitoring.models import Expiration, WebsiteMonitor

URL = '/api/v2/graphql/'


def _rows_for(org, tag):
    """One row of every type GraphQL serves, in `org`."""
    return {
        'asset': Asset.objects.create(organization=org, name=f'asset-{tag}', asset_type='server'),
        'password': _password(org, f'pw-{tag}'),
        'document': Document.objects.create(organization=org, title=f'doc-{tag}', slug=f'doc-{tag}',
                                            is_client_visible=True),
        'diagram': Diagram.objects.create(organization=org, title=f'dia-{tag}', slug=f'dia-{tag}',
                                          diagram_xml='<mxfile/>'),
        'location': Location.objects.create(organization=org, name=f'loc-{tag}'),
        'websiteMonitor': WebsiteMonitor.objects.create(organization=org, name=f'mon-{tag}',
                                                        url=f'https://{tag}.example.test'),
        'expiration': Expiration.objects.create(organization=org, name=f'exp-{tag}', expiration_type='other',
                                                expires_at=timezone.now() + timedelta(days=5)),
        'assetType': AssetType.objects.create(organization=org, name=f'type-{tag}', slug=f'type-{tag}'),
    }


@skipUnless(HAS_GRAPHENE, 'graphene-django not installed (optional dependency)')
@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class _Base(TestCase):

    def setUp(self):
        self.org_a = Organization.objects.create(name='GqlTenA', slug='gql-ten-a')
        self.org_b = Organization.objects.create(name='GqlTenB', slug='gql-ten-b')
        self.a, self.b = _rows_for(self.org_a, 'a'), _rows_for(self.org_b, 'b')
        # Every permission in A, so only the customer boundary can refuse B.
        self.user = self.member('gql-ten-user', self.org_a, _role(self.org_a, 'gql-ten-full', monitoring_view=True))
        self.stranger = self.member('gql-ten-stranger', self.org_b)

    def member(self, name, org, role=None, **extra):
        user = User.objects.create_user(name, f'{name}@example.test', 'pw')
        Membership.objects.create(user=user, organization=org, role='readonly', role_template=role, **extra)
        return user

    def query(self, query, user=None):
        c = Client()
        c.force_login(user or self.user)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org_a.pk
        s.save()
        return c.post(URL, data=json.dumps({'query': query}), content_type='application/json').json()


class CrossCustomerReadTests(_Base):
    SINGLE = {'asset': 'name', 'password': 'title', 'document': 'title', 'diagram': 'title',
              'location': 'name', 'websiteMonitor': 'name'}
    LISTS = {'assets': 'name', 'passwords': 'title', 'documents': 'title', 'diagrams': 'title',
             'websiteMonitors': 'name', 'expirations': 'name'}
    PREFIX = {'assets': 'asset', 'passwords': 'pw', 'documents': 'doc', 'diagrams': 'dia', 'locations': 'loc',
              'websiteMonitors': 'mon', 'expirations': 'exp', 'expiringSoon': 'exp', 'assetTypes': 'type'}

    def names(self, field, args=''):
        attr = self.LISTS.get(field, 'name')
        body = self.query(f'{{ {field}{args} {{ {attr} }} }}')
        self.assertNotIn('errors', body, field)
        return [row[attr] for row in body['data'][field]]

    def test_single_records(self):
        for field, attr in self.SINGLE.items():
            with self.subTest(field=field):
                ask = '{ %s(id: %d) { %s } }'
                own = self.query(ask % (field, self.a[field].pk, attr))
                self.assertTrue(own['data'][field][attr].endswith('-a'))
                self.assertEqual(self.query(ask % (field, self.b[field].pk, attr)), {'data': {field: None}})

    def test_lists_without_a_customer(self):
        for field, prefix in self.PREFIX.items():
            with self.subTest(field=field):
                self.assertEqual(self.names(field), [f'{prefix}-a'])

    def test_organization_argument_is_a_filter_not_a_grant(self):
        for field in self.LISTS:
            with self.subTest(field=field):
                self.assertEqual(self.names(field, f'(organizationId: {self.org_b.pk})'), [])
                self.assertEqual(self.names(field, f'(organizationId: {self.org_a.pk})'),
                                 [f'{self.PREFIX[field]}-a'])

    def test_organizations(self):
        data = self.query(f'{{ organization(id: {self.org_b.pk}) {{ name }} organizations {{ name }} '
                          'myOrganization { name } }')['data']
        self.assertIsNone(data['organization'])
        self.assertEqual(data['organizations'], [{'name': 'GqlTenA'}])
        self.assertEqual(data['myOrganization'], {'name': 'GqlTenA'})

    def test_users(self):
        data = self.query(f'{{ users {{ username email }} user(id: {self.stranger.pk}) {{ username }} }}')['data']
        self.assertEqual([u['username'] for u in data['users']], ['gql-ten-user'])
        self.assertIsNone(data['user'])

    def test_dashboard_counts(self):
        stats = self.query('{ dashboardStats { totalOrganizations totalAssets totalPasswords totalDocuments '
                           'totalDiagrams activeMonitors } }')['data']['dashboardStats']
        self.assertEqual(set(stats.values()), {1}, stats)


class CrossCustomerWriteTests(_Base):

    def test_update_and_delete(self):
        pk = self.b['asset'].pk
        for mutation in (f'updateAsset(id: {pk}, name: "pwned")', f'deleteAsset(id: {pk})'):
            with self.subTest(mutation=mutation):
                out = self.query(f'mutation {{ {mutation} {{ success errors }} }}')['data']
                self.assertEqual(list(out.values()), [{'success': False, 'errors': ['Not found']}])
        self.b['asset'].refresh_from_db()
        self.assertEqual(self.b['asset'].name, 'asset-b')

    def test_create(self):
        for mutation in (f'createAsset(name: "x", organizationId: {self.org_b.pk})',
                         f'createDocument(title: "x", content: "x", organizationId: {self.org_b.pk})'):
            with self.subTest(mutation=mutation):
                self.assertIn('Permission denied',
                              json.dumps(self.query(f'mutation {{ {mutation} {{ success }} }}')['errors']))
        self.assertEqual(Asset.objects.filter(organization=self.org_b).count(), 1)
        self.assertEqual(Document.objects.filter(organization=self.org_b).count(), 1)


class SchemaExposureTests(_Base):

    def test_password_type_is_metadata_only(self):
        """An exact allowlist: a field added to the model never appears by itself."""
        body = self.query('{ __type(name: "PasswordType") { fields { name } } }')
        self.assertEqual({f['name'] for f in body['data']['__type']['fields']},
                         {'id', 'title', 'username', 'url', 'passwordType', 'organization', 'createdAt', 'updatedAt'})

    def test_no_debug_tools_in_production(self):
        self.assertFalse(settings.DEBUG)
        self.assertNotIn('graphene_django.debug.DjangoDebugMiddleware', settings.GRAPHENE['MIDDLEWARE'])
        c = Client()
        c.force_login(self.user)
        page = c.get(URL, HTTP_ACCEPT='text/html')
        self.assertEqual(page.status_code, 400)
        self.assertNotIn(b'graphiql', page.content.lower())


class TechnicianUserListTests(_Base):
    """A technician limited to some customers listed every account of every customer."""

    def tech(self, name, *orgs):
        user = User.objects.create_user(name, f'{name}@example.test', 'pw')
        user.profile.user_type = UserType.STAFF
        user.profile.global_role_template = _role(None, f'{name}-role')
        user.profile.client_scope = 'selected' if orgs else 'all'
        user.profile.save()
        user.profile.scope_organizations.set(orgs)
        return user

    def seen(self, user):
        data = self.query(f'{{ users {{ username }} user(id: {self.stranger.pk}) {{ username }} }}', user)['data']
        return {u['username'] for u in data['users']}, data['user']

    def test_limited_technician(self):
        self.tech('gql-ten-colleague')
        names, stranger = self.seen(self.tech('gql-ten-limited', self.org_a))
        self.assertLessEqual({'gql-ten-user', 'gql-ten-limited', 'gql-ten-colleague'}, names)
        self.assertNotIn('gql-ten-stranger', names)
        self.assertIsNone(stranger)

    def test_technician_for_every_customer(self):
        names, stranger = self.seen(self.tech('gql-ten-everywhere'))
        self.assertIn('gql-ten-stranger', names)
        self.assertEqual(stranger, {'username': 'gql-ten-stranger'})


class RecordScopeTests(_Base):
    """View everywhere in a customer plus edit / delete of own records only:
    updateAsset and deleteAsset checked the permission, not the record."""

    def setUp(self):
        super().setUp()
        sub = self.sub = Organization.objects.create(name='GqlTenSub', slug='gql-ten-sub', parent=self.org_a)
        self.limited = self.member('gql-ten-own', self.org_a,
                                   _role(self.org_a, 'gql-ten-view', assets_edit=False, assets_delete=False))
        Membership.objects.create(user=self.limited, organization=sub, role='readonly', record_scope='own',
                                  role_template=_role(sub, 'gql-ten-own-edit'))
        self.other = Asset.objects.create(organization=sub, name='other', asset_type='server')
        self.mine = Asset.objects.create(organization=sub, name='mine', asset_type='server',
                                         created_by=self.limited)

    def run_both(self, asset):
        return [self.query(f'mutation {{ {m} {{ success }} }}', self.limited) for m in
                (f'updateAsset(id: {asset.pk}, name: "changed")', f'deleteAsset(id: {asset.pk})')]

    def test_other_peoples_record_is_refused(self):
        for body in self.run_both(self.other):
            self.assertIn('Permission denied', json.dumps(body.get('errors')))
        self.other.refresh_from_db()
        self.assertEqual(self.other.name, 'other')

    def test_own_record_is_allowed(self):
        updated, deleted = self.run_both(self.mine)
        self.assertTrue(updated['data']['updateAsset']['success'])
        self.assertTrue(deleted['data']['deleteAsset']['success'])
        self.assertFalse(Asset.objects.filter(pk=self.mine.pk).exists())
