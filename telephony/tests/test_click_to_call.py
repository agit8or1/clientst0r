"""Click-to-call honesty (roadmap 99.5): own extension only, never shown as
connected until the provider says a person answered, never retried. The
provider REST call is mocked; no real call is placed."""
from unittest import mock

import requests
from django.test import Client, override_settings

from audit.models import AuditLog
from core.models import SystemSetting
from telephony.adapters.base import ProviderError, ProviderTimeout
from telephony.adapters.twilio import TwilioAdapter
from telephony.models import CallRecord, TelephonyExtension

from ._helpers import (
    TEST_MIDDLEWARE,
    TelephonyTestCase,
    enable,
    login,
    org,
    post_twilio,
    scoped_tech,
    sid,
    twilio_connection,
    twilio_params,
)

ORIGINATE = 'telephony.adapters.twilio.TwilioAdapter.originate'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class ClickToCallTests(TelephonyTestCase):
    def setUp(self):
        enable()
        s = SystemSetting.get_settings()
        s.site_url = 'https://clientst0r.example.test'
        s.save()
        self.conn = twilio_connection(click_to_call_enabled=True)
        self.a = org('C2C A')
        self.tech = scoped_tech('c2c-tech', self.a)
        self.other = scoped_tech('c2c-other', self.a)
        self.ext = TelephonyExtension.objects.create(connection=self.conn, user=self.tech, address='+13125550111')
        TelephonyExtension.objects.create(connection=self.conn, user=self.other, address='+13125550122')
        self.c = Client()
        login(self.c, self.tech, self.a)

    def _call(self, number='(312) 201-0123'):
        return self.c.post('/telephony/call/', {'number': number})

    def test_rings_only_the_requesters_own_extension(self):
        with mock.patch(ORIGINATE, return_value=sid(9)) as orig:
            resp = self._call()
        self.assertEqual(resp.status_code, 200)
        conn, agent, target, url = orig.call_args.args
        self.assertEqual((agent, target), ('+13125550111', '+13122010123'))
        call = CallRecord.objects.get()
        self.assertTrue(url.startswith(f'https://clientst0r.example.test/telephony/webhooks/{conn.pk}/?c='))
        self.assertEqual((call.state, call.provider_call_id, call.requested_by), ('requested', sid(9), self.tech))
        self.assertEqual(resp.json()['call']['state'], 'requested')

    def test_without_extension_refused(self):
        self.ext.delete()
        with mock.patch(ORIGINATE) as orig:
            self.assertEqual(self._call().status_code, 403)
        orig.assert_not_called()

    def test_connection_click_to_call_off_refused(self):
        self.conn.click_to_call_enabled = False
        self.conn.save()
        with mock.patch(ORIGINATE) as orig:
            self.assertEqual(self._call().status_code, 403)
        orig.assert_not_called()

    def test_invalid_number_refused_before_provider(self):
        with mock.patch(ORIGINATE) as orig:
            self.assertEqual(self._call('12').status_code, 400)
        orig.assert_not_called()
        self.assertFalse(CallRecord.objects.exists())

    def test_provider_refusal_is_failed_never_connected_and_not_retried(self):
        with mock.patch(ORIGINATE, side_effect=ProviderError('Provider refused the call (HTTP 400).')) as orig:
            resp = self._call()
        self.assertEqual(orig.call_count, 1)
        body = resp.json()
        self.assertFalse(body['ok'])
        self.assertEqual(body['call']['state'], 'failed')
        call = CallRecord.objects.get()
        self.assertEqual((call.state, call.answered_at), ('failed', None))
        self.assertTrue(AuditLog.objects.filter(object_type='telephony.CallRecord', success=False).exists())

    def test_provider_timeout_is_unconfirmed(self):
        with mock.patch(ORIGINATE, side_effect=ProviderTimeout('No answer.')):
            body = self._call().json()
        self.assertEqual(body['call']['state'], 'unconfirmed')
        self.assertNotEqual(CallRecord.objects.get().state, 'connected')

    def test_connected_only_after_the_dialled_leg_answers(self):
        with mock.patch(ORIGINATE, return_value=sid(9)):
            self._call()
        call = CallRecord.objects.get()
        q = f'c={call.correlation}'
        base = {'CallSid': sid(9), 'Direction': 'outbound-api', 'From': '+13125550100', 'To': '+13125550111'}
        post_twilio(Client(), self.conn, twilio_params(CallStatus='in-progress', SequenceNumber='1', **base), q)
        call.refresh_from_db()
        self.assertEqual(call.state, 'dialing')   # the technician picked up; the customer has not
        child = {'CallSid': sid(10), 'ParentCallSid': sid(9), 'Direction': 'outbound-dial', 'To': '+13122010123'}
        post_twilio(Client(), self.conn, twilio_params(CallStatus='in-progress', SequenceNumber='1', **child), q)
        call.refresh_from_db()
        self.assertEqual((call.state, call.user), ('connected', self.tech))
        poll = self.c.get('/telephony/me/active/').json()
        self.assertEqual(poll['calls'][0]['state'], 'connected')

    def test_customer_never_answering_ends_failed(self):
        with mock.patch(ORIGINATE, return_value=sid(9)):
            self._call()
        call = CallRecord.objects.get()
        params = twilio_params(CallSid=sid(9), Direction='outbound-api', CallStatus='completed', SequenceNumber='3',
                               From='+13125550100', To='+13125550111')
        post_twilio(Client(), self.conn, params, f'c={call.correlation}')
        call.refresh_from_db()
        self.assertEqual(call.state, 'failed')

    def test_rate_limit(self):
        with mock.patch(ORIGINATE, return_value=None) as orig:
            orig.side_effect = [sid(i) for i in range(1, 10)]
            codes = [self._call().status_code for _ in range(6)]
        self.assertEqual(codes, [200] * 5 + [429])

    def test_missing_https_site_url_refused_and_nothing_stored(self):
        s = SystemSetting.get_settings()
        s.site_url = ''
        s.save()
        with mock.patch(ORIGINATE) as orig:
            self.assertEqual(self._call().status_code, 400)
        orig.assert_not_called()
        self.assertFalse(CallRecord.objects.exists())

    def test_get_and_missing_csrf_refused(self):
        self.assertEqual(self.c.get('/telephony/call/').status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        login(strict, self.tech, self.a)
        self.assertEqual(strict.post('/telephony/call/', {'number': '3122010123'}).status_code, 403)


class TwilioOriginateRequestTests(TelephonyTestCase):
    """The REST request we build, against a mocked session (no network)."""

    def setUp(self):
        self.conn = twilio_connection(click_to_call_enabled=True)

    def _session(self, status=201, body=None, exc=None):
        session = mock.Mock()
        if exc:
            session.post.side_effect = exc
        else:
            session.post.return_value = mock.Mock(status_code=status, json=mock.Mock(return_value=body or {}))
        return mock.patch('telephony.adapters.twilio._session', return_value=session), session

    def test_request_shape(self):
        patcher, session = self._session(body={'sid': sid(5)})
        with patcher:
            got = TwilioAdapter().originate(self.conn, '+13125550111', '+13122010123', 'https://x.test/cb?c=1&d=2')
        self.assertEqual(got, sid(5))
        url = session.post.call_args.args[0]
        data = {k: v for k, v in session.post.call_args.kwargs['data'] if k != 'StatusCallbackEvent'}
        self.assertTrue(url.endswith(f'/Accounts/AC{"a" * 32}/Calls.json'))
        self.assertEqual((data['To'], data['From']), ('+13125550111', '+13125550100'))
        self.assertIn('<Number statusCallbackEvent="initiated ringing answered completed" '
                      'statusCallback="https://x.test/cb?c=1&amp;d=2">+13122010123</Number>', data['Twiml'])
        self.assertEqual(session.post.call_args.kwargs['timeout'], (5, 10))

    def test_errors(self):
        for kwargs, exc in (({'status': 401, 'body': {'code': 20003}}, ProviderError),
                            ({'body': {}}, ProviderError),
                            ({'exc': requests.Timeout()}, ProviderTimeout),
                            ({'exc': requests.ConnectionError()}, ProviderError)):
            patcher, _s = self._session(**kwargs)
            with self.subTest(kwargs), patcher, self.assertRaises(exc):
                TwilioAdapter().originate(self.conn, '+13125550111', '+13122010123', 'https://x.test/cb')

    def test_error_message_has_no_credentials(self):
        patcher, _s = self._session(status=401, body={'code': 20003, 'message': 'Authenticate test-auth-token'})
        with patcher, self.assertRaises(ProviderError) as ctx:
            TwilioAdapter().originate(self.conn, '+13125550111', '+13122010123', 'https://x.test/cb')
        self.assertNotIn('test-auth-token', str(ctx.exception))
