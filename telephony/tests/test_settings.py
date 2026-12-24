"""Administration → Integrations → Phone system (roadmap 99.1 / 99.10)."""
from django.test import Client, override_settings

from assets.models import Contact
from audit.models import AuditLog
from telephony.models import (
    PhoneIndex,
    TelephonyConnection,
    TelephonyExtension,
    TelephonySettings,
)

from ._helpers import (
    TEST_MIDDLEWARE,
    TelephonyTestCase,
    login,
    org,
    scoped_tech,
    superuser,
    twilio_connection,
)

ACCOUNT = 'AC' + 'b' * 32


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SettingsViewTests(TelephonyTestCase):
    def setUp(self):
        self.su = superuser()
        self.c = Client()
        login(self.c, self.su)

    def test_twilio_connection_credentials_are_sealed_and_never_shown(self):
        resp = self.c.post('/telephony/settings/connections/new/', {
            'name': 'Main', 'provider': 'twilio', 'default_region': 'us', 'caller_id_e164': '(312) 555-0100',
            'cred_account_sid': ACCOUNT, 'cred_auth_token': 'tok-123-secret'})
        self.assertEqual(resp.status_code, 302)
        conn = TelephonyConnection.objects.get()
        self.assertFalse(conn.is_active or conn.click_to_call_enabled)
        self.assertEqual((conn.default_region, conn.caller_id_e164), ('US', '+13125550100'))
        self.assertNotIn('tok-123-secret', conn.encrypted_credentials)
        self.assertEqual(conn.get_credentials()['auth_token'], 'tok-123-secret')
        page = self.c.get(f'/telephony/settings/connections/{conn.pk}/')
        self.assertNotContains(page, 'tok-123-secret')
        self.assertFalse(AuditLog.objects.filter(extra_data__icontains='tok-123-secret').exists())
        # Blank keeps the stored secret.
        self.c.post(f'/telephony/settings/connections/{conn.pk}/', {
            'name': 'Main', 'default_region': 'US', 'cred_account_sid': '', 'cred_auth_token': ''})
        conn.refresh_from_db()
        self.assertEqual(conn.get_credentials()['auth_token'], 'tok-123-secret')

    def test_twilio_validation(self):
        resp = self.c.post('/telephony/settings/connections/new/', {
            'name': 'Bad', 'provider': 'twilio', 'default_region': 'US', 'cred_account_sid': 'nope',
            'click_to_call_enabled': 'on'})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(TelephonyConnection.objects.exists())

    def test_signed_connection_secret_shown_once(self):
        resp = self.c.post('/telephony/settings/connections/new/', {
            'name': 'Bridge', 'provider': 'signed', 'default_region': 'US'})
        conn = TelephonyConnection.objects.get()
        secret = conn.get_credentials()['hmac_secret']
        self.assertContains(resp, secret)
        self.assertEqual(resp['Cache-Control'], 'no-store')
        self.assertNotContains(self.c.get('/telephony/settings/'), secret)
        self.c.post(f'/telephony/settings/connections/{conn.pk}/rotate-secret/')
        conn.refresh_from_db()
        self.assertNotEqual(conn.get_credentials()['hmac_secret'], secret)

    def test_extension_mapping_normalizes_and_is_unique(self):
        conn = twilio_connection()
        tech = scoped_tech('set-tech', org('Set A'))
        self.c.post(f'/telephony/settings/connections/{conn.pk}/extensions/add/', {'user': tech.pk,
                                                                                  'address': '312 201 0111'})
        self.assertEqual(TelephonyExtension.objects.get().address, '+13122010111')
        self.c.post(f'/telephony/settings/connections/{conn.pk}/extensions/add/', {'user': tech.pk,
                                                                                  'address': 'client:bob'})
        self.c.post(f'/telephony/settings/connections/{conn.pk}/extensions/add/', {'user': self.su.pk,
                                                                                  'address': 'bad address<>'})
        self.assertEqual(TelephonyExtension.objects.count(), 1)

    def test_enabling_builds_the_index_and_recording_needs_the_notice(self):
        Contact.objects.create(organization=org('Set B'), first_name='A', last_name='B', phone='3122010123')
        resp = self.c.post('/telephony/settings/', {'enabled': 'on', 'recording_links_enabled': 'on',
                                                    'click_to_call_per_minute': '5'})
        self.assertEqual(resp.status_code, 200)        # refused: notice not confirmed
        self.assertFalse(TelephonySettings.load().enabled)
        self.c.post('/telephony/settings/', {'enabled': 'on', 'click_to_call_per_minute': '5'})
        self.assertTrue(TelephonySettings.load().enabled)
        self.assertEqual(PhoneIndex.objects.count(), 1)
        self.c.post('/telephony/settings/', {'enabled': 'on', 'recording_links_enabled': 'on',
                                             'recording_notice_acknowledged': 'on', 'click_to_call_per_minute': '5'})
        row = TelephonySettings.load()
        self.assertTrue(row.recording_links_enabled)
        self.assertEqual(row.recording_notice_acknowledged_by, self.su)
