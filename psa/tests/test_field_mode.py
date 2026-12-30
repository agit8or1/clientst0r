"""Field Mode (roadmap 21.1, 21.6, 21.9, 21.13, 21.14): site check-in /
check-out, opted-in GPS, mileage, offline replay and Web Push."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from accounts.models import Membership, Role
from core.models import Organization
from psa.models import (FieldModePreference, FieldSyncReceipt, MileageLog, Queue, SiteVisit, Ticket,
                        TicketPriority, TicketStatus, TicketTimeEntry, TicketType, WebPushSubscription)
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed

# RFC 8291 Appendix A test vector.
RFC_PLAINTEXT = b'When I grow up, I want to be a watermelon'
RFC_AUTH = 'BTBZMqHH6r4Tts7J_aSIgg'
RFC_UA_PUBLIC = ('BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4')
RFC_UA_PRIVATE = 'q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94'
RFC_AS_PRIVATE = 'yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw'
RFC_SALT = 'DGv6ra1nlYgDCS1FRnbzlw'
RFC_BODY = ('DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzA'
            'C8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN')
FCM = 'https://fcm.googleapis.com/fcm/send/abc123'


def _ua_keys():
    """A browser-side key pair + auth secret, as a subscription would carry."""
    import os
    from cryptography.hazmat.primitives.asymmetric import ec
    from psa import webpush
    key = ec.generate_private_key(ec.SECP256R1())
    return key, webpush.b64u_encode(webpush._public_bytes(key.public_key())), webpush.b64u_encode(os.urandom(16))


def _decrypt(body, ua_key, auth):
    """Receiver side of RFC 8291, to prove what we send decrypts."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from psa import webpush
    salt, idlen = body[:16], body[20]
    as_public = body[21:21 + idlen]
    ct = body[21 + idlen:]
    shared = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ua_public = webpush._public_bytes(ua_key.public_key())
    ikm = webpush._hkdf(webpush.b64u_decode(auth), shared, b'WebPush: info\x00' + ua_public + as_public, 32)
    cek = webpush._hkdf(salt, ikm, b'Content-Encoding: aes128gcm\x00', 16)
    nonce = webpush._hkdf(salt, ikm, b'Content-Encoding: nonce\x00', 12)
    plain = AESGCM(cek).decrypt(nonce, ct, None)
    assert plain.endswith(b'\x02')
    return plain[:-1]


