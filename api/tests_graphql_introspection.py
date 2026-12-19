"""Anonymous GraphQL schema introspection is refused (153.53, C-53).

The resolvers already require sign-in, but graphql-core answers __schema and
__type itself; before api.graphql.middleware.AuthenticationMiddleware was
wired in, an anonymous POST returned the whole schema."""
import json
from unittest import skipUnless

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from api.tests_graphql_modules import HAS_GRAPHENE, TEST_MIDDLEWARE

URL = '/api/v2/graphql/'
SCHEMA_Q = '{ __schema { queryType { name } } }'
TYPE_Q = '{ __type(name: "Query") { name } }'


@skipUnless(HAS_GRAPHENE, 'graphene-django not installed (optional dependency)')
@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AnonymousIntrospectionTests(TestCase):

    def post(self, client, query):
        # Anonymous requests have no CSRF token; the view keeps CSRF protection on.
        return client.post(URL, data=json.dumps({'query': query}), content_type='application/json')

    def test_anonymous_introspection_is_refused(self):
        c = Client(enforce_csrf_checks=False)
        for q in (SCHEMA_Q, TYPE_Q):
            body = self.post(c, q).json()
            self.assertIn('Introspection requires sign-in', json.dumps(body.get('errors')))
            self.assertFalse((body.get('data') or {}).get('__schema'))
            self.assertFalse((body.get('data') or {}).get('__type'))

    def test_signed_in_user_can_introspect(self):
        c = Client()
        c.force_login(User.objects.create_user('gql-intro', 'gi@x.test', 'pw'))
        s = c.session
        s['2fa_prompted'] = True
        s.save()
        body = self.post(c, SCHEMA_Q).json()
        self.assertNotIn('errors', body)
        self.assertEqual(body['data']['__schema']['queryType']['name'], 'Query')

    def test_middleware_is_configured(self):
        from django.conf import settings
        self.assertIn('api.graphql.middleware.AuthenticationMiddleware', settings.GRAPHENE['MIDDLEWARE'])
