"""Roadmap 157.10: with the Location maps module off, no address or position is
sent to a map, property or picture service."""
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Organization, SystemSetting
from core.tests._r681_fixture import TEST_MIDDLEWARE
from locations.forms import LocationForm
from locations.models import Location
from locations.services import get_geocoding_service, get_imagery_service, get_property_service

ADDRESS = {'street_address': '1 Main St', 'city': 'Springfield', 'state': 'IL', 'postal_code': '62701'}


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class LookupsOffTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.org = Organization.objects.create(name='Map Co', slug='map-co')
        self.site = Location.objects.create(organization=self.org, name='HQ', latitude=1, longitude=2, **ADDRESS)
        self.user = User.objects.create_superuser('map_su', 'm@x.test', 'pw')
        self.client.force_login(self.user)
        s = self.client.session
        s['current_organization_id'] = self.org.pk
        s.save()
        self.switch(False)
        patcher = mock.patch('requests.sessions.Session.request', side_effect=AssertionError('sent out'))
        self.sent = patcher.start()
        self.addCleanup(patcher.stop)

    def switch(self, on):
        s = SystemSetting.get_settings()
        s.locations_map_enabled = on
        s.save()

    def test_no_service_sends_anything(self):
        with mock.patch.object(get_imagery_service(), 'provider', 'google'), \
                mock.patch.object(get_imagery_service(), 'google_api_key', 'k'):
            self.assertIsNone(get_geocoding_service().geocode_address('1 Main St'))
            self.assertIsNone(get_geocoding_service().reverse_geocode(1, 2))
            self.assertIsNone(get_property_service().get_property_data('1 Main St'))
            self.assertIsNone(get_imagery_service().fetch_satellite_image(1, 2))
            self.assertIsNone(get_imagery_service().fetch_street_view_image(1, 2))
            self.assertFalse(get_imagery_service().check_street_view_availability(1, 2))
        self.sent.assert_not_called()

    def test_with_the_module_on_the_address_is_looked_up(self):
        self.switch(True)
        get_geocoding_service().geocode_address('1 Main St')
        self.sent.assert_called()

    def test_buttons_say_why(self):
        for name in ('refresh_geocoding', 'refresh_property_data', 'refresh_satellite_image'):
            with self.subTest(button=name):
                r = self.client.post(reverse(f'locations:{name}', args=[self.site.pk]))
                self.assertIn('Address lookups are off', r.json()['error'])
        self.sent.assert_not_called()

    def test_the_form_offers_no_lookups(self):
        self.assertNotIn('auto_geocode', LocationForm(organization=self.org, user=self.user).fields)
        self.assertNotContains(self.client.get(reverse('locations:location_create')), 'auto-tab')
        self.switch(True)
        self.assertContains(self.client.get(reverse('locations:location_create')), 'auto-tab')

    def test_a_new_customer_with_an_address_is_saved_without_a_lookup(self):
        r = self.client.post(reverse('accounts:organization_create'), {
            'name': 'New Map Co', 'slug': 'new-map-co', 'country': 'United States', 'organization_type': 'fully_managed',
            'auto_create_location': 'on', 'is_active': 'on', **ADDRESS}, follow=True)
        self.assertTrue(Location.objects.filter(organization__name='New Map Co').exists(),
                        getattr(r.context and r.context.get('form'), 'errors', ''))
        self.assertNotContains(r, 'no map position found')
        self.sent.assert_not_called()

    def test_no_google_map_and_no_command(self):
        with mock.patch('core.ai_config.get', return_value='AIza-key'):
            page = self.client.get(reverse('locations:location_detail', args=[self.site.pk]))
            self.assertNotContains(page, 'google.com/maps/embed')
        with self.assertRaisesMessage(CommandError, 'Address lookups are off'):
            call_command('geocode_locations', stdout=StringIO())
