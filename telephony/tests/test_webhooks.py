"""Webhook verification, replay protection and call state (roadmap 99.1 / 99.6).
All requests are signed locally; no provider is contacted."""
import time
from datetime import timedelta
from email.utils import format_datetime

from django.http import QueryDict
from django.test import Client, override_settings
from django.utils import timezone

from telephony.adapters.twilio import compute_signature, signature_valid
from telephony.models import CallEvent, CallRecord, TelephonyConnection

from ._helpers import (
    TEST_MIDDLEWARE,
    TelephonyTestCase,
    enable,
    post_signed,
    post_twilio,
    sid,
    signed_connection,
    twilio_connection,
)


class TwilioSignatureVectorTests(TelephonyTestCase):
    def test_matches_the_published_sdk_test_vector(self):
        # twilio-python tests/unit/test_request_validator.py
        params = QueryDict(mutable=True)
        for k, v in {'CallSid': 'CA1234567890ABCDE', 'Caller': '+14158675309', 'Digits': '1234',
                     'From': '+14158675309', 'To': '+18005551212'}.items():
            params[k] = v
        url = 'https://mycompany.com/myapp.php?foo=1&bar=2'
        self.assertEqual(compute_signature('12345', url, params), 'RSOYDt4T1cUTdK1PDd93/VVr8B8=')
        self.assertTrue(signature_valid('12345', 'https://mycompany.com:443/myapp.php?foo=1&bar=2', params,
                                        'RSOYDt4T1cUTdK1PDd93/VVr8B8='))
        self.assertFalse(signature_valid('12345', url, params, 'RSOYDt4T1cUTdK1PDd93/VVr8B8X'))
        self.assertFalse(signature_valid('', url, params, ''))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TwilioWebhookTests(TelephonyTestCase):
    def setUp(self):
        enable()
        self.conn = twilio_connection()
        self.c = Client()

    def test_valid_event_creates_a_ringing_call(self):
        resp = post_twilio(self.c, self.conn, _p())
        self.assertEqual(resp.status_code, 200)
        call = CallRecord.objects.get()
        self.assertEqual((call.state, call.direction, call.remote_e164), ('ringing', 'inbound', '+13122010123'))

    def test_bad_signature_is_refused_and_counted(self):
        resp = post_twilio(self.c, self.conn, _p(), signature='bogus')
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(CallRecord.objects.exists())
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.refused_count, 1)
        self.assertNotIn('+1312', self.conn.last_refusal)  # no payload in the note

    def test_wrong_token_and_tampered_body_refused(self):
        self.assertEqual(post_twilio(self.c, self.conn, _p(), token='other').status_code, 403)
        params = _p()
        good = QueryDict(mutable=True)
        for k, v in params.items():
            good[k] = v
        sig = compute_signature('test-auth-token', f'http://testserver/telephony/webhooks/{self.conn.pk}/', good)
        params['From'] = '+13129990000'   # body changed after signing
        self.assertEqual(post_twilio(self.c, self.conn, params, signature=sig).status_code, 403)

    def test_other_account_refused(self):
        self.assertEqual(post_twilio(self.c, self.conn, _p(AccountSid='AC' + 'b' * 32)).status_code, 403)

    def test_replayed_request_is_acknowledged_but_not_applied(self):
        params = _p()
        self.assertEqual(post_twilio(self.c, self.conn, params).status_code, 200)
        resp = post_twilio(self.c, self.conn, params)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get('duplicate'))
        self.assertEqual(CallEvent.objects.count(), 1)

    def test_same_event_in_a_new_request_is_deduplicated(self):
        post_twilio(self.c, self.conn, _p())
        resp = post_twilio(self.c, self.conn, _p(), query='retry=1')
        self.assertEqual(resp.json()['duplicates'], 1)
        self.assertEqual(CallEvent.objects.count(), 1)

    def test_stale_timestamp_refused(self):
        old = format_datetime(timezone.now() - timedelta(minutes=30))
        self.assertEqual(post_twilio(self.c, self.conn, _p(Timestamp=old)).status_code, 401)

    def test_shared_key_signature_mode_refused(self):
        resp = post_twilio(self.c, self.conn, _p(), HTTP_X_TWILIO_WEBHOOKS_SIGNATURE_SETTINGS='key=K1')
        self.assertEqual(resp.status_code, 403)

    def test_invalid_call_sid_refused(self):
        self.assertEqual(post_twilio(self.c, self.conn, _p(CallSid='nope')).status_code, 400)

    def test_get_and_json_refused(self):
        self.assertEqual(self.c.get(f'/telephony/webhooks/{self.conn.pk}/').status_code, 405)
        resp = self.c.post(f'/telephony/webhooks/{self.conn.pk}/', data='{}', content_type='application/json')
        self.assertEqual(resp.status_code, 415)



