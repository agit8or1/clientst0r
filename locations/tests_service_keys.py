"""51.170: map and property services use the key saved now and never log it."""
from unittest import mock

import requests
from django.test import TestCase, override_settings

from locations.services.geocoding import get_geocoding_service
from locations.services.property_data import get_property_service

KEY = 'made-up-secret-key'


def refused(url, *args, **kwargs):
    raise requests.ConnectionError(f'Max retries exceeded with url: {url}?key={KEY}')


class ServiceKeyTests(TestCase):

    def test_a_replaced_key_applies_to_the_next_lookup(self):
        with override_settings(GOOGLE_MAPS_API_KEY='old'):
            self.assertEqual(get_geocoding_service().google_api_key, 'old')
        with override_settings(GOOGLE_MAPS_API_KEY='new'):
            self.assertEqual(get_geocoding_service().google_api_key, 'new')
            self.assertEqual(get_property_service().geocoding.google_api_key, 'new')
        self.assertFalse(get_geocoding_service().use_google)

    @override_settings(GOOGLE_MAPS_API_KEY=KEY, REGRID_API_KEY=KEY, ATTOM_API_KEY=KEY)
    def test_a_failed_request_does_not_log_the_key(self):
        geo, prop = get_geocoding_service(), get_property_service()
        calls = (lambda: geo._geocode_google('1 Main St'), lambda: geo.reverse_geocode(1.5, 2.5),
                 lambda: geo.get_place_details('place'), lambda: geo.find_nearby_places(1.5, 2.5),
                 lambda: prop._fetch_regrid_data(1.5, 2.5), lambda: prop._fetch_attom_data('1 Main St'))
        for call in calls:
            with mock.patch('requests.get', side_effect=refused), self.assertLogs(level='ERROR') as logs:
                call()
            self.assertNotIn(KEY, ' '.join(logs.output))
            self.assertIn('ConnectionError', ' '.join(logs.output))
