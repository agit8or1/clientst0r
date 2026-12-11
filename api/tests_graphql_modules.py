"""GraphQL follows Settings -> Modules like the web pages (117.96).

Monitoring (monitors, expirations), Diagrams and the global knowledge base
are module-switched on the web. With the module off, their GraphQL queries
fail with `module_disabled` (lists) or leave the module's rows out
(documents, dashboard counts); with the module on they answer again.
"""
import json
from datetime import timedelta
from unittest import skipUnless

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core.models import Organization, SystemSetting
from docs.models import Diagram, Document
from monitoring.models import Expiration, WebsiteMonitor

try:
    import graphene_django  # noqa: F401
    HAS_GRAPHENE = True
except ImportError:  # pragma: no cover
    HAS_GRAPHENE = False

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]


def _set(**values):
    s = SystemSetting.get_settings()
    for k, v in values.items():
        setattr(s, k, v)
    s.save()


@skipUnless(HAS_GRAPHENE, 'graphene-django not installed (optional dependency)')
@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GraphQLModuleSwitchTests(TestCase):
    URL = '/api/v2/graphql/'

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='GQL Mod', slug='gql-mod')
        cls.admin = User.objects.create_superuser('gqlmod-admin', 'g@x.test', 'pw')
        cls.monitor = WebsiteMonitor.objects.create(
            organization=cls.org, name='Site', url='https://example.com')
        Expiration.objects.create(
            organization=cls.org, name='Cert', expiration_type='ssl_cert',
            expires_at=timezone.now() + timedelta(days=5))
        cls.diagram = Diagram.objects.create(
            organization=cls.org, title='LAN', slug='lan', diagram_xml='<mxfile/>', is_published=True)
        Document.objects.create(organization=cls.org, title='Org doc', slug='org-doc',
                                body='x', is_published=True)
        Document.objects.create(organization=None, title='Global doc', slug='global-doc',
                                body='x', is_published=True, is_global=True)

    def _q(self, query):
        c = Client()
        c.force_login(self.admin)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.id
        s.save()
        return c.post(self.URL, data=json.dumps({'query': query}),
                      content_type='application/json').json()

    def _errors(self, body):
        return ' '.join(e.get('message', '') for e in body.get('errors') or [])

    def test_monitoring_off_refuses_monitor_and_expiration_queries(self):
        on = self._q('{ websiteMonitors { id } expirations { id } }')
        self.assertFalse(on.get('errors'), on)
        self.assertEqual(len(on['data']['websiteMonitors']), 1)
        self.assertEqual(len(on['data']['expirations']), 1)

        _set(monitoring_enabled=False)
        for query in ('{ websiteMonitors { id } }', '{ expirations { id } }',
                      '{ expiringSoon { id } }',
                      '{ websiteMonitor(id: %d) { id } }' % self.monitor.pk):
            with self.subTest(query=query):
                self.assertIn('module_disabled', self._errors(self._q(query)))
        stats = self._q('{ dashboardStats { activeMonitors } }')
        self.assertEqual(stats['data']['dashboardStats']['activeMonitors'], 0)

        _set(monitoring_enabled=True)
        self.assertEqual(len(self._q('{ websiteMonitors { id } }')['data']['websiteMonitors']), 1)

    def test_diagrams_off_refuses_diagram_queries(self):
        self.assertEqual(len(self._q('{ diagrams { id } }')['data']['diagrams']), 1)
        _set(diagrams_enabled=False)
        self.assertIn('module_disabled', self._errors(self._q('{ diagrams { id } }')))
        self.assertIn('module_disabled',
                      self._errors(self._q('{ diagram(id: %d) { id } }' % self.diagram.pk)))
        self.assertEqual(self._q('{ dashboardStats { totalDiagrams } }')
                         ['data']['dashboardStats']['totalDiagrams'], 0)

    def test_global_kb_off_leaves_global_articles_out(self):
        titles = {d['title'] for d in self._q('{ documents { title } }')['data']['documents']}
        self.assertEqual(titles, {'Org doc', 'Global doc'})
        _set(global_kb_enabled=False)
        titles = {d['title'] for d in self._q('{ documents { title } }')['data']['documents']}
        self.assertEqual(titles, {'Org doc'})
