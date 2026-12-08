"""Phase 21.7 completion signature pad and 21.10 voice-to-ticket dictation."""
import base64
import io
import json

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from audit.models import AuditLog
from core.models import Organization
from psa.field_views import clean_voice_meta
from psa.models import Queue, Ticket, TicketComment, TicketPriority, TicketSignature, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed


def _png(ink=True, size=(300, 120)):
    from PIL import Image, ImageDraw
    img = Image.new('RGBA', size, (255, 255, 255, 0))
    if ink:
        ImageDraw.Draw(img).line([(10, 60), (280, 70)], fill=(17, 17, 17, 255), width=4)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


class _Base(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Field Co', slug='field-co')
        cls.other = Organization.objects.create(name='Other Field', slug='other-field')
        for o in (cls.org, cls.other):
            _enable_psa_for(o)
        kw = dict(queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
                  ticket_type=TicketType.objects.first(), status=TicketStatus.objects.filter(slug='new').first())
        cls.ticket = Ticket.objects.create(organization=cls.org, subject='Install printer', client_can_view=True, **kw)
        cls.foreign = Ticket.objects.create(organization=cls.other, subject='Not yours', client_can_view=True, **kw)
        cls.tech = _make_msp_tech(User.objects.create_user('field_tech', 't@msp.test', 'pw-field-123'))
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.EDITOR, is_active=True)
        profile = cls.tech.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([cls.org])
        cls.customer = User.objects.create_user('field_cust', 'c@field.test', 'pw-field-123')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.ADMIN, is_active=True)

    def _web(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def _url(self, name, ticket=None):
        return reverse(name, kwargs={'ticket_number': (ticket or self.ticket).ticket_number})


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class CompletionSignatureTests(_Base):

    def _sign(self, user, ticket=None, **over):
        data = {'signed_by_name': 'Pat Manager', 'signed_by_title': 'Office manager',
                'signature_data': _png(), 'lat': '40.7128000', 'lng': '-74.0060000'}
        data.update(over)
        return self._web(user).post(self._url('psa:ticket_signature_capture', ticket), data)

    def test_ticket_page_has_the_pad_and_allows_location_and_microphone(self):
        r = self._web(self.tech).get(self._url('psa:ticket_detail'))
        html = r.content.decode()
        self.assertIn('id="completion-signature"', html)
        self.assertIn('data-signature-pad', html)
        self.assertIn('js/ticket_signature_pad.js', html)
        self.assertIn('geolocation=(self)', r['Permissions-Policy'])
        self.assertIn('microphone=(self)', r['Permissions-Policy'])
        self.assertIn('camera=()', r['Permissions-Policy'])

    def test_customer_does_not_see_the_pad(self):
        html = self._web(self.customer).get(self._url('psa:ticket_detail')).content.decode()
        self.assertNotIn('data-signature-pad', html)
        self.assertNotIn('id="completion-signature"', html)

    def test_signature_is_stored_noted_and_audited(self):
        r = self._sign(self.tech)
        self.assertEqual(r.status_code, 302)
        sig = TicketSignature.objects.get(ticket=self.ticket)
        self.assertEqual(sig.signed_by_name, 'Pat Manager')
        self.assertEqual(sig.captured_by, self.tech)
        self.assertTrue(sig.signature_data.startswith('data:image/png;base64,'))
        self.assertEqual(str(sig.captured_lat), '40.7128000')
        self.assertTrue(TicketComment.objects.filter(ticket=self.ticket, is_internal=True,
                                                     body__contains='Completion signature captured').exists())
        self.assertTrue(AuditLog.objects.filter(object_type='psa.TicketSignature', action='create',
                                                object_id=sig.pk).exists())
        html = self._web(self.tech).get(self._url('psa:ticket_detail')).content.decode()
        self.assertIn('Signed by <strong>Pat Manager</strong>', html)
        self.assertNotIn('data-signature-pad', html)

    def test_blank_or_bad_image_is_refused(self):
        self._sign(self.tech, signature_data=_png(ink=False))
        self._sign(self.tech, signature_data='data:image/jpeg;base64,AAAA')
        self._sign(self.tech, signature_data='')
        self.assertFalse(TicketSignature.objects.exists())

    def test_name_is_required_and_bad_location_dropped(self):
        self._sign(self.tech, signed_by_name='  ')
        self.assertFalse(TicketSignature.objects.exists())
        self._sign(self.tech, lat='999', lng='abc')
        sig = TicketSignature.objects.get(ticket=self.ticket)
        self.assertIsNone(sig.captured_lat)
        self.assertIsNone(sig.captured_lng)

    def test_second_signature_is_refused_until_removed(self):
        self._sign(self.tech)
        self._sign(self.tech, signed_by_name='Someone Else')
        self.assertEqual(TicketSignature.objects.get(ticket=self.ticket).signed_by_name, 'Pat Manager')
        r = self._web(self.tech).post(self._url('psa:ticket_signature_remove'), {'reason': 'wrong person'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(TicketSignature.objects.exists())
        self.assertTrue(AuditLog.objects.filter(object_type='psa.TicketSignature', action='delete').exists())
        self._sign(self.tech, signed_by_name='Someone Else')
        self.assertEqual(TicketSignature.objects.get(ticket=self.ticket).signed_by_name, 'Someone Else')

    def test_customer_user_cannot_sign_or_remove(self):
        self.assertEqual(self._sign(self.customer).status_code, 403)
        self.assertEqual(self._web(self.customer).post(self._url('psa:ticket_signature_remove')).status_code, 403)
        self.assertFalse(TicketSignature.objects.exists())

    def test_out_of_scope_ticket_is_not_found(self):
        self.assertEqual(self._sign(self.tech, ticket=self.foreign).status_code, 404)
        self.assertFalse(TicketSignature.objects.exists())

    def test_get_is_not_allowed(self):
        self.assertEqual(self._web(self.tech).get(self._url('psa:ticket_signature_capture')).status_code, 405)


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class VoiceDictationTests(_Base):

    META = json.dumps({'dictated': True, 'confidence': 0.91, 'language': 'en-US', 'duration_s': 7.25,
                       'segments': 2, 'extra': '<script>'})

    def test_composer_and_new_ticket_offer_dictation(self):
        html = self._web(self.tech).get(self._url('psa:ticket_detail')).content.decode()
        self.assertIn('data-dictate="composerBody"', html)
        self.assertIn('name="voice_meta"', html)
        self.assertIn('js/voice_dictation.js', html)
        r = self._web(self.tech).get(reverse('psa:ticket_create'))
        self.assertIn('data-dictate="ticket-description"', r.content.decode())
        self.assertIn('microphone=(self)', r['Permissions-Policy'])

    def test_dictated_reply_is_stored_as_voice(self):
        self._web(self.tech).post(self._url('psa:ticket_post_comment'),
                                  {'body': 'Replaced the toner and printed a test page', 'is_internal': '1',
                                   'voice_meta': self.META})
        c = TicketComment.objects.get(ticket=self.ticket, body__startswith='Replaced the toner')
        self.assertEqual(c.source, 'voice')
        self.assertEqual(c.voice_meta, {'confidence': 0.91, 'language': 'en-US', 'duration_s': 7.2, 'segments': 2})

    def test_typed_reply_stays_manual(self):
        self._web(self.tech).post(self._url('psa:ticket_post_comment'),
                                  {'body': 'Typed note', 'is_internal': '1', 'voice_meta': ''})
        c = TicketComment.objects.get(ticket=self.ticket, body='Typed note')
        self.assertEqual(c.source, 'manual')
        self.assertEqual(c.voice_meta, {})

    def test_dictated_new_ticket_is_audited_as_voice(self):
        r = self._web(self.tech).post(reverse('psa:ticket_create'), {
            'client': self.org.pk, 'subject': 'Printer jams on tray two',
            'description': 'The printer in reception jams every few pages',
            'queue': Queue.objects.first().pk, 'status': TicketStatus.objects.first().pk,
            'priority': TicketPriority.objects.first().pk, 'ticket_type': TicketType.objects.first().pk,
            'voice_meta': self.META})
        self.assertEqual(r.status_code, 302)
        t = Ticket.objects.get(subject='Printer jams on tray two')
        log = AuditLog.objects.get(object_type='psa.Ticket', object_id=t.pk, action='create')
        self.assertEqual(log.extra_data['voice']['language'], 'en-US')

    def test_customer_dictated_reply_on_out_of_scope_ticket_is_not_found(self):
        r = self._web(self.customer).post(self._url('psa:ticket_post_comment', self.foreign),
                                          {'body': 'hello', 'voice_meta': self.META})
        self.assertEqual(r.status_code, 404)

    def test_meta_cleaning(self):
        self.assertIsNone(clean_voice_meta(''))
        self.assertIsNone(clean_voice_meta('not json'))
        self.assertIsNone(clean_voice_meta('[1, 2]'))
        self.assertIsNone(clean_voice_meta(json.dumps({'confidence': 0.5})))
        self.assertIsNone(clean_voice_meta('{"dictated": true, "x": "' + 'a' * 3000 + '"}'))
        self.assertEqual(clean_voice_meta(json.dumps({'dictated': True, 'confidence': 7, 'language': 'en US;',
                                                      'duration_s': -1})), {})
