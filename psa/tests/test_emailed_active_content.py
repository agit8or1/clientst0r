"""GHSA-v2wj-rvw3-4r93: an SVG or HTML file e-mailed to the support mailbox
must never run script on the application's origin. Follows the reported path:
inbound e-mail, stored attachment, request for its /media/ URL."""
import re
import tempfile
from email.message import EmailMessage
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings

from core.models import Organization
from psa.management.commands.psa_poll_email import _ingest_attachments
from psa.models import Queue, Ticket, TicketAttachment, TicketPriority, TicketStatus, TicketType
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(document.domain)</script></svg>'
HTML = b'<html><script>alert(document.domain)</script></html>'


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, MEDIA_ROOT=tempfile.mkdtemp())
class EmailedActiveContentTests(TestCase):
    def setUp(self):
        _setup_seed()
        self.staff = User.objects.create_superuser('ghsa_admin', 'g@x.test', 'pw')
        self.ticket = Ticket.objects.create(
            organization=Organization.objects.create(name='GhsaCo', slug='ghsa-co'),
            subject='Mail', queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(), ticket_type=TicketType.objects.first(),
            status=TicketStatus.objects.filter(slug='new').first())

    def ingest(self, name, data, maintype, subtype):
        msg = EmailMessage()
        msg.set_content('see attached')
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
        _ingest_attachments(msg, ticket=self.ticket, comment=None)
        return TicketAttachment.objects.filter(ticket=self.ticket).first()

    def assert_inert(self, att):
        self.client.force_login(self.staff)
        r = self.client.get(att.file.url)
        b''.join(r.streaming_content)  # read to the end: closes the file
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Disposition'].startswith('attachment'), r['Content-Disposition'])
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')
        self.assertIn('sandbox', r['Content-Security-Policy'])
        self.assertNotIn('allow-scripts', r['Content-Security-Policy'])

    def test_emailed_svg_is_a_sandboxed_download(self):
        att = self.ingest('poc.svg', SVG, 'image', 'svg+xml')
        self.assertIsNotNone(att)
        self.assert_inert(att)

    def test_emailed_svg_needs_a_login(self):
        att = self.ingest('poc.svg', SVG, 'image', 'svg+xml')
        r = self.client.get(att.file.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])

    def test_emailed_html_is_refused_or_inert(self):
        att = self.ingest('poc.html', HTML, 'text', 'html')
        if att is not None:
            self.assert_inert(att)

    def test_html_stored_before_the_fix_is_inert(self):
        from django.core.files.base import ContentFile
        self.assert_inert(TicketAttachment.objects.create(
            ticket=self.ticket, filename='old.html', content_type='text/html',
            size_bytes=len(HTML), file=ContentFile(HTML, name='old.html')))


class NginxMediaTests(SimpleTestCase):
    """The proxy must pass /media/ to Django, never serve the volume itself."""

    def test_no_nginx_config_serves_media(self):
        base = Path(settings.BASE_DIR)
        configs = [p for d in ('docker/nginx', 'deploy') for p in (base / d).rglob('*.conf')
                   if p.name == 'nginx.conf' or 'clientst0r' in p.name]
        self.assertTrue(configs)
        for path in configs:
            # Commented-out examples count too: they are meant to be uncommented.
            self.assertIsNone(
                re.search(r'location\s+[^\n{]*?/media\b[^\n{]*\{|alias\s+/app/media', path.read_text()), str(path))