class WebPushCryptoTests(SimpleTestCase):

    def test_rfc8291_vector(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        from psa import webpush
        as_key = ec.derive_private_key(int.from_bytes(webpush.b64u_decode(RFC_AS_PRIVATE), 'big'), ec.SECP256R1())
        out = webpush.encrypt(RFC_PLAINTEXT, RFC_UA_PUBLIC, RFC_AUTH, _server_key=as_key,
                              _salt=webpush.b64u_decode(RFC_SALT))
        self.assertEqual(webpush.b64u_encode(out), RFC_BODY)
        ua_key = ec.derive_private_key(int.from_bytes(webpush.b64u_decode(RFC_UA_PRIVATE), 'big'), ec.SECP256R1())
        self.assertEqual(_decrypt(out, ua_key, RFC_AUTH), RFC_PLAINTEXT)

    def test_random_round_trip(self):
        from psa import webpush
        ua_key, p256dh, auth = _ua_keys()
        body = webpush.encrypt(b'{"title":"x"}', p256dh, auth)
        self.assertEqual(_decrypt(body, ua_key, auth), b'{"title":"x"}')

    def test_bad_keys_rejected(self):
        from psa import webpush
        with self.assertRaises(webpush.WebPushError):
            webpush.encrypt(b'x', 'pub', 'auth')

    def test_vapid_jwt_verifies(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        from psa import webpush
        key, _pub, _pem = webpush.generate_key_pair()
        token = webpush.vapid_jwt(key, 'https://fcm.googleapis.com', subject='mailto:a@b.c', now=1000)
        head, claims, sig = token.split('.')
        raw = webpush.b64u_decode(sig)
        der = encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        key.public_key().verify(der, f'{head}.{claims}'.encode(), ec.ECDSA(hashes.SHA256()))
        data = json.loads(webpush.b64u_decode(claims))
        self.assertEqual(data, {'aud': 'https://fcm.googleapis.com', 'exp': 1000 + 43200, 'sub': 'mailto:a@b.c'})

    def test_endpoint_authority(self):
        from psa import webpush
        for bad in ('https://fcm.googleapis.com:/x', 'https://fcm.googleapis.com:0443/x',
                    'https://-bad.push.apple.com/path', 'https://a..push.apple.com/path',
                    'https://fcm.googleapis.com/x#fragment', 'https://a。b.push.apple.com/path'):
            with self.subTest(endpoint=bad):
                self.assertFalse(webpush.allowed_endpoint(bad))

    def test_push_canonical_origin(self):
        from psa import webpush
        subscription = mock.Mock(endpoint='https://FCM.GOOGLEAPIS.COM.:443/push/a%2Fb?token=abc%3D')
        with mock.patch.object(webpush, 'vapid_keys', return_value=(None, 'public')), \
                mock.patch.object(webpush, 'encrypt', return_value=b'body'), \
                mock.patch.object(webpush, 'vapid_jwt', return_value='signed') as jwt, \
                mock.patch('requests.Session.post', return_value=mock.Mock(status_code=201)) as post:
            self.assertTrue(webpush.deliver(subscription, {})['success'])
        jwt.assert_called_once_with(None, 'https://fcm.googleapis.com')
        self.assertEqual(post.call_args.args[0], 'https://fcm.googleapis.com/push/a%2Fb?token=abc%3D')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])

    def test_invalid_stored_push(self):
        from psa import webpush
        subscription = mock.Mock(endpoint='https://fcm.googleapis.com:/push')
        with mock.patch.object(webpush, 'vapid_keys') as keys, mock.patch.object(webpush, 'build_guarded_session') as session:
            self.assertFalse(webpush.deliver(subscription, {})['success'])
        keys.assert_not_called()
        session.assert_not_called()
        self.assertFalse(subscription.is_active)

    def test_endpoint_allow_list(self):
        from psa import webpush
        self.assertTrue(webpush.allowed_endpoint(FCM))
        self.assertTrue(webpush.allowed_endpoint('https://updates.push.services.mozilla.com/wpush/v2/x'))
        self.assertTrue(webpush.allowed_endpoint('https://web.push.apple.com/abc'))
        for bad in ('http://fcm.googleapis.com/x', 'https://127.0.0.1/x', 'https://evil.example/x',
                    'https://fcm.googleapis.com.evil.example/x', 'https://user:pw@fcm.googleapis.com/x',
                    'https://fcm.googleapis.com:8443/x', 'https://fcm.googleapis.com:bad/x',
                    'https://@fcm.googleapis.com/x', 'https://fcm.googleapis.com/x#bad blank',
                    'https://fcm.googleapis.com:65536/x', 'https://fcm.googleapis.com/x' + chr(92) + 'y', '', None):
            self.assertFalse(webpush.allowed_endpoint(bad), bad)
        with override_settings(WEBPUSH_ALLOWED_HOST_SUFFIXES=['push.example.net']):
            self.assertTrue(webpush.allowed_endpoint('https://a.push.example.net/x'))
        with override_settings(WEBPUSH_ALLOWED_HOST_SUFFIXES='.PUSH.EXAMPLE.NET'):
            self.assertTrue(webpush.allowed_endpoint('https://push.example.net/x'))
            self.assertFalse(webpush.allowed_endpoint('https://notpush.example.net/x'))

    def test_payload_only_same_origin_paths(self):
        from psa import webpush
        self.assertEqual(json.loads(webpush.build_payload('t', url='https://evil.example/'))['url'], '/')
        self.assertEqual(json.loads(webpush.build_payload('t', url='//evil.example/'))['url'], '/')
        self.assertEqual(json.loads(webpush.build_payload('t', url='/psa/t/1/'))['url'], '/psa/t/1/')


class WebPushDeliveryTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user('pushy', 'p@x.com', 'pw')
        self.ua_key, p256dh, self.auth = _ua_keys()
        self.sub = WebPushSubscription.objects.create(user=self.user, endpoint=FCM, p256dh_key=p256dh,
                                                      auth_secret=self.auth)

    def test_key_pair_generated_once(self):
        from psa import webpush
        from psa.models import WebPushVapidKey
        a = webpush.public_key()
        self.assertEqual(webpush.public_key(), a)
        self.assertEqual(WebPushVapidKey.objects.count(), 1)
        self.assertEqual(len(webpush.b64u_decode(a)), 65)

    def test_settings_keys_must_match(self):
        from psa import webpush
        _key, pub, pem = webpush.generate_key_pair()
        with override_settings(WEBPUSH_VAPID_PUBLIC_KEY=pub, WEBPUSH_VAPID_PRIVATE_KEY=pem):
            self.assertEqual(webpush.public_key(), pub)
        _k2, other, _p2 = webpush.generate_key_pair()
        with override_settings(WEBPUSH_VAPID_PUBLIC_KEY=other, WEBPUSH_VAPID_PRIVATE_KEY=pem):
            with self.assertRaises(webpush.WebPushError):
                webpush.vapid_keys()

    def test_mixed_dns_answers_are_blocked_before_connecting(self):
        import socket
        answers = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))
                   for ip in ('8.8.8.8', '10.0.0.1')]
        with mock.patch('core.safe_http.socket.getaddrinfo', return_value=answers) as lookup, \
                mock.patch('core.safe_http.urllib3_connection.create_connection') as connect:
            result = self.sub.send(title='Assigned')
        lookup.assert_called()
        connect.assert_not_called()
        self.assertFalse(result['success'])
        self.assertFalse(result['retryable'])
        self.assertIn('blocked', result['error'])
        self.assertNotIn(self.sub.endpoint, result['error'])

    def test_deliver_success_posts_encrypted_vapid_request(self):
        resp = mock.Mock(status_code=201)
        with mock.patch('requests.Session.post', return_value=resp) as post:
            result = self.sub.send(title='Assigned', body='PSA-1', url='/psa/t/PSA-1/')
        self.assertTrue(result['success'])
        args, kwargs = post.call_args
        self.assertEqual(args[0], FCM)
        self.assertEqual(kwargs['timeout'], (3.05, 6))
        self.assertFalse(kwargs['allow_redirects'])
        self.assertTrue(kwargs['stream'])
        resp.close.assert_called_once_with()
        self.assertTrue(kwargs['headers']['Authorization'].startswith('vapid t='))
        self.assertEqual(kwargs['headers']['Content-Encoding'], 'aes128gcm')
        payload = json.loads(_decrypt(kwargs['data'], self.ua_key, self.auth))
        self.assertEqual(payload['title'], 'Assigned')
        self.assertEqual(payload['url'], '/psa/t/PSA-1/')
        self.sub.refresh_from_db()
        self.assertIsNotNone(self.sub.last_delivery_at)

    def test_gone_subscription_deactivated(self):
        with mock.patch('requests.Session.post', return_value=mock.Mock(status_code=410)):
            result = self.sub.send(title='x')
        self.assertFalse(result['success'])
        self.sub.refresh_from_db()
        self.assertFalse(self.sub.is_active)

    def test_network_error_recorded(self):
        import requests
        with mock.patch('requests.Session.post', side_effect=requests.ConnectTimeout('slow')):
            result = self.sub.send(title='x')
        self.assertFalse(result['success'])
        self.sub.refresh_from_db()
        self.assertIn('unreachable', self.sub.last_error)
        self.assertTrue(self.sub.is_active)

    @override_settings(DELIVERY_OUTBOX_ASYNC=False)
    def test_notify_user_runs_after_commit_and_respects_preference(self):
        # 59.19: stored in the outbox with the change, sent after commit.
        from core.models import DeliveryOutbox
        from psa import webpush
        with mock.patch('requests.Session.post', return_value=mock.Mock(status_code=201)) as post:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(webpush.notify_user(self.user, 'Hi', url='/x/'), 1)
                self.assertEqual(post.call_count, 0)  # nothing before commit
            self.assertEqual(post.call_count, 1)
        row = DeliveryOutbox.objects.get()
        self.assertEqual((row.kind, row.status), ('webpush', 'delivered'))
        self.assertEqual(post.call_args.kwargs['headers']['Topic'], row.event_id.hex)
        FieldModePreference.objects.create(user=self.user, push_assignments=False)
        self.assertEqual(webpush.notify_user(self.user, 'Hi'), 0)
        self.assertEqual(webpush.notify_user(self.user, 'Hi', force=True), 1)


