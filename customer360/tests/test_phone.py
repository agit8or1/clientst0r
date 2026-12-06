"""116.38 phone systems, numbers, trunks and call flow."""
from django.contrib.auth.models import User
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import Organization
from customer360 import phone
from customer360 import verification as V
from customer360.models import CustomerVendorAccount, PhoneNumber, PhoneSystem, PhoneTrunk
from customer360.sections import get_section
from locations.models import WAN, Location
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

SECRET = 'Ph0ne-P0rt-PIN-Never-Shown'
ADMIN_SECRET = 'Pbx-Adm1n-Secret-Never-Shown'


def _scoped_tech(username, org, role=Role.OWNER, role_template=None):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, role_template=role_template)
    return user


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PhoneTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme', slug='acme-c360ph')
        cls.other = Organization.objects.create(name='Globex', slug='globex-c360ph')
        cls.tech = _scoped_tech('c360ph-tech', cls.org)
        cls.vendor = Vendor.objects.create(name='VoiceCo', slug='voiceco-c360ph', category='voip')
        cls.vacct = CustomerVendorAccount.objects.create(
            organization=cls.org, vendor=cls.vendor, account_number='VC-1', support_phone='+1 555 0100')
        cls.other_vacct = CustomerVendorAccount.objects.create(organization=cls.other, vendor=cls.vendor)
        cls.hq = Location.objects.create(organization=cls.org, name='HQ')
        cls.other_loc = Location.objects.create(organization=cls.other, name='Globex HQ')
        cls.pbx = Asset.objects.create(organization=cls.org, name='PBX-01', asset_type='pbx')
        cls.handset = Asset.objects.create(organization=cls.org, name='Desk phone 1', asset_type='phone')
        cls.other_asset = Asset.objects.create(organization=cls.other, name='GLX-PBX', asset_type='pbx')
        cls.pin = Password.objects.create(organization=cls.org, title='Port-out PIN', username='acct-7788')
        cls.pin.set_password(SECRET)
        cls.pin.save()
        cls.admin_cred = Password.objects.create(organization=cls.org, title='PBX admin', username='pbxadmin')
        cls.admin_cred.set_password(ADMIN_SECRET)
        cls.admin_cred.save()
        cls.other_pw = Password.objects.create(organization=cls.other, title='Globex PIN')
        cls.wan = WAN.objects.create(organization=cls.org, location=cls.hq, name='Fibre', isp_name='FibreCo')

    def login(self, user, org=None):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.pk
        s.save()

    def url(self, name, org=None, *args):
        return reverse(f'customer360:{name}', args=[(org or self.org).pk, *args])

    def system_payload(self, **kw):
        data = {'name': 'Main phones', 'platform': 'hosted', 'is_active': 'on', 'product': 'Cloud PBX',
                'admin_portal_url': 'https://pbx.example.test',
                'after_hours_routing': 'Answering service at +1 555 0199'}
        data.update(kw)
        return data

    def make_system(self, org=None, **kw):
        kw.setdefault('name', 'Phones')
        return PhoneSystem.objects.create(organization=org or self.org, **kw)

    def make_number(self, number, org=None, **kw):
        return PhoneNumber.objects.create(organization=org or self.org, number=number, **kw)


