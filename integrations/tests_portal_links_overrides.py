"""152.50: a management portal override for e-mail intake mailboxes and
connected applications (psa.EmailIngestionConfig / connect.Connection
.management_portal_url), with the same validation, resolution order and
audited editor as the other connection types (integrations.portal_links)."""
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from audit.models import AuditLog
from integrations import portal_links
from integrations.tests_status_strip import Base, global_client
from psa.tests._base import TEST_MIDDLEWARE

PW = 'imap-Secret-4242'


def mailbox(org, **kw):
    from psa.models import EmailIngestionConfig, Queue, TicketPriority, TicketType
    base = dict(organization=org, name='Support box', source='imap', imap_host='imap.example.test',
                username='support', default_queue=Queue.objects.first(),
                default_priority=TicketPriority.objects.first(), default_type=TicketType.objects.first())
    base.update(kw)
    box = EmailIngestionConfig(**base)
    box.set_password(PW)
    box.save()
    return box


def peer(**kw):
    from connect.models import Connection
    base = dict(direction=Connection.OUTBOUND, state=Connection.ACTIVE, remote_app_type='rem0te',
                remote_installation_id='inst-152-50', remote_display_name='Remote peer',
                base_url='https://peer.example.test/connect/')
    base.update(kw)
    return Connection.objects.create(**base)


class PortalOverrideResolutionTests(Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        call_command('psa_seed_defaults', verbosity=0)

    def test_mailbox_default_then_override(self):
        graph = mailbox(self.a, source='graph', graph_mailbox='support@x.test')
        self.assertEqual(portal_links.resolve('email', graph)['url'], 'https://admin.exchange.microsoft.com/')
        imap = mailbox(self.a, name='IMAP box')
        self.assertEqual(portal_links.resolve('email', imap)['url'], '')
        imap.management_portal_url = 'https://mail.example.test/admin'
        self.assertEqual(portal_links.resolve('email', imap),
                         {'url': 'https://mail.example.test/admin', 'kind': 'custom', 'label': 'Management portal'})

    def test_mailbox_override_never_carries_its_password(self):
        imap = mailbox(self.a, name='Leaky box')
        imap.management_portal_url = f'https://mail.example.test/{PW}'
        self.assertEqual(portal_links.resolve('email', imap)['url'], '')
        self.assertIn(PW, portal_links._secrets_of(imap))

    def test_connected_application_instance_then_override(self):
        conn = peer()
        self.assertEqual(portal_links.resolve('connect', conn)['url'], 'https://peer.example.test/')
        conn.management_portal_url = 'https://admin.peer.example.test/'
        self.assertEqual(portal_links.resolve('connect', conn)['kind'], 'custom')
        conn.management_portal_url = 'http://admin.peer.example.test/'    # public host, plain http
        self.assertEqual(portal_links.resolve('connect', conn)['kind'], 'instance')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False, AGIT8OR_CONNECT_ENABLED=True)
class PortalOverrideEditorTests(Base):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        call_command('psa_seed_defaults', verbosity=0)

    def test_mailbox_editor_permissions_validation_and_audit(self):
        box = mailbox(self.a)
        url = reverse('integrations:portal_link_edit', args=['email', box.pk])
        self.assertEqual(global_client(self.viewer).get(url).status_code, 403)
        self.assertEqual(global_client(self.viewer).post(
            url, {'management_portal_url': 'https://x.example.test/'}).status_code, 403)
        c = global_client(self.admin)
        self.assertEqual(c.get(url).status_code, 200)
        r = c.post(url, {'management_portal_url': f'https://mail.example.test/?token={PW}'})
        self.assertEqual(r.status_code, 200)
        box.refresh_from_db()
        self.assertEqual(box.management_portal_url, '')
        r = c.post(url, {'management_portal_url': 'https://mail.example.test/admin'})
        self.assertEqual(r.status_code, 302)
        box.refresh_from_db()
        self.assertEqual(box.management_portal_url, 'https://mail.example.test/admin')
        self.assertTrue(AuditLog.objects.filter(user=self.admin).exists())

    def test_connected_application_editor_needs_manage_app_connections(self):
        conn = peer()
        url = reverse('integrations:portal_link_edit', args=['connect', conn.pk])
        self.assertIn(str(conn.pk), url)
        self.assertIn(global_client(self.admin).get(url).status_code, (403, 404))
        c = global_client(self.superuser)
        self.assertEqual(c.get(url).status_code, 200)
        r = c.post(url, {'management_portal_url': 'https://admin.peer.example.test/'})
        self.assertEqual(r.status_code, 302)
        conn.refresh_from_db()
        self.assertEqual(conn.management_portal_url, 'https://admin.peer.example.test/')

    @override_settings(AGIT8OR_CONNECT_ENABLED=False)
    def test_no_connected_application_editor_when_connect_is_off(self):
        url = reverse('integrations:portal_link_edit', args=['connect', peer().pk])
        self.assertEqual(global_client(self.superuser).get(url).status_code, 404)

    def test_unknown_or_unreachable_is_404(self):
        c = global_client(self.superuser)
        self.assertEqual(c.get(reverse('integrations:portal_link_edit',
                                       args=['connect', '00000000-0000-0000-0000-000000000000'])).status_code, 404)
        self.assertEqual(c.get(reverse('integrations:portal_link_edit', args=['email', 999999])).status_code, 404)

    def test_settings_pages_show_the_portal_link_card(self):
        c = global_client(self.superuser)
        box = mailbox(self.a)
        r = c.get(reverse('psa:email_config_edit', args=[box.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-testid="portal-link-card"')
        self.assertContains(r, reverse('integrations:portal_link_edit', args=['email', box.pk]))
        conn = peer()
        r = c.get(reverse('connect:detail', args=[conn.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, reverse('integrations:portal_link_edit', args=['connect', conn.pk]))