def _p(**over):
    from ._helpers import twilio_params
    return twilio_params(**over)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TwilioCallStateTests(TelephonyTestCase):
    """A parent leg in progress is Twilio running the call flow, not a person;
    only a child leg answering marks the call connected."""

    def setUp(self):
        enable()
        self.conn = twilio_connection()
        self.c = Client()

    def _send(self, n, **over):
        self.assertEqual(post_twilio(self.c, self.conn, _p(SequenceNumber=str(n), **over)).status_code, 200)
        return CallRecord.objects.get()

    def test_parent_in_progress_is_not_connected(self):
        call = self._send(0, CallStatus='in-progress')
        self.assertEqual(call.state, 'ringing')
        self.assertIsNone(call.answered_at)

    def test_unanswered_inbound_call_ends_missed(self):
        self._send(0)
        call = self._send(1, CallStatus='completed', CallDuration='12')
        self.assertEqual((call.state, call.duration_s, call.outcome), ('missed', 12, 'completed'))

    def test_child_leg_answer_connects_then_completes(self):
        self._send(0)
        self._send(0, CallSid=sid(2), ParentCallSid=sid(1), Direction='outbound-dial', To='client:alice',
                   CallStatus='in-progress')
        call = self._send(2, CallStatus='completed', CallDuration='65')
        self.assertEqual((call.state, call.duration_s), ('completed', 65))
        self.assertIsNotNone(call.answered_at)

    def test_out_of_order_events_never_move_backwards_and_terminal_is_final(self):
        self._send(0, CallSid=sid(2), ParentCallSid=sid(1), Direction='outbound-dial', CallStatus='in-progress')
        call = self._send(0, CallStatus='ringing')
        self.assertEqual(call.state, 'connected')
        self._send(5, CallStatus='completed')
        call = self._send(3, CallStatus='queued')
        self.assertEqual(call.state, 'completed')

    def test_recording_link_ignored_while_recording_links_off(self):
        call = self._send(1, CallStatus='completed', RecordingUrl='https://api.twilio.com/rec/RE1')
        self.assertEqual(call.recording_url, '')

    def test_recording_link_kept_when_on(self):
        enable(recording_links_enabled=True)
        call = self._send(1, CallStatus='completed', RecordingUrl='https://api.twilio.com/rec/RE1')
        self.assertEqual(call.recording_url, 'https://api.twilio.com/rec/RE1')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SignedContractTests(TelephonyTestCase):
    def setUp(self):
        enable()
        self.conn = signed_connection()
        self.c = Client()

    def _ev(self, n=1, kind='call.ringing', **over):
        ev = {'event_id': f'e{n}', 'call_id': 'pbx-1', 'type': kind, 'direction': 'inbound',
              'from': '3122010123', 'to': '+13125550100', 'extension': '201', 'seq': n}
        ev.update(over)
        return ev

    def test_valid_batch_applies_in_rank_order(self):
        resp = post_signed(self.c, self.conn, [self._ev(1), self._ev(2, 'call.answered'), self._ev(3, 'call.ended',
                                                                                                    duration_s=30)])
        self.assertEqual(resp.status_code, 200)
        call = CallRecord.objects.get()
        self.assertEqual((call.state, call.duration_s, call.remote_e164), ('completed', 30, '+13122010123'))

    def test_timestamp_is_mandatory(self):
        self.assertEqual(post_signed(self.c, self.conn, [self._ev()], ts='').status_code, 401)

    def test_stale_timestamp_refused(self):
        self.assertEqual(post_signed(self.c, self.conn, [self._ev()], ts=str(int(time.time()) - 3600)).status_code,
                         401)

    def test_bad_signature_and_wrong_secret_refused(self):
        self.assertEqual(post_signed(self.c, self.conn, [self._ev()], signature='sha256=00').status_code, 403)
        self.assertEqual(post_signed(self.c, self.conn, [self._ev()], secret='other').status_code, 403)
        self.assertFalse(CallRecord.objects.exists())

    def test_replay_and_redelivered_event(self):
        ts = str(int(time.time()))
        post_signed(self.c, self.conn, [self._ev()], ts=ts)
        self.assertTrue(post_signed(self.c, self.conn, [self._ev()], ts=ts).json().get('duplicate'))
        redelivered = post_signed(self.c, self.conn, [self._ev()], ts=str(int(ts) + 1))
        self.assertEqual(redelivered.json()['duplicates'], 1)
        self.assertEqual(CallEvent.objects.count(), 1)

    def test_bad_payloads(self):
        self.assertEqual(post_signed(self.c, self.conn, None, body=b'not json').status_code, 400)
        self.assertEqual(post_signed(self.c, self.conn, [self._ev(kind='call.teleport')]).status_code, 400)
        self.assertEqual(post_signed(self.c, self.conn, [self._ev(n) for n in range(101)]).status_code, 413)

    def test_missed_after_answer_counts_as_completed(self):
        post_signed(self.c, self.conn, [self._ev(1, 'call.answered'), self._ev(2, 'call.missed')])
        self.assertEqual(CallRecord.objects.get().state, 'completed')

    def test_extension_assigns_the_technician(self):
        from django.contrib.auth.models import User

        from telephony.models import TelephonyExtension
        tech = User.objects.create_user('ext-tech', 'e@example.test', 'pw')
        TelephonyExtension.objects.create(connection=self.conn, user=tech, address='201')
        post_signed(self.c, self.conn, [self._ev()])
        self.assertEqual(CallRecord.objects.get().user, tech)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class DisabledByDefaultTests(TelephonyTestCase):
    def test_defaults_are_off(self):
        from telephony.models import TelephonySettings
        row = TelephonySettings.load()
        self.assertFalse(row.enabled or row.recording_links_enabled)
        conn = TelephonyConnection.objects.create(name='New', provider='twilio')
        self.assertFalse(conn.is_active or conn.click_to_call_enabled)

    def test_webhook_404_while_off_or_inactive(self):
        conn = twilio_connection()
        c = Client()
        self.assertEqual(post_twilio(c, conn, _p()).status_code, 404)
        enable()
        conn.is_active = False
        conn.save()
        self.assertEqual(post_twilio(c, conn, _p()).status_code, 404)
        self.assertEqual(c.post('/telephony/webhooks/999999/').status_code, 404)
        self.assertFalse(CallRecord.objects.exists())

    def test_staff_pages_404_while_off(self):
        from ._helpers import login, superuser
        c = Client()
        login(c, superuser())
        for url in ('/telephony/calls/', '/telephony/calls/1/'):
            with self.subTest(url):
                self.assertEqual(c.get(url).status_code, 404)
        self.assertEqual(c.post('/telephony/call/', {'number': '3122010123'}).status_code, 404)
        self.assertEqual(c.get('/telephony/me/active/').json(), {'enabled': False, 'calls': []})
        self.assertEqual(c.get('/telephony/settings/').status_code, 200)  # where it is switched on
