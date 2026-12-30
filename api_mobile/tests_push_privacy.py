"""What a push may carry, and that a signed-out phone gets none."""
import uuid
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import Membership, Role
from api_mobile.models import MobileAuthToken
from core.models import Organization
from field_ops.models import MobileDevice
from psa.models import Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType


@override_settings(SECURE_SSL_REDIRECT=False)
class PushPrivacyTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Push Org', slug='push-org')
        self.tech = User.objects.create_user('push-tech', password='x')
        self.other = User.objects.create_user('push-other', password='x')
        for user in (self.tech, self.other):
            Membership.objects.create(user=user, organization=self.org, role=Role.OWNER, is_active=True)

    def test_the_text_of_an_internal_note_is_not_pushed(self):
        ticket = Ticket.objects.create(
            organization=self.org, subject='Printer', assigned_to=self.tech,
            status=TicketStatus.objects.create(name='New', slug='new', sort_order=1),
            priority=TicketPriority.objects.create(code='P3', name='Normal'),
            ticket_type=TicketType.objects.create(name='Incident', slug='incident'),
            queue=Queue.objects.create(name='Default', slug='default'))
        with patch('api_mobile.signals._dispatch_push') as push:
            TicketComment.objects.create(ticket=ticket, author=self.other, body='NOTE-MARK', is_internal=True)
            TicketComment.objects.create(ticket=ticket, author=self.other, body='REPLY-MARK', is_internal=False)
        note, reply = [c.kwargs['body'] for c in push.call_args_list]
        self.assertNotIn('NOTE-MARK', str(push.call_args_list))
        self.assertIn('internal note', note)
        self.assertIn('REPLY-MARK', reply)

    def client_for(self, token):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        return client

    def test_signing_out_stops_the_pushes_of_that_phone_only(self):
        phones = {}
        for name in ('a', 'b'):
            raw, _token = MobileAuthToken.issue(self.tech)
            client = self.client_for(raw)
            phones[name] = client, str(uuid.uuid4())
            done = client.post('/api/mobile/v1/notifications/register/',
                               {'token': f'ExponentPushToken[{name}]', 'device_id': phones[name][1]}, format='json')
            self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual(phones['a'][0].post('/api/mobile/v1/auth/logout/').status_code, 200)
        rows = {str(d.device_id): (d.revoked, d.expo_push_token) for d in MobileDevice.objects.filter(user=self.tech)}
        self.assertEqual(rows[phones['a'][1]], (True, ''))
        self.assertEqual(rows[phones['b'][1]], (False, 'ExponentPushToken[b]'))