class PhoneCrudTests(PhoneTestBase):

    def test_create_system_with_links_and_audit(self):
        self.login(self.tech)
        r = self.client.post(self.url('phone_system_create'), self.system_payload(
            vendor_account=self.vacct.pk, credential=self.admin_cred.pk, locations=[self.hq.pk],
            hardware_assets=[self.pbx.pk], endpoint_assets=[self.handset.pk], endpoint_count=12,
            ring_groups='Sales: Ann, Bob'))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        s = PhoneSystem.objects.get(name='Main phones')
        self.assertEqual((s.organization, s.created_by, s.vendor_account, s.credential),
                         (self.org, self.tech, self.vacct, self.admin_cred))
        self.assertEqual(list(s.locations.all()), [self.hq])
        self.assertEqual(list(s.hardware_assets.all()), [self.pbx])
        self.assertEqual(list(s.endpoint_assets.all()), [self.handset])
        log = AuditLog.objects.get(object_type='c360_phone_system', action='create')
        self.assertEqual(log.organization, self.org)
        body = self.client.get(self.url('phone_system_detail', None, s.pk)).content.decode()
        for text in ('Answering service', 'Sales: Ann, Bob', 'PBX-01', 'Desk phone 1', '12 more counted',
                     '+1 555 0100', 'PBX admin'):
            self.assertIn(text, body)

    def test_number_and_trunk_crud_and_archive(self):
        system = self.make_system()
        self.login(self.tech)
        r = self.client.post(self.url('phone_record_create', None, 'number') + f'?system={system.pk}', {
            'number': '+1 (555) 010-0100', 'number_type': 'main', 'phone_system': system.pk,
            'assigned_to': 'Reception auto attendant', 'carrier': self.vacct.pk, 'emergency_location': self.hq.pk,
            'porting_status': 'submitted', 'porting_pin': self.pin.pk, 'return_system': system.pk})
        self.assertRedirects(r, self.url('phone_system_detail', None, system.pk), fetch_redirect_response=False)
        n = PhoneNumber.objects.get()
        self.assertEqual((n.digits, n.tel, n.porting_pin), ('15550100100', '+15550100100', self.pin))
        # the same number, written differently, is refused
        r = self.client.post(self.url('phone_record_create', None, 'number'),
                             {'number': '15550100100', 'number_type': 'did', 'porting_status': 'none'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'already has this number')
        r = self.client.post(self.url('phone_record_create', None, 'trunk'), {
            'name': 'SIP trunk A', 'trunk_type': 'sip', 'carrier': self.vacct.pk, 'channels': 8,
            'location': self.hq.pk, 'circuit_id': 'CKT-42', 'wan_connection': self.wan.pk})
        self.assertEqual(r.status_code, 302)
        t = PhoneTrunk.objects.get()
        self.assertEqual((t.channels, t.wan_connection, t.location), (8, self.wan, self.hq))
        r = self.client.post(self.url('phone_record_edit', None, 'trunk', t.pk), {
            'name': 'SIP trunk A', 'trunk_type': 'sip', 'channels': 10})
        t.refresh_from_db()
        self.assertEqual(t.channels, 10)
        self.assertEqual(AuditLog.objects.get(object_type='c360_phone_trunk', action='update').extra_data['changed'],
                         ['carrier', 'channels', 'circuit_id', 'location', 'wan_connection'])
        self.client.post(self.url('phone_record_archive', None, 'number', n.pk))
        n.refresh_from_db()
        self.assertTrue(n.archived)
        self.assertTrue(PhoneNumber.objects.filter(pk=n.pk).exists())
        row = f'data-number="{n.pk}"'
        self.assertNotContains(self.client.get(self.url('phone_overview')), row)
        self.assertContains(self.client.get(self.url('phone_overview') + '?archived=1'), row)
        self.client.post(self.url('phone_record_archive', None, 'number', n.pk), {'restore': '1'})
        n.refresh_from_db()
        self.assertFalse(n.archived)

    def test_archive_system_is_soft(self):
        system = self.make_system()
        self.login(self.tech)
        self.client.post(self.url('phone_system_archive', None, system.pk))
        system.refresh_from_db()
        self.assertTrue(system.archived)
        self.assertEqual(self.client.get(self.url('phone_system_edit', None, system.pk)).status_code, 302)

    def test_portal_url_must_be_http(self):
        self.login(self.tech)
        r = self.client.post(self.url('phone_system_create'), self.system_payload(admin_portal_url='javascript:x'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(PhoneSystem.objects.exists())


class PhoneAccessTests(PhoneTestBase):

    def test_other_customer_is_404(self):
        system = self.make_system(org=self.other)
        number = self.make_number('555 0001', org=self.other)
        trunk = PhoneTrunk.objects.create(organization=self.other, name='Globex trunk')
        self.login(self.tech)
        for url in (self.url('phone_overview', self.other), self.url('phone_system_create', self.other),
                    self.url('phone_system_detail', self.other, system.pk),
                    # another customer's record through this customer's URL
                    self.url('phone_system_detail', None, system.pk), self.url('phone_system_edit', None, system.pk),
                    self.url('phone_record_edit', None, 'number', number.pk),
                    self.url('phone_record_edit', None, 'trunk', trunk.pk),
                    self.url('phone_record_create', None, 'bogus')):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        for url in (self.url('phone_system_archive', None, system.pk),
                    self.url('phone_record_archive', None, 'number', number.pk),
                    self.url('phone_record_archive', self.other, 'trunk', trunk.pk)):
            self.assertEqual(self.client.post(url).status_code, 404, url)
        r = self.client.post(reverse('customer360:verify', args=[V.model_key(system), system.pk]),
                             {'action': 'verify', 'source': 'manual'})
        self.assertEqual(r.status_code, 404)

    def test_choices_limited_to_this_customer(self):
        self.login(self.tech)
        r = self.client.post(self.url('phone_system_create'), self.system_payload(
            vendor_account=self.other_vacct.pk, locations=[self.other_loc.pk], hardware_assets=[self.other_asset.pk],
            credential=self.other_pw.pk))
        self.assertEqual(r.status_code, 200)
        form = r.context['form']
        for f in ('vendor_account', 'locations', 'hardware_assets', 'credential'):
            self.assertIn(f, form.errors)
        r = self.client.post(self.url('phone_record_create', None, 'number'), {
            'number': '555 0002', 'number_type': 'did', 'porting_status': 'none',
            'emergency_location': self.other_loc.pk, 'carrier': self.other_vacct.pk, 'porting_pin': self.other_pw.pk})
        self.assertEqual(set(r.context['form'].errors), {'emergency_location', 'carrier', 'porting_pin'})
        self.assertFalse(PhoneSystem.objects.exists() or PhoneNumber.objects.exists())

    def test_customer_user_gets_404(self):
        system = self.make_system()
        customer = User.objects.create_user('c360ph-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        self.login(customer)
        for url in (self.url('phone_overview'), self.url('phone_system_create'),
                    self.url('phone_system_detail', None, system.pk), self.url('phone_record_create', None, 'number')):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_view_permission_without_edit(self):
        system = self.make_system()
        number = self.make_number('555 0003')
        reader = _scoped_tech('c360ph-reader', self.org, role=Role.READONLY)
        self.login(reader)
        self.assertEqual(self.client.get(self.url('phone_overview')).status_code, 200)
        r = self.client.get(self.url('phone_system_detail', None, system.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, self.url('phone_system_edit', None, system.pk))
        for url in (self.url('phone_system_create'), self.url('phone_system_edit', None, system.pk),
                    self.url('phone_record_create', None, 'number'),
                    self.url('phone_record_edit', None, 'number', number.pk)):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(self.url('phone_system_archive', None, system.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url('phone_record_archive', None, 'number', number.pk)).status_code,
                         403)
        r = self.client.post(reverse('customer360:verify', args=[V.model_key(system), system.pk]),
                             {'action': 'verify', 'source': 'manual'})
        self.assertEqual(r.status_code, 403)

    def test_no_assets_view_is_404(self):
        system = self.make_system()
        tpl = RoleTemplate.objects.create(name='No assets c360ph', assets_view=False, assets_edit=False)
        user = _scoped_tech('c360ph-noassets', self.org, role=Role.ADMIN, role_template=tpl)
        self.login(user)
        for url in (self.url('phone_overview'), self.url('phone_system_detail', None, system.pk)):
            self.assertEqual(self.client.get(url).status_code, 404, url)


class PhoneVaultTests(PhoneTestBase):

    def novault_user(self):
        tpl = RoleTemplate.objects.create(name='No vault c360ph', vault_view=False, vault_view_password=False,
                                          assets_view=True, assets_edit=True)
        return _scoped_tech('c360ph-novault', self.org, role=Role.ADMIN, role_template=tpl)

    def test_pages_show_titles_never_secrets(self):
        system = self.make_system(credential=self.admin_cred)
        number = self.make_number('555 0100', phone_system=system, porting_pin=self.pin, porting_status='planned')
        self.login(self.tech)
        for url in (self.url('phone_overview'), self.url('phone_system_detail', None, system.pk),
                    self.url('phone_system_edit', None, system.pk),
                    self.url('phone_record_edit', None, 'number', number.pk)):
            body = self.client.get(url).content.decode()
            self.assertNotIn(SECRET, body, url)
            self.assertNotIn(ADMIN_SECRET, body, url)
            self.assertNotIn('acct-7788', body, url)
            self.assertNotIn('pbxadmin', body, url)
        self.assertContains(self.client.get(self.url('phone_overview')), 'Port-out PIN')

    def test_vault_visibility_respected_and_hidden_links_kept(self):
        system = self.make_system(credential=self.admin_cred)
        number = self.make_number('555 0101', porting_pin=self.pin)
        self.login(self.novault_user())
        r = self.client.get(self.url('phone_system_detail', None, system.pk))
        self.assertNotContains(r, 'PBX admin')
        self.assertContains(r, 'you do not have access')
        r = self.client.get(self.url('phone_overview'))
        self.assertNotContains(r, 'Port-out PIN')
        self.assertContains(r, 'PIN in a vault entry you do not have access to')
        r = self.client.get(self.url('phone_record_edit', None, 'number', number.pk))
        self.assertNotContains(r, 'Port-out PIN')
        self.assertContains(r, 'kept unchanged')
        self.client.post(self.url('phone_system_edit', None, system.pk), self.system_payload())
        self.client.post(self.url('phone_record_edit', None, 'number', number.pk),
                         {'number': '555 0101', 'number_type': 'did', 'porting_status': 'none'})
        system.refresh_from_db()
        number.refresh_from_db()
        self.assertEqual((system.credential_id, number.porting_pin_id), (self.admin_cred.pk, self.pin.pk))


class E911Tests(PhoneTestBase):

    def test_numbers_without_emergency_address_are_flagged(self):
        system = self.make_system()
        self.make_number('555 0200', number_type='main', phone_system=system, emergency_location=self.hq)
        missing = self.make_number('555 0201', number_type='did', phone_system=system)
        self.make_number('800 555 0202', number_type='toll_free')
        self.make_number('555 0203', number_type='fax', archived=True)
        self.assertEqual(list(phone.numbers_missing_emergency(self.org)), [missing])
        self.assertTrue(missing.needs_emergency_address)
        self.login(self.tech)
        for url in (self.url('phone_overview'), self.url('phone_system_detail', None, system.pk)):
            r = self.client.get(url)
            self.assertContains(r, 'data-e911-warning="1"')
            self.assertContains(r, 'data-e911-missing="1"', count=1)
        r = self.client.post(self.url('phone_record_edit', None, 'number', missing.pk),
                             {'number': '555 0201', 'number_type': 'did', 'porting_status': 'none'}, follow=True)
        self.assertContains(r, 'has no E911 / emergency address')

    def test_no_warning_when_all_have_addresses(self):
        self.make_number('555 0300', number_type='main', emergency_location=self.hq)
        self.login(self.tech)
        self.assertNotContains(self.client.get(self.url('phone_overview')), 'data-e911-warning')


    def test_system_default_emergency_address(self):
        branch = Location.objects.create(organization=self.org, name='Branch office')
        system = self.make_system()
        own = self.make_number('555 0400', number_type='did', phone_system=system, emergency_location=branch)
        inherits = self.make_number('555 0401', number_type='main', phone_system=system)
        loose = self.make_number('555 0402', number_type='did')
        self.assertEqual(list(phone.numbers_missing_emergency(self.org).order_by('number')), [inherits, loose])
        self.login(self.tech, self.org)
        # Set the default through the form; only this customer's locations are offered.
        r = self.client.get(self.url('phone_system_edit', None, system.pk))
        self.assertContains(r, 'Default E911 / emergency address')
        self.assertNotContains(r, 'Globex HQ')
        r = self.client.post(self.url('phone_system_edit', None, system.pk),
                             self.system_payload(name='Phones', default_emergency_location=self.other_loc.pk))
        self.assertEqual(r.status_code, 200)   # another customer's location is refused
        r = self.client.post(self.url('phone_system_edit', None, system.pk),
                             self.system_payload(name='Phones', default_emergency_location=self.hq.pk))
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['form'].errors)
        system.refresh_from_db()
        self.assertEqual(system.default_emergency_location, self.hq)
        # The number without its own address uses the default; its own address wins; no system → still missing.
        self.assertEqual(list(phone.numbers_missing_emergency(self.org)), [loose])
        inherits = PhoneNumber.objects.get(pk=inherits.pk)
        own = PhoneNumber.objects.get(pk=own.pk)
        self.assertEqual((inherits.effective_emergency_location, inherits.needs_emergency_address), (self.hq, False))
        self.assertEqual((own.effective_emergency_location, own.system_emergency_location), (branch, None))
        r = self.client.get(self.url('phone_system_detail', None, system.pk))
        self.assertContains(r, f'data-e911-default="{self.hq.pk}"')
        self.assertContains(r, 'data-e911-from-system="1"', count=1)
        self.assertNotContains(r, 'data-e911-warning')
        self.assertEqual(check_html(r.content.decode()), [])
        r = self.client.get(self.url('phone_overview'))
        self.assertContains(r, 'data-e911-warning="1"')   # only the number with no system
        # The default location's site sheet lists the main number registered there through the system.
        r = self.client.get(self.url('site_sheet', None, self.hq.pk))
        self.assertContains(r, 'href="tel:5550401"')
        r = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=phone')
        self.assertContains(r, 'E911: HQ (system default)')

class PhoneVerificationTests(PhoneTestBase):

    def test_records_verifiable_and_stale(self):
        system = self.make_system()
        number = self.make_number('555 0400')
        trunk = PhoneTrunk.objects.create(organization=self.org, name='PRI')
        self.login(self.tech)
        for obj in (system, number, trunk):
            self.assertIsNotNone(V.registration_for(obj))
            self.assertEqual(V.verification_for(obj).status, 'unknown')
            r = self.client.post(reverse('customer360:verify', args=[V.model_key(obj), obj.pk]),
                                 {'action': 'verify', 'source': 'manual'})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(V.verification_for(obj).status, 'verified')
            self.assertFalse(V.is_stale(obj))
        self.assertEqual(AuditLog.objects.filter(object_type='verification', organization=self.org).count(), 3)
        from datetime import timedelta
        from django.utils import timezone
        later = timezone.now() + timedelta(days=181)
        self.assertTrue(V.is_stale(system, now=later))
        self.assertFalse(V.is_stale(number, now=later))
        self.assertContains(self.client.get(self.url('phone_system_detail', None, system.pk)), 'data-verification=')


class PhoneSectionTests(PhoneTestBase):

    def request(self, user):
        req = RequestFactory().get('/')
        req.user = user
        req.is_staff_user = True
        req.current_organization = self.org
        return req

    def test_registered(self):
        section = get_section('phone')
        self.assertIsNotNone(section)
        self.assertEqual((section.title, section.group), ('Phone systems', 'environment'))

    def test_visibility_is_cheap(self):
        from accounts import authz_cache
        reader = _scoped_tech('c360ph-sec-reader', self.org, role=Role.READONLY)
        req = self.request(reader)
        token = authz_cache.bind_request(req)
        try:
            self.assertFalse(phone.section_visible(req, self.org))  # nothing recorded, may not add
            self.make_number('555 0500')
            with CaptureQueriesContext(connection) as ctx:
                self.assertTrue(phone.section_visible(req, self.org))
            self.assertLessEqual(len(ctx.captured_queries), 1, [q['sql'] for q in ctx.captured_queries])
        finally:
            authz_cache.unbind(token)
        self.assertTrue(phone.section_visible(self.request(self.tech), self.org))

    def test_hidden_from_customer_users_and_outsiders(self):
        self.make_system()
        outsider = _scoped_tech('c360ph-outsider', self.other)
        self.assertFalse(phone.section_visible(self.request(outsider), self.org))
        self.assertEqual(phone.section_context(self.request(outsider), self.org), {})
        customer = User.objects.create_user('c360ph-sec-customer', password='pw')
        Membership.objects.create(user=customer, organization=self.org, role=Role.OWNER)
        req = self.request(customer)
        req.is_staff_user = False
        self.assertFalse(phone.section_visible(req, self.org))

    def test_section_on_the_customer_page(self):
        system = self.make_system(name='Main phones', vendor_account=self.vacct)
        self.make_number('555 0600', number_type='main', phone_system=system, assigned_to='Reception')
        self.make_number('555 0601', phone_system=system)
        self.make_system(org=self.other, name='HIDDEN phones')
        self.login(self.tech, self.org)
        r = self.client.get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=phone')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('data-key="phone"', html)
        pane = html[html.index('id="cw-pane-'):]
        for text in ('Main phones', '555 0600', 'Reception', 'VoiceCo', 'data-e911-warning="2"'):
            self.assertIn(text, pane)
        self.assertNotIn('HIDDEN', pane)
        self.assertEqual(check_html(pane), [])

    def test_site_sheet_shows_main_numbers_and_after_hours(self):
        system = self.make_system(name='Main phones', after_hours_routing='Voicemail to on-call mailbox')
        system.locations.add(self.hq)
        self.make_number('+1 555 0700', number_type='main', phone_system=system)
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', None, self.hq.pk))
        self.assertContains(r, 'data-sheet-phone="1"')
        self.assertContains(r, 'href="tel:+15550700"')
        self.assertContains(r, 'Voicemail to on-call mailbox')
        self.assertEqual(check_html(r.content.decode()), [])
        # a user without assets_view never reaches the sheet; one who may read sees the block,
        # and a location with nothing recorded shows no empty block
        branch = Location.objects.create(organization=self.org, name='Branch')
        self.assertNotContains(self.client.get(self.url('site_sheet', None, branch.pk)), 'data-sheet-phone')


class PhoneQueryBudgetTests(PhoneTestBase):

    def _populate(self, count, start):
        system = self.make_system(name=f'System {start}', vendor_account=self.vacct, credential=self.admin_cred)
        system.locations.add(self.hq)
        for i in range(count):
            self.make_number(f'555 {start + i:04d}', phone_system=system, carrier=self.vacct,
                             emergency_location=self.hq if i % 2 else None, porting_pin=self.pin,
                             number_type='main' if i == 0 else 'did')
            PhoneTrunk.objects.create(organization=self.org, name=f'Trunk {start + i}', phone_system=system,
                                      carrier=self.vacct, location=self.hq, wan_connection=self.wan)
        return system

    def _count(self, url):
        """Lower of two warm counts (a timed cache can expire between visits
        under a loaded run; a per-row query is paid on every visit)."""
        self.client.get(url)  # warm per-process caches
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_pages_flat_as_rows_grow(self):
        self.login(self.tech)
        system = self._populate(2, 1000)
        urls = [self.url('phone_overview'), self.url('phone_system_detail', None, system.pk),
                reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=phone']
        small = [self._count(u) for u in urls]
        for i in range(12):
            self.make_number(f'555 {2000 + i:04d}', phone_system=system, carrier=self.vacct, porting_pin=self.pin,
                             emergency_location=self.hq)
            PhoneTrunk.objects.create(organization=self.org, name=f'More {i}', phone_system=system,
                                      carrier=self.vacct, location=self.hq, wan_connection=self.wan)
        self._populate(3, 3000)
        large = [self._count(u) for u in urls]
        for url, a, b in zip(urls, small, large):
            self.assertLessEqual(b, a, f'{url}: {a} -> {b} queries')


class PhoneA11yTests(PhoneTestBase):

    def test_pages_have_labelled_controls(self):
        system = self.make_system(credential=self.admin_cred, after_hours_routing='Voicemail')
        number = self.make_number('555 0800', phone_system=system, porting_pin=self.pin)
        trunk = PhoneTrunk.objects.create(organization=self.org, name='PRI', phone_system=system,
                                          wan_connection=self.wan)
        self.login(self.tech)
        for url in (self.url('phone_overview'), self.url('phone_overview') + '?archived=1',
                    self.url('phone_system_create'), self.url('phone_system_detail', None, system.pk),
                    self.url('phone_system_edit', None, system.pk),
                    self.url('phone_record_create', None, 'number'), self.url('phone_record_create', None, 'trunk'),
                    self.url('phone_record_edit', None, 'number', number.pk),
                    self.url('phone_record_edit', None, 'trunk', trunk.pk)):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)
