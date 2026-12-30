"""AI floor plan generation files the floor plan, its docs diagram and the
diagram's versions under the right customer (roadmap 51.101).

CONFIRMED: generate_floor_plan referenced an undefined `organization` and
passed fields the models do not have (LocationFloorPlan.organization,
Diagram.xml_data / is_public / notes, DiagramVersion.organization /
xml_data), so every generation failed. The AI generator is mocked; nothing
reaches a provider."""
from unittest import mock

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from core.models import Organization
from docs.models import Diagram, DiagramVersion
from locations.models import Location, LocationFloorPlan

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]

XML_1 = '<mxfile><diagram name="v1"/></mxfile>'
XML_2 = '<mxfile><diagram name="v2"/></mxfile>'


def _builder(xml):
    b = mock.Mock()
    b.to_xml_string.return_value = xml
    return b


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class GenerateFloorPlanOrganizationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.alpha = Organization.objects.create(name='FP Alpha', slug='fp-alpha')
        cls.bravo = Organization.objects.create(name='FP Bravo', slug='fp-bravo')
        cls.loc = Location.objects.create(organization=cls.alpha, name='Alpha HQ', street_address='1 Way',
                                          city='Austin', state='TX', postal_code='78701')
        cls.bravo_loc = Location.objects.create(organization=cls.bravo, name='Bravo HQ', street_address='2 Way',
                                                city='Austin', state='TX', postal_code='78701')
        cls.su = User.objects.create_superuser('fp-root', 'root@example.invalid', 'pw')
        cls.editor = User.objects.create_user('fp-editor', 'ed@example.invalid', 'pw')
        Membership.objects.create(user=cls.editor, organization=cls.alpha, role=Role.EDITOR, is_active=True)
        cls.reader = User.objects.create_user('fp-reader', 're@example.invalid', 'pw')
        Membership.objects.create(user=cls.reader, organization=cls.alpha, role=Role.READONLY, is_active=True)

    def setUp(self):
        patches = [
            mock.patch('core.ai_gate.ai_features_enabled', return_value=True),
            mock.patch('docs.services.llm_providers.is_llm_configured', return_value=(True, 'Test')),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.gen_patch = mock.patch('locations.views.AIFloorPlanGenerator')
        gen_cls = self.gen_patch.start()
        self.addCleanup(self.gen_patch.stop)
        self.generator = gen_cls.return_value
        self.generator.generate_floor_plan.return_value = (_builder(XML_1), {'ai_design': {'rooms': [1, 2]}})

    def _client(self, user, org):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        if org is None:
            s['global_view_mode'] = True
        else:
            s['current_organization_id'] = org.pk
        s.save()
        return c

    def _post(self, client, location, **extra):
        data = {'floor_number': '1', 'floor_name': 'Ground Floor', 'num_employees': '10',
                'width_feet': '50', 'length_feet': '40'}
        data.update(extra)
        return client.post(reverse('locations:generate_floor_plan', args=[location.pk]), data)

    def _assert_filed_under(self, location, org):
        fp = LocationFloorPlan.objects.get(location=location, floor_number=1)
        self.assertIsNotNone(fp.diagram)
        self.assertEqual(fp.diagram.organization_id, org.pk)
        self.assertEqual(fp.diagram.diagram_type, 'floorplan')
        self.assertEqual(fp.diagram_xml, fp.diagram.diagram_xml)
        return fp

    def test_customer_context_editor(self):
        r = self._post(self._client(self.editor, self.alpha), self.loc)
        fp = self._assert_filed_under(self.loc, self.alpha)
        self.assertRedirects(r, reverse('docs:diagram_detail', args=[fp.diagram.slug]),
                             fetch_redirect_response=False)
        self.loc.refresh_from_db()
        self.assertEqual(self.loc.floorplan_generation_status, 'completed')
        self.assertFalse(Diagram.objects.filter(organization=self.bravo).exists())

    def test_global_view_superuser_files_under_location_owner(self):
        r = self._post(self._client(self.su, None), self.bravo_loc)
        fp = self._assert_filed_under(self.bravo_loc, self.bravo)
        self.assertRedirects(r, reverse('docs:diagram_detail', args=[fp.diagram.slug]),
                             fetch_redirect_response=False)
        self.assertFalse(Diagram.objects.filter(organization=self.alpha).exists())
        self.assertFalse(Diagram.objects.filter(organization__isnull=True).exists())

    def test_regenerating_keeps_previous_drawing_as_version(self):
        c = self._client(self.editor, self.alpha)
        self._post(c, self.loc)
        first = LocationFloorPlan.objects.get(location=self.loc).diagram
        self.generator.generate_floor_plan.return_value = (_builder(XML_2), {})
        self._post(c, self.loc)
        fp = LocationFloorPlan.objects.get(location=self.loc)
        self.assertEqual(fp.diagram_id, first.pk)
        fp.diagram.refresh_from_db()
        self.assertEqual(fp.diagram.diagram_xml, XML_2)
        self.assertEqual(fp.diagram.version_number, 2)
        v = DiagramVersion.objects.get(diagram=first)
        self.assertEqual((v.version_number, v.diagram_xml), (1, XML_1))
        self.assertEqual(Diagram.objects.filter(organization=self.alpha).count(), 1)

    def test_unrelated_diagram_with_same_slug_is_not_overwritten(self):
        other = Diagram.objects.create(organization=self.alpha, title='Other', slug='alpha-hq-ground-floor',
                                       diagram_xml='<keep/>', diagram_type='network')
        self._post(self._client(self.editor, self.alpha), self.loc)
        other.refresh_from_db()
        self.assertEqual(other.diagram_xml, '<keep/>')
        fp = self._assert_filed_under(self.loc, self.alpha)
        self.assertNotEqual(fp.diagram_id, other.pk)

    def test_customer_ai_policy_applies(self):
        from psa_ai.models import AIBusinessPolicy
        client = self._client(self.editor, self.alpha)
        policy = AIBusinessPolicy.objects.create(organization=self.alpha, local_only=True)
        with mock.patch('core.ai_config.get', return_value='anthropic'):
            self._post(client, self.loc)
        self.generator.generate_floor_plan.assert_not_called()
        with mock.patch('core.ai_config.get', return_value='ollama'):
            self._post(client, self.loc)
        self.generator.generate_floor_plan.assert_called_once()
        policy.ai_excluded = True
        policy.save()
        with mock.patch('core.ai_config.get', return_value='ollama'):
            self._post(client, self.loc)
        self.generator.generate_floor_plan.assert_called_once()

    def test_other_customers_location_is_404(self):
        r = self._post(self._client(self.editor, self.alpha), self.bravo_loc)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(LocationFloorPlan.objects.exists())

    def test_readonly_member_refused(self):
        r = self._post(self._client(self.reader, self.alpha), self.loc)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(LocationFloorPlan.objects.exists())
        self.generator.generate_floor_plan.assert_not_called()

    def test_shared_location_files_under_selected_customer(self):
        shared = Location.objects.create(organization=None, is_shared=True, name='Shared DC',
                                         street_address='3 Way', city='Austin', state='TX', postal_code='78701')
        shared.associated_organizations.add(self.alpha)
        # A shared location's owner flags are checked at "no customer", which
        # needs every-customer reach: the superuser in Alpha's context.
        self._post(self._client(self.su, self.alpha), shared)
        self._assert_filed_under(shared, self.alpha)

    def test_shared_location_in_global_view_is_refused_without_writes(self):
        shared = Location.objects.create(organization=None, is_shared=True, name='Shared DC2',
                                         street_address='4 Way', city='Austin', state='TX', postal_code='78701')
        r = self._post(self._client(self.su, None), shared)
        self.assertRedirects(r, reverse('locations:location_detail', args=[shared.pk]),
                             fetch_redirect_response=False)
        self.assertFalse(LocationFloorPlan.objects.exists())
        self.assertFalse(Diagram.objects.exists())
        self.generator.generate_floor_plan.assert_not_called()

    def test_refusal_uses_local_guidance(self):
        from django.contrib.messages import get_messages
        from docs.services.ai_guard import AIRequestRefused

        self.generator.generate_floor_plan.side_effect = AIRequestRefused('private refusal detail')
        response = self._post(self._client(self.editor, self.alpha), self.loc)
        self.assertEqual(response.status_code, 302)
        notices = ' '.join(str(m) for m in get_messages(response.wsgi_request))
        self.assertIn('limit', notices)
        self.assertNotIn('private refusal detail', notices)
        self.assertFalse(LocationFloorPlan.objects.exists())

    def test_generation_failure_keeps_details_out_of_messages_storage_and_logs(self):
        from django.contrib.messages import get_messages

        self.generator.generate_floor_plan.side_effect = RuntimeError('private-provider-detail')
        with self.assertLogs('locations', level='INFO') as logs:
            response = self._post(self._client(self.editor, self.alpha), self.loc, departments=['private-team'])
        self.assertEqual(response.status_code, 302)
        self.loc.refresh_from_db()
        self.assertEqual(self.loc.floorplan_generation_status, 'failed')
        notices = ' '.join(str(m) for m in get_messages(response.wsgi_request))
        self.assertTrue(self.loc.floorplan_error)
        self.assertIn(self.loc.floorplan_error, notices)
        self.assertNotIn('private-', ' '.join([self.loc.floorplan_error, notices, *logs.output]))
