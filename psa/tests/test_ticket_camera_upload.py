"""21.2: a photo from the phone's camera attached to the ticket.

The ticket page has a second upload form whose file input asks a phone for the rear camera
(`capture="environment"`, images only); it posts to the same attachment endpoint and rules.
"""
import re

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Membership, Role
from core.models import Organization
from psa.models import Queue, Ticket, TicketAttachment, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed

JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00' + b'\x00' * 64 + b'\xff\xd9'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class TicketCameraUploadTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.org = Organization.objects.create(name='Camera Co', slug='camera-co')
        _enable_psa_for(cls.org)
        cls.ticket = Ticket.objects.create(
            organization=cls.org, subject='Cracked screen at reception', client_can_view=True,
            queue=Queue.objects.first(), priority=TicketPriority.objects.first(),
            ticket_type=TicketType.objects.first(), status=TicketStatus.objects.filter(slug='new').first())
        cls.tech = _make_msp_tech(User.objects.create_user('cam_tech', 't@msp.test', 'pw-cam-123'))
        Membership.objects.create(user=cls.tech, organization=cls.org, role=Role.EDITOR, is_active=True)
        cls.customer = User.objects.create_user('cam_cust', 'c@camera.test', 'pw-cam-123')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.ADMIN, is_active=True)

    def _web(self, user):
        c = Client()
        c.force_login(user)
        s = c.session
        s['current_organization_id'] = self.org.id
        s.save()
        return c

    def _url(self, name):
        return reverse(name, kwargs={'ticket_number': self.ticket.ticket_number})

    def _photo_form(self, html):
        m = re.search(r'<form[^>]*id="attachPhotoForm".*?</form>', html, re.S)
        self.assertIsNotNone(m, 'camera upload form missing')
        return m.group(0)

    def test_ticket_page_offers_the_rear_camera(self):
        form = self._photo_form(self._web(self.tech).get(self._url('psa:ticket_detail')).content.decode())
        self.assertIn(f'action="{self._url("psa:ticket_attach")}"', form)
        self.assertIn('enctype="multipart/form-data"', form)
        self.assertIn('capture="environment"', form)
        self.assertIn('accept="image/jpeg,image/png,image/webp"', form)
        self.assertIn('name="is_internal"', form)

    def test_customer_gets_the_camera_without_the_internal_option(self):
        form = self._photo_form(self._web(self.customer).get(self._url('psa:ticket_detail')).content.decode())
        self.assertIn('capture="environment"', form)
        self.assertNotIn('is_internal', form)

    def test_controls_fit_a_phone_width(self):
        """116.31 acceptance pass (scripts/ux/c360_acceptance.py, 390 px): the
        photo input, the conversation header buttons and the canned-reply row
        ran past the card edge and were cut off by the page's overflow clip."""
        html = self._web(self.tech).get(self._url('psa:ticket_detail')).content.decode()
        self.assertRegex(self._photo_form(html), r'id="attachPhotoInput" class="[^"]*\bmw-100\b')
        header = re.search(r'<div class="card" id="conversation">\s*<div class="([^"]+)"', html).group(1)
        self.assertIn('flex-wrap', header.split())
        self.assertIn('<div class="d-flex flex-wrap align-items-center gap-2">', html)

    def test_photo_is_attached_to_the_ticket(self):
        photo = SimpleUploadedFile('image.jpg', JPEG, content_type='image/jpeg')
        r = self._web(self.tech).post(self._url('psa:ticket_attach'), {'file': photo, 'is_internal': '1'})
        self.assertEqual(r.status_code, 302)
        att = TicketAttachment.objects.get(ticket=self.ticket)
        self.assertEqual((att.filename, att.content_type, att.is_internal), ('image.jpg', 'image/jpeg', True))

    def test_not_offered_on_a_closed_ticket(self):
        closed = TicketStatus.objects.filter(is_terminal=True).first()
        Ticket.objects.filter(pk=self.ticket.pk).update(status=closed)
        html = self._web(self.tech).get(self._url('psa:ticket_detail')).content.decode()
        self.assertNotIn('attachPhotoForm', html)
