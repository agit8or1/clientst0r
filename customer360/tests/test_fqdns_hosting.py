"""116.37 hostnames (FQDNs) and hosting services, part of Domains & DNS.

The DNS check is exercised with the fake resolver of the domain tests
(``FakeDns``) patched in for ``domain_discovery.DnsClient``; page renders run
under ``core.tests.standalone.no_network()`` so any lookup on render fails.
"""
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from core.a11y_lint import check_html, summarize
from core.tests.standalone import no_network
from customer360 import domain_discovery as dd
from customer360 import hostnames as hn
from customer360 import verification as V
from customer360.models import CustomerHostname, HostingService, HostnameObservation
from customer360.tests.test_domains import NAME, DomainBase, FakeDns


class HostingBase(DomainBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from assets.models import Asset, Contact, Service, Vendor
        from customer360.models import (BackupPlan, BusinessApplication, CloudService,
                                        CustomerVendorAccount)
        cls.vendor = Vendor.objects.create(name='HostCo', slug='hostco-c360h', category='other')
        cls.vacct = CustomerVendorAccount.objects.create(organization=cls.org, vendor=cls.vendor,
                                                         account_number='HC-1')
        cls.other_vacct = CustomerVendorAccount.objects.create(organization=cls.other, vendor=cls.vendor)
        cls.asset = Asset.objects.create(organization=cls.org, name='WEB-SRV-1', asset_type='server')
        cls.other_asset = Asset.objects.create(organization=cls.other, name='BRAVO-SRV', asset_type='server')
        cls.cloud = CloudService.objects.create(organization=cls.org, platform='azure', name='Acme Azure')
        cls.other_cloud = CloudService.objects.create(organization=cls.other, platform='aws', name='Bravo AWS')
        cls.app = BusinessApplication.objects.create(
            service=Service.objects.create(organization=cls.org, name='Acme ERP'))
        cls.contact = Contact.objects.create(organization=cls.org, first_name='Dana', last_name='Owner')
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Bo', last_name='Bravo')
        cls.plan = BackupPlan.objects.create(organization=cls.org, name='Website backup')

    def hostname(self, fqdn='www.' + NAME, org=None, **kw):
        org = org or self.org
        h = CustomerHostname(organization=org, fqdn=fqdn, **kw)
        h.domain = hn.matching_domain(org, fqdn)
        h.save()
        return h

    def hosting(self, name='Web hosting', org=None, **kw):
        return HostingService.objects.create(organization=org or self.org, name=name, **kw)


class HostnameCrudTests(HostingBase):

    def test_create_normalises_links_domain_and_audits(self):
        parent = self.make()                                   # acme-c360.com
        shop = self.make(name='shop.' + NAME)                  # a longer registered name wins
        c = self.login(self.editor)
        url = reverse('customer360:hostname_create', args=[self.org.pk])
        r = c.post(url, {'fqdn': 'https://WWW.Shop.acme-c360.com/cart', 'purpose': 'website',
                         'points_to': '203.0.113.10', 'tls_provider': "Let's Encrypt"})
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        h = CustomerHostname.objects.get(organization=self.org)
        self.assertEqual(h.fqdn, 'www.shop.' + NAME)
        self.assertEqual(h.domain, shop)
        self.assertFalse(h.is_internal)
        self.assertEqual(h.created_by, self.editor)
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='customer360.CustomerHostname',
                                                object_id=h.pk).exists())
        r = c.post(url, {'fqdn': 'mail.' + NAME, 'purpose': 'mail'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CustomerHostname.objects.get(fqdn='mail.' + NAME).domain, parent)
        # Not under a registered domain: recorded, not linked.
        c.post(url, {'fqdn': 'portal.vendor-c360.net', 'purpose': 'portal'})
        self.assertIsNone(CustomerHostname.objects.get(fqdn='portal.vendor-c360.net').domain)

    def test_validation_and_internal_names(self):
        c = self.login(self.editor)
        url = reverse('customer360:hostname_create', args=[self.org.pk])
        self.hostname()
        for fqdn in ('WWW.acme-c360.com', '192.0.2.7', '*.acme-c360.com', 'bad host.com', 'x' * 64 + '.com', ''):
            with self.subTest(fqdn=fqdn):
                self.assertEqual(c.post(url, {'fqdn': fqdn, 'purpose': 'website'}).status_code, 200)
        self.assertEqual(CustomerHostname.objects.filter(organization=self.org).count(), 1)
        # An AD name is accepted and marked internal even when the box is not ticked.
        self.assertEqual(c.post(url, {'fqdn': 'dc01.corp.local', 'purpose': 'other'}).status_code, 302)
        self.assertTrue(CustomerHostname.objects.get(fqdn='dc01.corp.local').is_internal)
        # A public-looking name can be marked internal (split DNS).
        c.post(url, {'fqdn': 'intranet.' + NAME, 'purpose': 'portal', 'is_internal': 'on'})
        self.assertTrue(CustomerHostname.objects.get(fqdn='intranet.' + NAME).is_internal)
        # The same name at another customer is fine.
        self.hostname(org=self.other)

    def test_edit_relinks_and_archive(self):
        h = self.hostname(fqdn='app.other-c360.com')
        self.assertIsNone(h.domain)
        d = self.make()
        c = self.login(self.editor)
        r = c.post(reverse('customer360:hostname_edit', args=[h.pk]), {'fqdn': 'app.' + NAME, 'purpose': 'api'})
        self.assertEqual(r.status_code, 302)
        h.refresh_from_db()
        self.assertEqual((h.fqdn, h.domain, h.purpose), ('app.' + NAME, d, 'api'))
        log = AuditLog.objects.get(object_type='customer360.CustomerHostname', object_id=h.pk, action='update')
        self.assertIn('domain_id', log.extra_data['changed_fields'])
        c.post(reverse('customer360:hostname_archive', args=[h.pk]), {'archive': '1'})
        h.refresh_from_db()
        self.assertTrue(h.is_archived)
        html = c.get(reverse('customer360:hostname_list', args=[self.org.pk])).content.decode()
        self.assertNotIn(f'data-hostname="app.{NAME}"', html)
        # Archived records are not edited until restored.
        r = c.get(reverse('customer360:hostname_edit', args=[h.pk]))
        self.assertEqual(r.status_code, 302)

    def test_links_to_asset_hosting_cloud_and_application(self):
        svc = self.hosting()
        foreign_svc = self.hosting(name='Bravo hosting', org=self.other)
        c = self.login(self.editor)
        url = reverse('customer360:hostname_create', args=[self.org.pk])
        base = {'fqdn': 'erp.' + NAME, 'purpose': 'application'}
        for bad in ({'asset': self.other_asset.pk}, {'hosting_service': foreign_svc.pk},
                    {'cloud_service': self.other_cloud.pk}, {'owner_contact': self.other_contact.pk}):
            with self.subTest(bad=bad):
                self.assertEqual(c.post(url, dict(base, **bad)).status_code, 200)
        r = c.post(url, dict(base, asset=self.asset.pk, hosting_service=svc.pk, cloud_service=self.cloud.pk,
                             application=self.app.pk, owner_contact=self.contact.pk))
        self.assertEqual(r.status_code, 302)
        h = CustomerHostname.objects.get(fqdn='erp.' + NAME)
        self.assertEqual((h.asset, h.hosting_service, h.cloud_service, h.application, h.owner_contact),
                         (self.asset, svc, self.cloud, self.app, self.contact))
        html = c.get(reverse('customer360:hostname_detail', args=[h.pk])).content.decode()
        for text in ('WEB-SRV-1', 'Web hosting', 'Acme Azure', 'Acme ERP', 'Dana Owner',
                     reverse('customer360:hosting_detail', args=[svc.pk])):
            self.assertIn(text, html)
        html = c.get(reverse('customer360:hosting_detail', args=[svc.pk])).content.decode()
        self.assertIn('erp.' + NAME, html)

    def test_website_monitor_status_and_certificate_shown(self):
        from monitoring.models import WebsiteMonitor
        h = self.hostname(tls_expires_on=timezone.localdate() + timedelta(days=300))
        WebsiteMonitor.objects.create(organization=self.org, name='Acme www', url=f'https://www.{NAME}/login',
                                      ssl_enabled=True, ssl_expires_at=timezone.now() + timedelta(days=10),
                                      ssl_issuer='Example CA', last_checked_at=timezone.now())
        WebsiteMonitor.objects.create(organization=self.other, name='Bravo copy', url=f'https://www.{NAME}/')
        c = self.login(self.viewer)
        html = c.get(reverse('customer360:hostname_detail', args=[h.pk])).content.decode()
        self.assertIn('Acme www', html)
        self.assertNotIn('Bravo copy', html)
        self.assertIn('data-expiry="soon"', html)       # the monitor's live reading, not the documented date
        self.assertIn('Read by the website monitor', html)
        row = c.get(reverse('customer360:hostname_list', args=[self.org.pk])).content.decode().split(
            f'data-hostname="www.{NAME}"', 1)[1].split('</tr>', 1)[0]
        self.assertIn('Acme www', row)
        self.assertIn('data-expiry="soon"', row)


class HostingServiceTests(HostingBase):

    def test_crud_links_and_audit(self):
        d = self.make()
        c = self.login(self.editor)
        url = reverse('customer360:hosting_create', args=[self.org.pk])
        data = {'name': 'Acme web hosting', 'service_type': 'managed_wordpress', 'vendor_account': self.vacct.pk,
                'plan': 'Business', 'account_id': 'ACC-77', 'control_panel_url': 'https://panel.hostco.test/',
                'server': '203.0.113.20', 'region': 'Frankfurt', 'auto_renew': 'true',
                'renewal_date': (timezone.localdate() + timedelta(days=90)).isoformat(),
                'backup_responsibility': 'provider', 'backup_details': 'Nightly, 30 days',
                'backup_plans': [self.plan.pk], 'domains': [d.pk], 'contacts': [self.contact.pk]}
        for bad in ({'vendor_account': self.other_vacct.pk}, {'control_panel_url': 'javascript:alert(1)'},
                    {'contacts': [self.other_contact.pk]}, {'name': ''}):
            with self.subTest(bad=bad):
                self.assertEqual(c.post(url, dict(data, **bad)).status_code, 200)
        r = c.post(url, data)
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        s = HostingService.objects.get(organization=self.org)
        self.assertEqual((s.vendor_account, s.auto_renew, list(s.domains.all()), list(s.backup_plans.all())),
                         (self.vacct, True, [d], [self.plan]))
        self.assertTrue(AuditLog.objects.filter(action='create', object_type='customer360.HostingService',
                                                object_id=s.pk).exists())
        html = c.get(reverse('customer360:hosting_detail', args=[s.pk])).content.decode()
        for text in ('HostCo', 'Frankfurt', 'Website backup', NAME, 'Dana Owner', 'Managed WordPress'):
            self.assertIn(text, html)
        r = c.post(reverse('customer360:hosting_edit', args=[s.pk]), dict(data, region='Paris', domains=[]))
        self.assertEqual(r.status_code, 302)
        log = AuditLog.objects.get(object_type='customer360.HostingService', object_id=s.pk, action='update')
        self.assertEqual(log.extra_data['changed_fields'], ['domains', 'region'])
        c.post(reverse('customer360:hosting_archive', args=[s.pk]), {'archive': '1'})
        s.refresh_from_db()
        self.assertTrue(s.is_archived)
        c.post(reverse('customer360:hosting_archive', args=[s.pk]), {'archive': '0'})
        s.refresh_from_db()
        self.assertFalse(s.is_archived)

    def test_renewal_badge_windows(self):
        today = timezone.localdate()
        self.hosting('Soon', renewal_date=today + timedelta(days=5))
        self.hosting('Later', renewal_date=today + timedelta(days=400))
        self.hosting('Lapsed', renewal_date=today - timedelta(days=2))
        self.hosting('Unknown')
        c = self.login(self.viewer)
        html = c.get(reverse('customer360:hosting_list', args=[self.org.pk])).content.decode()
        for s in HostingService.objects.filter(organization=self.org):
            row = html.split(f'data-hosting="{s.pk}"', 1)[1].split('</tr>', 1)[0]
            want = {'Soon': 'soon', 'Later': 'ok', 'Lapsed': 'expired', 'Unknown': 'unknown'}[s.name]
            self.assertIn(f'data-expiry="{want}"', row, s.name)
        # The window is the domain expiry warning window, as on the domain list.
        badge = hn.renewal_badge(HostingService.objects.get(name='Soon'), 3)
        self.assertEqual(badge['state'], 'ok')
        # The section panel counts due and overdue renewals.
        from customer360.domains_section import section_context
        req = RequestFactory().get('/')
        req.user = self.editor
        req.is_staff_user = True
        ctx = section_context(req, self.org)['c360_domains']
        self.assertEqual((ctx['hosting_count'], ctx['hosting_expiring']), (4, 2))

    def test_vault_reference_never_rendered(self):
        from vault.models import Password
        mine = Password.objects.create(organization=self.org, title='Hosting admin', username='admin-user-qz',
                                       encrypted_password='SECRETVALUEQZ')
        theirs = Password.objects.create(organization=self.other, title='Bravo hosting admin', username='b',
                                         encrypted_password='x')
        c = self.login(self.su)
        url = reverse('customer360:hosting_create', args=[self.org.pk])
        base = {'name': 'Web', 'service_type': 'shared', 'backup_responsibility': 'unknown'}
        r = c.post(url, dict(base, credential=theirs.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Bravo hosting admin', r.content.decode())
        self.assertEqual(c.post(url, dict(base, credential=mine.pk)).status_code, 302)
        s = HostingService.objects.get(organization=self.org)
        for path in (reverse('customer360:hosting_detail', args=[s.pk]),
                     reverse('customer360:hosting_edit', args=[s.pk]),
                     reverse('customer360:hosting_list', args=[self.org.pk])):
            html = c.get(path).content.decode()
            self.assertNotIn('admin-user-qz', html)
            self.assertNotIn('SECRETVALUEQZ', html)
        html = c.get(reverse('customer360:hosting_detail', args=[s.pk])).content.decode()
        self.assertIn(reverse('vault:password_detail', args=[mine.pk]), html)


class HostingRenewalTests(HostingBase):
    """A hosting renewal reaches the Expirations page and the expiry e-mails
    through one monitoring.Expiration row kept by hostnames.sync_renewal."""

    def post(self, c, url, **extra):
        data = {'name': 'Acme web hosting', 'service_type': 'shared', 'vendor_account': self.vacct.pk,
                'backup_responsibility': 'provider',
                'renewal_date': (timezone.localdate() + timedelta(days=10)).isoformat(),
                'renewal_notice_days': '14'}
        data.update(extra)
        return c.post(url, data)

    def test_save_edit_archive_keep_one_expiration_row(self):
        from monitoring.models import Expiration
        c = self.login(self.editor)
        r = self.post(c, reverse('customer360:hosting_create', args=[self.org.pk]))
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        s = HostingService.objects.get(organization=self.org)
        e = Expiration.objects.get()
        self.assertEqual((s.expiration, e.organization, e.expiration_type, e.warning_days),
                         (e, self.org, 'contract', 14))
        self.assertEqual(e.name, 'Acme web hosting hosting renewal (HostCo)')
        self.assertEqual(timezone.localtime(e.expires_at).date(), timezone.localdate() + timedelta(days=10))
        self.assertIn('E-mailed 14 days before renewal.',
                      c.get(reverse('customer360:hosting_detail', args=[s.pk])).content.decode())

        edit = reverse('customer360:hosting_edit', args=[s.pk])
        later = timezone.localdate() + timedelta(days=60)
        self.post(c, edit, renewal_date=later.isoformat(), renewal_notice_days='')
        e.refresh_from_db()
        self.assertEqual((Expiration.objects.count(), e.warning_days), (1, 30))   # empty warning: 30 days
        self.assertEqual(timezone.localtime(e.expires_at).date(), later)

        c.post(reverse('customer360:hosting_archive', args=[s.pk]), {'archive': '1'})
        self.assertEqual(Expiration.objects.count(), 0)
        c.post(reverse('customer360:hosting_archive', args=[s.pk]), {'archive': '0'})
        self.assertEqual(Expiration.objects.count(), 1)
        self.post(c, edit, renewal_date='')
        self.assertEqual(Expiration.objects.count(), 0)
        s.refresh_from_db()
        self.assertIsNone(s.expiration_id)

    def test_expiry_email_sent_once_inside_the_warning_window(self):
        from core.models import SystemSetting
        from monitoring import expiry_notifications as en
        today = timezone.localdate()
        soon = self.hosting('Soon', renewal_date=today + timedelta(days=5), renewal_notice_days=10)
        hn.sync_renewal(soon)
        hn.sync_renewal(self.hosting('Later', renewal_date=today + timedelta(days=20), renewal_notice_days=10))
        hn.sync_renewal(self.hosting('Undated'))
        settings = SystemSetting.get_settings()
        due = en.collect_hosting_renewal_due(settings)
        self.assertEqual([d.label for d in due], ['Soon hosting renewal'])
        self.assertEqual(due[0].path, f'/customers/360/hosting/{soon.pk}/')
        self.assertEqual(en.collect_vendor_contract_due(settings), [])   # not also sent as a vendor contract
        with mock.patch.object(en, 'get_smtp_connection', return_value=object()), \
                mock.patch.object(en, 'notification_recipients', return_value=['ops@x.test']), \
                mock.patch.object(en, 'send_to_recipients', return_value=1) as send:
            first = en.check_hosting_renewals(settings)
            second = en.check_hosting_renewals(settings)
        self.assertEqual(first['notified'], 1)
        self.assertEqual((second['notified'], second['skipped']), (0, 1))
        self.assertEqual(send.call_count, 1)

    def test_scheduler_task_runs_the_hosting_check(self):
        from io import StringIO
        from core.management.commands.run_scheduler import Command
        cmd = Command(stdout=StringIO())
        with mock.patch('monitoring.expiry_notifications.check_hosting_renewals',
                        return_value={'due': 0, 'notified': 0, 'skipped': 0}) as check:
            cmd.run_domain_expiry_check()
        self.assertEqual(check.call_count, 1)
        self.assertIn('Hosting renewals', cmd.stdout.getvalue())


class AccessTests(HostingBase):

    def urls(self, h, s, org):
        return {
            'get': [reverse('customer360:hostname_list', args=[org.pk]),
                    reverse('customer360:hostname_create', args=[org.pk]),
                    reverse('customer360:hostname_detail', args=[h.pk]),
                    reverse('customer360:hostname_edit', args=[h.pk]),
                    reverse('customer360:hosting_list', args=[org.pk]),
                    reverse('customer360:hosting_create', args=[org.pk]),
                    reverse('customer360:hosting_detail', args=[s.pk]),
                    reverse('customer360:hosting_edit', args=[s.pk])],
            'post': [reverse('customer360:hostname_archive', args=[h.pk]),
                     reverse('customer360:hostname_check', args=[h.pk]),
                     reverse('customer360:hosting_archive', args=[s.pk])],
        }

    def test_customer_user_and_other_customer_get_404(self):
        h, s = self.hostname(), self.hosting()
        for user in (self.customer, self.scoped):
            c = self.login(user)
            with mock.patch.object(hn, 'check_hostname') as check:
                for kind, urls in self.urls(h, s, self.org).items():
                    for url in urls:
                        with self.subTest(user=user.username, url=url):
                            self.assertEqual(getattr(c, kind)(url).status_code, 404)
            check.assert_not_called()
            for obj in (h, s):
                r = c.post(reverse('customer360:verify', args=[V.model_key(obj), obj.pk]),
                           {'action': 'verify', 'source': 'manual'})
                self.assertEqual(r.status_code, 404)
        h.refresh_from_db()
        s.refresh_from_db()
        self.assertFalse(h.is_archived or s.is_archived)

    def test_viewer_reads_but_cannot_change(self):
        h, s = self.hostname(), self.hosting()
        c = self.login(self.viewer)
        for url in (reverse('customer360:hostname_list', args=[self.org.pk]),
                    reverse('customer360:hostname_detail', args=[h.pk]),
                    reverse('customer360:hosting_list', args=[self.org.pk]),
                    reverse('customer360:hosting_detail', args=[s.pk])):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn('Archive</button>', r.content.decode())
        with mock.patch.object(hn, 'check_hostname') as check:
            for url in (reverse('customer360:hostname_create', args=[self.org.pk]),
                        reverse('customer360:hostname_edit', args=[h.pk]),
                        reverse('customer360:hosting_create', args=[self.org.pk]),
                        reverse('customer360:hosting_edit', args=[s.pk])):
                self.assertEqual(c.get(url).status_code, 403, url)
            for url in (reverse('customer360:hostname_archive', args=[h.pk]),
                        reverse('customer360:hostname_check', args=[h.pk]),
                        reverse('customer360:hosting_archive', args=[s.pk])):
                self.assertEqual(c.post(url).status_code, 403, url)
        check.assert_not_called()

    def test_anonymous_redirected(self):
        h = self.hostname()
        self.assertEqual(self.client.get(reverse('customer360:hostname_detail', args=[h.pk])).status_code, 302)

    def test_verification(self):
        h, s = self.hostname(), self.hosting()
        c = self.login(self.editor)
        for obj in (h, s):
            r = c.post(reverse('customer360:verify', args=[V.model_key(obj), obj.pk]),
                       {'action': 'verify', 'source': 'manual'})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(V.verification_for(obj).status, 'verified')
        c = self.login(self.viewer)
        r = c.post(reverse('customer360:verify', args=[V.model_key(h), h.pk]), {'action': 'verify', 'source': 'manual'})
        self.assertEqual(r.status_code, 403)


class DiscoveryTests(HostingBase):

    def zone(self):
        return {(f'www.{NAME}', 'A'): ['203.0.113.10'], (f'www.{NAME}', 'AAAA'): [],
                (f'www.{NAME}', 'CNAME'): ['edge.cdn-c360.net.']}

    def test_check_stores_observation_beside_documented_value(self):
        h = self.hostname(points_to='198.51.100.1')
        fake = FakeDns(self.zone())
        with no_network() as guard:
            obs = hn.check_hostname(h, dns_client=fake)
        self.assertEqual(guard.attempts, [])
        self.assertEqual([c[1] for c in fake.calls], ['A', 'AAAA', 'CNAME'])
        self.assertEqual(obs.status, 'ok')
        self.assertEqual(obs.parsed['a'], ['203.0.113.10'])
        self.assertEqual(obs.parsed['cname'], ['edge.cdn-c360.net'])
        h.refresh_from_db()
        self.assertEqual(h.points_to, '198.51.100.1')     # never written
        self.assertIsNotNone(h.last_check_at)
        self.assertTrue(hn.differs(h.points_to, obs))
        self.assertFalse(hn.differs('edge.cdn-c360.net 203.0.113.10', obs))
        html = self.login(self.viewer).get(reverse('customer360:hostname_detail', args=[h.pk])).content.decode()
        self.assertIn('data-differs="1"', html)
        self.assertIn('edge.cdn-c360.net', html)

    def test_failures_are_not_healthy(self):
        h = self.hostname()
        obs = hn.check_hostname(h, dns_client=FakeDns({(f'www.{NAME}', t): 'TIMEOUT' for t in hn.RECORD_TYPES}))
        self.assertEqual(obs.status, 'failed')
        self.assertIn('timeout', obs.error)
        with mock.patch.object(dd, 'DnsClient', side_effect=dd.LibraryMissing(dd.RESOLVER_MISSING)):
            obs = hn.check_hostname(h)
        self.assertEqual((obs.status, obs.error), ('unavailable', dd.RESOLVER_MISSING))
        with mock.patch.object(dd, 'DnsClient', lambda budget: budget.slice(dd.DNS_LOOKUP_TIMEOUT)):
            obs = hn.check_hostname(h, budget_seconds=0)
        self.assertEqual(obs.status, 'unavailable')
        nx = hn.check_hostname(h, dns_client=FakeDns({(f'www.{NAME}', t): 'NXDOMAIN' for t in hn.RECORD_TYPES}))
        self.assertTrue(nx.parsed.get('nxdomain'))
        html = self.login(self.viewer).get(reverse('customer360:hostname_detail', args=[h.pk])).content.decode()
        self.assertIn('does not exist in public DNS', html)

    def test_check_view_post_only_rate_limited_and_never_on_render(self):
        h = self.hostname()
        internal = self.hostname(fqdn='dc01.corp.local', is_internal=True)
        c = self.login(self.editor)
        with mock.patch.object(hn, 'check_hostname') as check, no_network():
            for path in (reverse('customer360:hostname_list', args=[self.org.pk]),
                         reverse('customer360:hostname_detail', args=[h.pk]),
                         reverse('customer360:hostname_detail', args=[internal.pk])):
                self.assertEqual(c.get(path).status_code, 200)
            self.assertEqual(c.get(reverse('customer360:hostname_check', args=[h.pk])).status_code, 405)
            c.post(reverse('customer360:hostname_check', args=[internal.pk]))
        check.assert_not_called()
        with mock.patch.object(dd, 'DnsClient', lambda budget: FakeDns(self.zone())), no_network():
            c.post(reverse('customer360:hostname_check', args=[h.pk]))
            c.post(reverse('customer360:hostname_check', args=[h.pk]))     # within the cooldown
        self.assertEqual(HostnameObservation.objects.filter(hostname=h).count(), 1)
        self.assertEqual(HostnameObservation.objects.filter(hostname=internal).count(), 0)
        self.assertTrue(AuditLog.objects.filter(object_type='customer360.CustomerHostname', object_id=h.pk,
                                                description__startswith='Public DNS check').exists())

    def test_scheduled_run_checks_host_names_of_opted_in_domains(self):
        import io
        from django.core.management import call_command
        from customer360.models import CustomerDomain
        CustomerDomain.objects.filter(organization=self.org, name=NAME).delete()
        self.make(discovery_enabled=True)
        CustomerDomain.objects.create(organization=self.org, name='quiet-c360.com')
        h = self.hostname(points_to='198.51.100.1')
        internal = self.hostname(fqdn='intranet.' + NAME, is_internal=True)
        quiet = self.hostname(fqdn='www.quiet-c360.com')
        loose = self.hostname(fqdn='www.unregistered-c360.org')
        self.assertIsNotNone(h.domain_id)
        self.assertIsNotNone(quiet.domain_id)
        zone = self.zone()
        out = io.StringIO()
        with mock.patch.object(dd, 'DnsClient', lambda budget: FakeDns(zone)), \
                mock.patch.object(dd, 'discover_domain') as discover_domain, no_network():
            call_command('customer360_discover_domains', '--no-notify', stdout=out)
            call_command('customer360_discover_domains', '--no-notify', stdout=io.StringIO())
        self.assertIn('host names checked: 1', out.getvalue())
        # Only the opted-in domain itself is discovered (the mock never stamps it, so twice).
        self.assertEqual({c.args[0].name for c in discover_domain.call_args_list}, {NAME})
        obs = HostnameObservation.objects.get(hostname=h)      # once: not due again within a day
        self.assertEqual((obs.triggered_by, obs.status), ('schedule', 'ok'))
        for other in (internal, quiet, loose):
            self.assertFalse(HostnameObservation.objects.filter(hostname=other).exists(), other.fqdn)
        h.refresh_from_db()
        self.assertEqual(h.points_to, '198.51.100.1')
        self.assertTrue(hn.differs(h.points_to, obs))

    def test_observations_pruned(self):
        h = self.hostname()
        for _ in range(hn.KEEP_OBSERVATIONS + 3):
            hn.check_hostname(h, dns_client=FakeDns(self.zone()))
        self.assertEqual(HostnameObservation.objects.filter(hostname=h).count(), hn.KEEP_OBSERVATIONS)


class QueryBudgetTests(HostingBase):

    def fill(self, n, start):
        for i in range(start, start + n):
            svc = self.hosting(name=f'Hosting {i}', vendor_account=self.vacct,
                               renewal_date=timezone.localdate() + timedelta(days=i))
            svc.domains.add(self.make(name=f'd{i}-c360.com'))
            self.hostname(fqdn=f'h{i}.d{i}-c360.com', asset=self.asset, hosting_service=svc,
                          cloud_service=self.cloud, application=self.app, owner_contact=self.contact)

    def count(self, c, path):
        """Lower of two counts (a timed cache can expire between visits under
        a loaded run; a per-row query is paid on every visit)."""
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(c.get(path).status_code, 200)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_lists_and_section_flat_as_rows_grow(self):
        from monitoring.models import WebsiteMonitor
        c = self.login(self.editor)
        pages = [reverse('customer360:hostname_list', args=[self.org.pk]),
                 reverse('customer360:hosting_list', args=[self.org.pk])]
        self.fill(2, 0)
        for path in pages:
            self.count(c, path)            # warm caches (settings, sessions)
        small = [self.count(c, p) for p in pages]
        self.fill(6, 10)
        for i in range(4):
            WebsiteMonitor.objects.create(organization=self.org, name=f'm{i}', url=f'https://h1{i}.d1{i}-c360.com/')
        self.assertEqual([self.count(c, p) for p in pages], small)
        from customer360.domains_section import section_context
        req = RequestFactory().get('/')
        req.user = self.editor
        req.is_staff_user = True
        with CaptureQueriesContext(connection) as ctx:
            section_context(req, self.org)
        big = len(ctx.captured_queries)
        self.fill(3, 30)
        req = RequestFactory().get('/')
        req.user = self.editor
        req.is_staff_user = True
        with CaptureQueriesContext(connection) as ctx:
            section_context(req, self.org)
        self.assertEqual(len(ctx.captured_queries), big)


class StylingTests(HostingBase):
    """The verification badge is laid out by customer360.css, so every page
    that shows one loads it; the lists use the same badge as other sections."""

    def test_pages_load_the_customer360_styles_and_badge(self):
        s = self.hosting()
        h = self.hostname(hosting_service=s)
        c = self.login(self.su)
        for path in (reverse('customer360:hostname_list', args=[self.org.pk]),
                     reverse('customer360:hostname_detail', args=[h.pk]),
                     reverse('customer360:hosting_list', args=[self.org.pk]),
                     reverse('customer360:hosting_detail', args=[s.pk])):
            html = c.get(path).content.decode()
            self.assertIn('css/customer360.css', html, path)
            self.assertIn('class="c360-verif"', html, path)


class A11yTests(HostingBase):

    def test_pages_and_section(self):
        from monitoring.models import WebsiteMonitor
        self.make()
        s = self.hosting(vendor_account=self.vacct, renewal_date=timezone.localdate() + timedelta(days=3))
        h = self.hostname(hosting_service=s, asset=self.asset, points_to='198.51.100.1')
        WebsiteMonitor.objects.create(organization=self.org, name='Acme www', url=f'https://www.{NAME}/')
        hn.check_hostname(h, dns_client=FakeDns({(f'www.{NAME}', 'A'): ['203.0.113.10']}))
        archived = self.hostname(fqdn='old.' + NAME)
        archived.is_archived = True
        archived.save()
        pages = [
            reverse('customer360:hostname_list', args=[self.org.pk]),
            reverse('customer360:hostname_list', args=[self.org.pk]) + '?archived=1',
            reverse('customer360:hostname_create', args=[self.org.pk]),
            reverse('customer360:hostname_detail', args=[h.pk]),
            reverse('customer360:hostname_detail', args=[archived.pk]),
            reverse('customer360:hostname_edit', args=[h.pk]),
            reverse('customer360:hosting_list', args=[self.org.pk]),
            reverse('customer360:hosting_create', args=[self.org.pk]),
            reverse('customer360:hosting_detail', args=[s.pk]),
            reverse('customer360:hosting_edit', args=[s.pk]),
            reverse('customer360:domain_list', args=[self.org.pk]),
        ]
        problems = {}
        for user in (self.su, self.editor, self.viewer):
            c = self.login(user)
            for path in pages:
                if user is self.viewer and ('/new/' in path or '/edit/' in path):
                    continue
                with no_network() as guard:
                    r = c.get(path)
                self.assertEqual(r.status_code, 200, (user.username, path))
                self.assertEqual(guard.attempts, [], path)
                found = check_html(r.content.decode())
                if found:
                    problems[f'{user.username} {path}'] = summarize(found)
        self.assertEqual(problems, {})
        from django.template.loader import render_to_string
        from customer360.domains_section import section_context
        req = RequestFactory().get('/')
        req.user = self.viewer
        req.is_staff_user = True
        html = render_to_string('customer360/_section_domains.html', section_context(req, self.org))
        self.assertIn('Host names (1)', html)          # archived host names are not counted
        self.assertIn('Hosting services (1)', html)
        self.assertEqual(check_html(html), [])