class _FieldBase(TestCase):

    def setUp(self):
        _enable_psa_global()
        _setup_seed()
        self.org = Organization.objects.create(name='Acme', slug='acme-fm')
        self.other_org = Organization.objects.create(name='Other', slug='other-fm')
        _enable_psa_for(self.org)
        _enable_psa_for(self.other_org)
        self.tech = _make_msp_tech(User.objects.create_user('fieldtech', 'ft@x.com', 'pw'))
        # A technician working in the MSP's own organization (write role), as
        # in the other PSA view tests.
        Membership.objects.update_or_create(user=self.tech, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        self.client = Client()
        self.client.force_login(self.tech)
        s = self.client.session
        s['current_organization_id'] = self.org.id
        s.save()
        self.ticket = self._ticket(self.org, 'Onsite fix')
        self.ticket2 = self._ticket(self.org, 'Second site')

    def _ticket(self, org, subject):
        return Ticket.objects.create(
            organization=org, subject=subject, queue=Queue.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            assigned_to=getattr(self, 'tech', None))

    def _consent(self, on=True):
        FieldModePreference.objects.update_or_create(user=self.tech, defaults={'location_consent': on})

    def _url(self, ticket, what):
        return f'/psa/t/{ticket.ticket_number}/visit/{what}/'

    def _customer(self):
        u = User.objects.create_user('custfm', 'c@x.com', 'pw')
        Membership.objects.update_or_create(user=u, organization=self.org,
                                            defaults={'role': Role.OWNER, 'is_active': True})
        c = Client()
        c.force_login(u)
        return c


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SiteVisitViewTests(_FieldBase):

    def test_check_in_and_out(self):
        r = self.client.post(self._url(self.ticket, 'check-in'), HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 200)
        v = SiteVisit.objects.get(ticket=self.ticket)
        self.assertTrue(v.is_open)
        self.assertEqual(v.technician, self.tech)
        SiteVisit.objects.filter(pk=v.pk).update(checked_in_at=timezone.now() - timedelta(minutes=30))
        r = self.client.post(self._url(self.ticket, 'check-out'), {'notes': 'done'})
        self.assertEqual(r.status_code, 302)
        v.refresh_from_db()
        self.assertFalse(v.is_open)
        self.assertGreaterEqual(v.duration_minutes, 29)
        self.assertIn('done', v.notes)

    def test_only_one_open_visit(self):
        self.client.post(self._url(self.ticket, 'check-in'))
        r = self.client.post(self._url(self.ticket2, 'check-in'), HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 409)
        self.assertEqual(SiteVisit.objects.filter(technician=self.tech).count(), 1)
        r = self.client.post(self._url(self.ticket2, 'check-out'), HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 409)

    def test_location_ignored_without_consent(self):
        self.client.post(self._url(self.ticket, 'check-in'), {'lat': '42.36', 'lng': '-71.05', 'accuracy': '12'})
        v = SiteVisit.objects.get(ticket=self.ticket)
        self.assertIsNone(v.arrival_lat)

    def test_location_stored_with_accuracy_when_consented(self):
        self._consent()
        self.client.post(self._url(self.ticket, 'check-in'), {'lat': '42.36', 'lng': '-71.05', 'accuracy': '12.4'})
        v = SiteVisit.objects.get(ticket=self.ticket)
        self.assertEqual(v.arrival_lat, Decimal('42.3600000'))
        self.assertEqual(v.arrival_accuracy_m, 12)
        self.client.post(self._url(self.ticket, 'check-out'), {'lat': '91', 'lng': '0'})
        v.refresh_from_db()
        self.assertIsNone(v.departure_lat)          # implausible fix rejected

    def test_panel_on_ticket_page(self):
        r = self.client.get(f'/psa/t/{self.ticket.ticket_number}/')
        self.assertContains(r, 'I have arrived')
        self.assertContains(r, 'Location sharing is off')

    def test_customer_user_forbidden(self):
        c = self._customer()
        r = c.post(self._url(self.ticket, 'check-in'))
        self.assertIn(r.status_code, (403, 404))
        self.assertFalse(SiteVisit.objects.exists())
        self.assertIn(c.get('/psa/field/').status_code, (403, 404))

    def test_out_of_scope_customer_404(self):
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.other_org])
        r = self.client.post(self._url(self.ticket, 'check-in'))
        self.assertEqual(r.status_code, 404)
        self.assertFalse(SiteVisit.objects.exists())


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class OfflineReplayTests(_FieldBase):

    def test_replayed_check_in_is_idempotent_and_backdated(self):
        when = timezone.now() - timedelta(hours=2)
        data = {'client_id': 'abcdef0123456789', 'occurred_at': when.isoformat()}
        self.client.post(self._url(self.ticket, 'check-in'), data)
        r = self.client.post(self._url(self.ticket, 'check-in'), data, HTTP_ACCEPT='application/json')
        self.assertTrue(r.json()['replayed'])
        v = SiteVisit.objects.get()
        self.assertLess(abs((v.checked_in_at - when).total_seconds()), 1)
        self.assertEqual(FieldSyncReceipt.objects.filter(user=self.tech).count(), 1)

    def test_future_or_ancient_times_ignored(self):
        for when in (timezone.now() + timedelta(hours=1), timezone.now() - timedelta(days=5)):
            SiteVisit.objects.all().delete()
            self.client.post(self._url(self.ticket, 'check-in'), {'occurred_at': when.isoformat()})
            v = SiteVisit.objects.get()
            self.assertLess(abs((v.checked_in_at - timezone.now()).total_seconds()), 60)

    def test_check_out_never_before_check_in(self):
        self.client.post(self._url(self.ticket, 'check-in'))
        self.client.post(self._url(self.ticket, 'check-out'),
                         {'occurred_at': (timezone.now() - timedelta(hours=3)).isoformat()})
        v = SiteVisit.objects.get()
        self.assertGreaterEqual(v.checked_out_at, v.checked_in_at)
        self.assertEqual(v.duration_minutes, 0)

    def test_timer_start_stop_offline_and_gps(self):
        self._consent()
        start = timezone.now() - timedelta(minutes=50)
        url = f'/psa/t/{self.ticket.ticket_number}/timer/'
        data = {'client_id': 'timerstart000001', 'occurred_at': start.isoformat(),
                'lat': '40.0', 'lng': '-75.0', 'accuracy': '8'}
        self.client.post(url + 'start/', data)
        self.client.post(url + 'start/', data, HTTP_ACCEPT='application/json')   # replay
        self.assertEqual(TicketTimeEntry.objects.filter(ticket=self.ticket).count(), 1)
        self.client.post(url + 'stop/', {'client_id': 'timerstop0000001', 'lat': '40.01', 'lng': '-75.0',
                                         'accuracy': '20',
                                         'occurred_at': (start + timedelta(minutes=45)).isoformat()})
        e = TicketTimeEntry.objects.get(ticket=self.ticket)
        self.assertEqual(e.duration_minutes, 45)
        self.assertEqual(e.start_accuracy_m, 8)
        self.assertEqual(e.end_lat, Decimal('40.0100000'))
        self.assertEqual(e.end_accuracy_m, 20)

    def test_timer_without_consent_has_no_location(self):
        url = f'/psa/t/{self.ticket.ticket_number}/timer/'
        self.client.post(url + 'start/', {'lat': '40', 'lng': '-75'})
        self.assertIsNone(TicketTimeEntry.objects.get(ticket=self.ticket).start_lat)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class FieldHomeTests(_FieldBase):

    def test_home_renders_and_shows_my_locations(self):
        self._consent()
        self.client.post(self._url(self.ticket, 'check-in'), {'lat': '42.1', 'lng': '-71.2', 'accuracy': '5'})
        r = self.client.get('/psa/field/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Share my location')
        self.assertContains(r, '42.10000, -71.20000 ±5 m')
        self.assertContains(r, 'Offline queue')

    def test_home_allows_location_for_this_origin_only(self):
        # The site-wide Permissions-Policy blocks geolocation; Field Mode's
        # "Share my location" needs it on this page.
        r = self.client.get('/psa/field/')
        self.assertIn('geolocation=(self)', r['Permissions-Policy'])
        self.assertIn('camera=()', r['Permissions-Policy'])

    def test_consent_toggle_and_clear(self):
        self.client.post('/psa/field/preferences/', {'location_consent': '1', 'push_assignments': '1'})
        pref = FieldModePreference.objects.get(user=self.tech)
        self.assertTrue(pref.location_consent)
        self.assertIsNotNone(pref.location_consent_changed_at)
        self.client.post(self._url(self.ticket, 'check-in'), {'lat': '42.1', 'lng': '-71.2'})
        self.client.post('/psa/field/preferences/', {})
        pref.refresh_from_db()
        self.assertFalse(pref.location_consent)
        self.assertFalse(pref.push_assignments)
        self.client.post('/psa/field/preferences/', {'action': 'clear_locations'})
        self.assertIsNone(SiteVisit.objects.get().arrival_lat)

    def test_onsite_now_scoped(self):
        SiteVisit.objects.create(organization=self.org, ticket=self.ticket, technician=self.tech)
        other = self._ticket(self.other_org, 'Elsewhere')
        SiteVisit.objects.create(organization=self.other_org, ticket=other, technician=self.tech)
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.org])
        r = self.client.get('/psa/field/onsite/')
        self.assertContains(r, self.ticket.ticket_number)
        self.assertNotContains(r, other.ticket_number)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class MileageTests(_FieldBase):

    def test_auto_trip_between_visits(self):
        self._consent()
        self.client.post(self._url(self.ticket, 'check-in'), {'lat': '42.3601', 'lng': '-71.0589', 'accuracy': '10'})
        self.client.post(self._url(self.ticket, 'check-out'), {'lat': '42.3601', 'lng': '-71.0589', 'accuracy': '10'})
        r = self.client.post(self._url(self.ticket2, 'check-in'),
                             {'lat': '42.4430', 'lng': '-71.2290', 'accuracy': '10'}, HTTP_ACCEPT='application/json')
        log = MileageLog.objects.get()
        self.assertTrue(log.is_auto)
        self.assertEqual(log.ticket, self.ticket2)
        self.assertEqual(log.computed_miles, log.miles)
        self.assertGreater(log.miles, Decimal('9'))
        self.assertLess(log.miles, Decimal('12'))
        self.assertEqual(r.json()['trip_miles'], str(log.miles))

    def test_no_auto_trip_without_location_or_with_poor_fix(self):
        self.client.post(self._url(self.ticket, 'check-in'))
        self.client.post(self._url(self.ticket, 'check-out'))
        self.client.post(self._url(self.ticket2, 'check-in'))
        self.assertFalse(MileageLog.objects.exists())
        self._consent()
        SiteVisit.objects.all().delete()
        self.client.post(self._url(self.ticket, 'check-in'))
        self.client.post(self._url(self.ticket, 'check-out'), {'lat': '42.36', 'lng': '-71.05', 'accuracy': '5000'})
        self.client.post(self._url(self.ticket2, 'check-in'), {'lat': '42.44', 'lng': '-71.22', 'accuracy': '10'})
        self.assertFalse(MileageLog.objects.exists())

    def test_manual_trip_edit_delete(self):
        r = self.client.post('/psa/field/mileage/add/', {'miles': '12.5', 'ticket_number': self.ticket.ticket_number,
                                                          'trip_date': timezone.localdate().isoformat()})
        self.assertEqual(r.status_code, 302)
        log = MileageLog.objects.get()
        self.assertFalse(log.is_auto)
        self.assertEqual(log.organization, self.org)
        self.client.post(f'/psa/field/mileage/{log.pk}/edit/', {'miles': '14'})
        log.refresh_from_db()
        self.assertEqual(log.miles, Decimal('14.00'))
        self.client.post(f'/psa/field/mileage/{log.pk}/edit/', {'action': 'delete'})
        self.assertFalse(MileageLog.objects.exists())

    def test_manual_trip_validation_and_scope(self):
        self.client.post('/psa/field/mileage/add/', {'miles': '0'})
        self.client.post('/psa/field/mileage/add/', {'miles': '5'})            # no customer / ticket
        p = self.tech.profile
        p.client_scope = 'selected'
        p.save()
        p.scope_organizations.set([self.org])
        self.client.post('/psa/field/mileage/add/', {'miles': '5', 'organization': str(self.other_org.pk)})
        self.assertFalse(MileageLog.objects.exists())
        self.client.post('/psa/field/mileage/add/', {'miles': '5', 'organization': str(self.org.pk)})
        self.assertEqual(MileageLog.objects.count(), 1)

    def test_cannot_edit_someone_elses_trip(self):
        other = _make_msp_tech(User.objects.create_user('tech2fm', 't2@x.com', 'pw'))
        log = MileageLog.objects.create(organization=self.org, technician=other, trip_date=timezone.localdate(),
                                        miles=Decimal('3'))
        r = self.client.post(f'/psa/field/mileage/{log.pk}/edit/', {'action': 'delete'})
        self.assertEqual(r.status_code, 404)
        self.assertTrue(MileageLog.objects.filter(pk=log.pk).exists())

    def test_report_own_and_team(self):
        other = _make_msp_tech(User.objects.create_user('tech3fm', 't3@x.com', 'pw'))
        today = timezone.localdate()
        MileageLog.objects.create(organization=self.org, technician=self.tech, trip_date=today, miles=Decimal('10'))
        MileageLog.objects.create(organization=self.org, technician=other, trip_date=today, miles=Decimal('7'))
        r = self.client.get('/psa/field/mileage/report/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['totals']['miles'], Decimal('10'))
        with mock.patch('psa.field_mode._may_review_team', return_value=True):
            r = self.client.get('/psa/field/mileage/report/?scope=team')
        self.assertEqual(r.context['totals']['miles'], Decimal('17'))
        r = self.client.get('/psa/field/mileage/report/?format=csv')
        self.assertEqual(r['Content-Type'], 'text/csv')
        self.assertIn('10', b''.join(r.streaming_content).decode())   # streamed (153.86)

    def test_report_team_requires_permission(self):
        other = _make_msp_tech(User.objects.create_user('tech4fm', 't4@x.com', 'pw'))
        MileageLog.objects.create(organization=self.org, technician=other, trip_date=timezone.localdate(),
                                  miles=Decimal('7'))
        with mock.patch('psa.field_mode._may_review_team', return_value=False):
            r = self.client.get('/psa/field/mileage/report/?scope=team')
        self.assertFalse(r.context['team'])
        self.assertIsNone(r.context['totals']['miles'])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PushEndpointTests(_FieldBase):

    def _sub(self, endpoint=FCM):
        _k, p256dh, auth = _ua_keys()
        return self.client.post('/psa/field/push/subscribe/', json.dumps(
            {'endpoint': endpoint, 'keys': {'p256dh': p256dh, 'auth': auth}}), content_type='application/json')

    def test_key_and_subscribe(self):
        r = self.client.get('/psa/field/push/key/')
        self.assertTrue(r.json()['ok'])
        self.assertEqual(self._sub().status_code, 200)
        self.assertEqual(WebPushSubscription.objects.filter(user=self.tech, is_active=True).count(), 1)
        self._sub()   # same endpoint again updates in place
        self.assertEqual(WebPushSubscription.objects.filter(user=self.tech).count(), 1)

    def test_internal_endpoint_refused(self):
        self.assertEqual(self._sub('https://127.0.0.1/push').status_code, 400)
        self.assertEqual(self._sub('http://fcm.googleapis.com/x').status_code, 400)
        self.assertFalse(WebPushSubscription.objects.exists())

    def test_bad_keys_refused(self):
        r = self.client.post('/psa/field/push/subscribe/', json.dumps(
            {'endpoint': FCM, 'keys': {'p256dh': 'pub', 'auth': 'auth'}}), content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_unsubscribe_and_test_button(self):
        self._sub()
        with mock.patch('psa.webpush.notify_user', return_value=1) as notify:
            r = self.client.post('/psa/field/push/test/')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(notify.call_args.kwargs['force'])
        sub = WebPushSubscription.objects.get()
        self.client.post('/psa/field/push/unsubscribe/', {'id': str(sub.pk)})
        self.assertFalse(WebPushSubscription.objects.exists())

    def test_customer_user_forbidden(self):
        c = self._customer()
        self.assertIn(c.get('/psa/field/push/key/').status_code, (403, 404))
        r = c.post('/psa/field/push/subscribe/', json.dumps({'endpoint': FCM}), content_type='application/json')
        self.assertIn(r.status_code, (403, 404))

    def test_assignment_queues_push(self):
        from psa.notifications import notify_tech_assigned
        self._sub()
        boss = User.objects.create_user('bossfm', 'b@x.com', 'pw')
        with mock.patch('psa.webpush.notify_user', return_value=1) as notify:
            out = notify_tech_assigned(self.ticket, by_user=boss)
        self.assertEqual(out['push'], 'queued 1')
        self.assertIn(self.ticket.ticket_number, notify.call_args.args[1])
        self.assertEqual(notify.call_args.kwargs['url'], f'/psa/t/{self.ticket.ticket_number}/')
