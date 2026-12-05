"""116.39 physical security systems: door access control, video surveillance, intrusion alarm."""
from django.contrib.auth.models import User
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Membership, Role, RoleTemplate
from assets.models import Asset, Contact, Vendor
from audit.models import AuditLog
from core.a11y_lint import check_html
from core.models import Organization
from customer360 import physical_security
from customer360 import verification as V
from customer360.models import (AccessControlSystem, AccessDoor, Camera, CustomerVendorAccount,
                                IntrusionAlarmSystem, RecordVerification, VideoSurveillanceSystem)
from customer360.sections import get_section
from locations.models import Location
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

ALARM_SECRET = 'Alarm-Code-9137-Never-Shown'
PASS_SECRET = 'Passcode-Bluebird-Never-Shown'
ADMIN_SECRET = 'Admin-Login-Never-Shown'


def _scoped_tech(username, org, role=Role.OWNER, role_template=None):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=role, role_template=role_template)
    return user


def _pane(html):
    return html[html.index('id="cw-pane-'):]


def _secret(org, title, secret):
    p = Password.objects.create(organization=org, title=title, username='u')
    p.set_password(secret)
    p.save()
    return p


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class PhysBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme Physical', slug='acme-c360p')
        cls.other = Organization.objects.create(name='Globex Physical', slug='globex-c360p')
        cls.tech = _scoped_tech('c360p-tech', cls.org)
        cls.reader = _scoped_tech('c360p-reader', cls.org, role=Role.READONLY)
        cls.outsider = _scoped_tech('c360p-outsider', cls.other)
        cls.customer = User.objects.create_user('c360p-customer', 'cu@x.test', 'pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.OWNER)

        cls.hq = Location.objects.create(organization=cls.org, name='HQ', street_address='1 Main St',
                                         city='Springfield', postal_code='12345')
        cls.branch = Location.objects.create(organization=cls.org, name='Branch', street_address='2 Side St',
                                             city='Shelbyville', postal_code='12346')
        cls.other_loc = Location.objects.create(organization=cls.other, name='Plant', street_address='9 Mill Rd',
                                                city='Ogdenville', postal_code='99999')
        cls.manager = Contact.objects.create(organization=cls.org, first_name='Olga', last_name='Office',
                                             phone='555-0199')
        cls.owner = Contact.objects.create(organization=cls.org, first_name='Bert', last_name='Boss',
                                           phone='555-0177')
        cls.other_contact = Contact.objects.create(organization=cls.other, first_name='Gus', last_name='Globex')
        cls.panel = Asset.objects.create(organization=cls.org, name='ACS-Controller-1', asset_type='server')
        cls.nvr = Asset.objects.create(organization=cls.org, name='NVR-1', asset_type='server')
        cls.other_asset = Asset.objects.create(organization=cls.other,
                                               name='Globex-NVR', asset_type='server')
        vendor = Vendor.objects.create(name='SafeWatch Monitoring', slug='safewatch-c360p')
        cls.monitor = CustomerVendorAccount.objects.create(organization=cls.org, vendor=vendor,
                                                           account_number='SW-1', support_phone='555-0911')
        cls.other_account = CustomerVendorAccount.objects.create(organization=cls.other, vendor=vendor,
                                                                 account_number='SW-9')
        cls.alarm_code = _secret(cls.org, 'HQ alarm master code', ALARM_SECRET)
        cls.passcode = _secret(cls.org, 'HQ alarm passcode', PASS_SECRET)
        cls.admin = _secret(cls.org, 'Access portal admin', ADMIN_SECRET)
        cls.other_secret = _secret(cls.other, 'Globex alarm', 'x')

    def login(self, user):
        self.client.force_login(user)
        s = self.client.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()

    def url(self, name, *args):
        return reverse(f'customer360:{name}', args=args)

    def tab(self, user):
        self.login(user)
        return self.client.get(reverse('accounts:organization_detail', args=[self.org.pk])
                               + '?tab=physicalsecurity')

    def make_alarm(self, org=None, location=None, **kw):
        org = org or self.org
        a = IntrusionAlarmSystem.objects.create(organization=org, name=kw.pop('name', 'HQ alarm'),
                                                panel_location='Panel in IT closet, keypad at front door',
                                                monitoring_account=self.monitor if org == self.org else None,
                                                account_number='ACC-4455', alarm_procedure='Call SafeWatch',
                                                passcode=self.passcode if org == self.org else None, **kw)
        if org == self.org:
            a.alarm_codes.add(self.alarm_code)
            a.call_list.add(self.manager)
            a.locations.add(location or self.hq)
        return a

    def make_access(self, **kw):
        s = AccessControlSystem.objects.create(organization=self.org, name=kw.pop('name', 'Door access'),
                                               platform='DoorCloud 5', hosting='hosted', uses_cards=True,
                                               admin_credential=self.admin, **kw)
        s.locations.add(self.hq)
        s.controllers.add(self.panel)
        s.authorized_contacts.add(self.owner)
        return s

    def make_video(self, retention=30, **kw):
        v = VideoSurveillanceSystem.objects.create(organization=self.org, name=kw.pop('name', 'Cameras'),
                                                   system_type='nvr', retention_days=retention, **kw)
        v.locations.add(self.hq)
        v.recorders.add(self.nvr)
        v.exporters.add(self.owner)
        return v


class RegistryTests(PhysBase):

    def test_section_and_verifiable_records_registered(self):
        s = get_section('physicalsecurity')
        self.assertIsNotNone(s)
        self.assertEqual(s.title, 'Physical security')
        self.assertEqual(s.template, 'customer360/sections/physical_security.html')
        for model in (AccessControlSystem, VideoSurveillanceSystem, IntrusionAlarmSystem):
            self.assertIsNotNone(V.registration_for(model), model)

    def test_tab_visible_to_editor_hidden_from_customer_user(self):
        r = self.tab(self.tech)
        self.assertEqual(r.status_code, 200)
        self.assertIn('data-key="physicalsecurity"', r.content.decode())
        r = self.tab(self.customer)
        self.assertNotIn('data-key="physicalsecurity"', r.content.decode())

    def test_reader_sees_tab_only_when_records_exist(self):
        self.assertNotIn('data-key="physicalsecurity"', self.tab(self.reader).content.decode())
        self.make_alarm()
        self.assertIn('data-key="physicalsecurity"', self.tab(self.reader).content.decode())


class CrudTests(PhysBase):

    def test_access_system_and_door_crud_with_audit(self):
        self.login(self.tech)
        r = self.client.post(self.url('physsec_create', self.org.pk, 'access'), {
            'name': 'Main doors', 'platform': 'DoorCloud 5', 'hosting': 'hosted',
            'provider_account': self.monitor.pk, 'admin_portal_url': 'https://doors.example.test',
            'admin_credential': self.admin.pk, 'locations': [self.hq.pk], 'controllers': [self.panel.pk],
            'uses_cards': 'on', 'uses_mobile': 'on', 'authorized_contacts': [self.owner.pk],
            'provisioning_procedure': 'HR ticket, badge printed at reception',
            'deprovisioning_procedure': 'Disable badge on the last day', 'integrations': 'Directory sync',
            'notes': ''})
        self.assertRedirects(r, reverse('accounts:organization_detail', args=[self.org.pk])
                             + '?tab=physicalsecurity', fetch_redirect_response=False)
        s = AccessControlSystem.objects.get()
        self.assertEqual(s.provider_account, self.monitor)
        self.assertEqual(s.admin_credential, self.admin)
        self.assertEqual(s.credential_types, ['Cards', 'Mobile credentials'])
        self.assertEqual(list(s.authorized_contacts.all()), [self.owner])
        self.assertEqual(s.created_by, self.tech)
        self.assertTrue(AuditLog.objects.filter(object_type='c360_access_control', object_id=s.pk,
                                                action='create').exists())
        # Door, parent preselected from ?system=
        r = self.client.get(self.url('physsec_create', self.org.pk, 'door') + f'?system={s.pk}')
        self.assertEqual(r.context['form'].initial.get('system'), s.pk)
        r = self.client.post(self.url('physsec_create', self.org.pk, 'door'), {
            'system': s.pk, 'name': 'Server room', 'location': self.hq.pk, 'reader_type': 'card_keypad',
            'controller': self.panel.pk, 'schedule': 'Locked 24/7', 'notes': ''})
        self.assertEqual(r.status_code, 302)
        door = AccessDoor.objects.get()
        self.assertEqual((door.system, door.organization, door.controller), (s, self.org, self.panel))
        r = self.client.post(self.url('physsec_edit', self.org.pk, 'door', door.pk), {
            'system': s.pk, 'name': 'Server room B12', 'location': self.hq.pk, 'reader_type': 'card',
            'controller': '', 'schedule': '', 'notes': ''})
        self.assertEqual(r.status_code, 302)
        door.refresh_from_db()
        self.assertEqual(door.name, 'Server room B12')
        log = AuditLog.objects.get(object_type='c360_access_door', object_id=door.pk, action='update')
        self.assertIn('name', log.extra_data['changed'])
        # Deleting the system deletes its doors and its verification.
        V.verify(s, self.tech)
        r = self.client.post(self.url('physsec_delete', self.org.pk, 'access', s.pk))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(AccessControlSystem.objects.exists())
        self.assertFalse(AccessDoor.objects.exists())
        self.assertFalse(RecordVerification.objects.exists())
        self.assertTrue(AuditLog.objects.filter(object_type='c360_access_control', action='delete').exists())

    def test_video_and_camera_and_alarm_create(self):
        self.login(self.tech)
        r = self.client.post(self.url('physsec_create', self.org.pk, 'video'), {
            'name': 'Office cameras', 'system_type': 'vms', 'platform': 'VMS 9', 'recorders': [self.nvr.pk],
            'locations': [self.hq.pk], 'retention_days': '45', 'storage': '8 TB RAID',
            'remote_viewing': 'Mobile app over VPN', 'viewers': [self.manager.pk], 'exporters': [self.owner.pk],
            'export_procedure': 'Owner approves in writing', 'admin_portal_url': '', 'notes': ''})
        self.assertEqual(r.status_code, 302)
        v = VideoSurveillanceSystem.objects.get()
        self.assertEqual(v.retention_days, 45)
        self.assertEqual(list(v.exporters.all()), [self.owner])
        r = self.client.post(self.url('physsec_create', self.org.pk, 'camera'), {
            'system': v.pk, 'name': 'Lobby', 'location': self.hq.pk, 'placement': 'Above reception',
            'camera_type': 'dome', 'asset': '', 'coverage_notes': 'Entrance and desk'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Camera.objects.get().system, v)
        r = self.client.post(self.url('physsec_create', self.org.pk, 'alarm'), {
            'name': 'HQ alarm', 'panel': 'Panel 3000', 'panel_asset': '', 'panel_location': 'IT closet',
            'locations': [self.hq.pk], 'monitoring_account': self.monitor.pk, 'account_number': 'ACC-1',
            'zones': '1 front door\n2 motion', 'schedule': 'Armed 19:00–06:00',
            'alarm_codes': [self.alarm_code.pk], 'passcode': self.passcode.pk, 'call_list': [self.manager.pk],
            'call_order': 'Olga first', 'alarm_procedure': 'Call the monitoring company', 'notes': ''})
        self.assertEqual(r.status_code, 302)
        a = IntrusionAlarmSystem.objects.get()
        self.assertEqual(list(a.alarm_codes.all()), [self.alarm_code])
        self.assertEqual(a.passcode, self.passcode)
        self.assertTrue(AuditLog.objects.filter(object_type='c360_alarm_system', action='create').exists())

    def test_create_from_site_sheet_returns_there(self):
        self.login(self.tech)
        url = self.url('physsec_create', self.org.pk, 'alarm') + f'?location={self.branch.pk}'
        r = self.client.get(url)
        self.assertEqual(r.context['form'].initial.get('locations'), [self.branch.pk])
        r = self.client.post(url, {'name': 'Branch alarm', 'locations': [self.branch.pk],
                                   'return_location': self.branch.pk})
        self.assertRedirects(r, self.url('site_sheet', self.org.pk, self.branch.pk), fetch_redirect_response=False)

    def test_other_customers_records_rejected_by_form(self):
        self.login(self.tech)
        other_video = VideoSurveillanceSystem.objects.create(organization=self.other, name='Globex video')
        r = self.client.post(self.url('physsec_create', self.org.pk, 'alarm'), {
            'name': 'X', 'locations': [self.other_loc.pk], 'monitoring_account': self.other_account.pk,
            'alarm_codes': [self.other_secret.pk], 'call_list': [self.other_contact.pk],
            'panel_asset': self.other_asset.pk})
        self.assertEqual(r.status_code, 200)
        errors = r.context['form'].errors
        for f in ('locations', 'monitoring_account', 'alarm_codes', 'call_list', 'panel_asset'):
            self.assertIn(f, errors, f)
        r = self.client.post(self.url('physsec_create', self.org.pk, 'camera'),
                             {'system': other_video.pk, 'name': 'Sneaky', 'camera_type': 'dome'})
        self.assertIn('system', r.context['form'].errors)
        self.assertFalse(IntrusionAlarmSystem.objects.exists())
        self.assertFalse(Camera.objects.exists())

    def test_unknown_kind_is_404(self):
        self.login(self.tech)
        self.assertEqual(self.client.get(self.url('physsec_create', self.org.pk, 'nope')).status_code, 404)


class AccessTests(PhysBase):

    def test_other_customer_is_404(self):
        self.login(self.tech)
        self.assertEqual(self.client.get(self.url('physsec_create', self.other.pk, 'alarm')).status_code, 404)
        other_alarm = self.make_alarm(org=self.other)
        for name in ('physsec_edit',):
            self.assertEqual(self.client.get(self.url(name, self.org.pk, 'alarm', other_alarm.pk)).status_code, 404)
            self.assertEqual(self.client.get(self.url(name, self.other.pk, 'alarm', other_alarm.pk)).status_code,
                             404)
        self.assertEqual(self.client.post(self.url('physsec_delete', self.org.pk, 'alarm', other_alarm.pk))
                         .status_code, 404)
        self.assertTrue(IntrusionAlarmSystem.objects.filter(pk=other_alarm.pk).exists())

    def test_customer_user_and_outsider_get_404(self):
        alarm = self.make_alarm()
        for user in (self.customer, self.outsider):
            self.login(user)
            for url in (self.url('physsec_create', self.org.pk, 'alarm'),
                        self.url('physsec_edit', self.org.pk, 'alarm', alarm.pk)):
                self.assertEqual(self.client.get(url).status_code, 404, (user.username, url))
            self.assertEqual(self.client.post(self.url('physsec_delete', self.org.pk, 'alarm', alarm.pk))
                             .status_code, 404)
        self.assertTrue(IntrusionAlarmSystem.objects.filter(pk=alarm.pk).exists())

    def test_reader_may_look_not_change(self):
        alarm = self.make_alarm()
        r = self.tab(self.reader)
        pane = _pane(r.content.decode())
        self.assertIn('HQ alarm', pane)
        self.assertNotIn('physical-security/alarm/new/', pane)
        self.assertNotIn(f'physical-security/alarm/{alarm.pk}/edit/', pane)
        self.assertEqual(self.client.get(self.url('physsec_create', self.org.pk, 'alarm')).status_code, 403)
        self.assertEqual(self.client.post(self.url('physsec_create', self.org.pk, 'alarm'),
                                          {'name': 'X'}).status_code, 403)
        self.assertEqual(self.client.post(self.url('physsec_delete', self.org.pk, 'alarm', alarm.pk))
                         .status_code, 403)
        self.assertEqual(IntrusionAlarmSystem.objects.count(), 1)


class VaultReferenceTests(PhysBase):

    def test_titles_shown_never_secrets(self):
        self.make_alarm()
        self.make_access()
        self.make_video(admin_credential=self.admin)
        r = self.tab(self.tech)
        body = r.content.decode()
        for title in ('HQ alarm master code', 'HQ alarm passcode', 'Access portal admin'):
            self.assertIn(title, body)
        self.assertIn(reverse('vault:password_detail', args=[self.alarm_code.pk]), body)
        self.login(self.tech)
        sheet = self.client.get(self.url('site_sheet', self.org.pk, self.hq.pk)).content.decode()
        self.assertIn('HQ alarm master code', sheet)
        for page in (body, sheet):
            for secret in (ALARM_SECRET, PASS_SECRET, ADMIN_SECRET):
                self.assertNotIn(secret, page)
        edit = self.client.get(self.url('physsec_edit', self.org.pk, 'alarm',
                                        IntrusionAlarmSystem.objects.get().pk)).content.decode()
        for secret in (ALARM_SECRET, PASS_SECRET):
            self.assertNotIn(secret, edit)

    def test_hidden_from_users_without_vault_view_and_kept_on_save(self):
        alarm = self.make_alarm()
        tpl = RoleTemplate.objects.create(name='Phys no vault', vault_view=False, vault_view_password=False,
                                          assets_view=True, assets_edit=True)
        novault = _scoped_tech('c360p-novault', self.org, role=Role.ADMIN, role_template=tpl)
        r = self.tab(novault)
        pane = _pane(r.content.decode())
        self.assertNotIn('HQ alarm master code', pane)
        self.assertNotIn('HQ alarm passcode', pane)
        self.assertIn('you may not see', pane)
        url = self.url('physsec_edit', self.org.pk, 'alarm', alarm.pk)
        r = self.client.get(url)
        self.assertNotContains(r, 'HQ alarm master code')
        self.assertNotIn('passcode', r.context['form'].fields)
        self.assertContains(r, 'data-hidden-vault')
        r = self.client.post(url, {'name': 'HQ alarm renamed', 'locations': [self.hq.pk], 'alarm_codes': []})
        self.assertEqual(r.status_code, 302)
        alarm.refresh_from_db()
        self.assertEqual(alarm.name, 'HQ alarm renamed')
        self.assertEqual(list(alarm.alarm_codes.all()), [self.alarm_code])
        self.assertEqual(alarm.passcode, self.passcode)


class VerificationTests(PhysBase):

    def test_states_on_section(self):
        alarm = self.make_alarm()
        video = self.make_video()
        access = self.make_access()
        V.verify(alarm, self.tech)
        V.mark(video, 'not_applicable', self.tech)
        pane = _pane(self.tab(self.tech).content.decode())
        self.assertIn(f'data-verification="customer360.intrusionalarmsystem:{alarm.pk}" data-status="verified"', pane)
        self.assertIn(f'data-verification="customer360.videosurveillancesystem:{video.pk}" '
                      f'data-status="not_applicable"', pane)
        self.assertIn(f'data-verification="customer360.accesscontrolsystem:{access.pk}"', pane)
        self.assertEqual(V.verification_for(access).status, 'unknown')

    def test_verify_view_accepts_physical_records(self):
        alarm = self.make_alarm()
        self.login(self.tech)
        r = self.client.post(reverse('customer360:verify', args=['customer360.intrusionalarmsystem', alarm.pk]),
                             {'action': 'verify', 'source': 'manual'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(V.verification_for(alarm).is_verified)
        self.login(self.reader)
        r = self.client.post(reverse('customer360:verify', args=['customer360.intrusionalarmsystem', alarm.pk]),
                             {'action': 'verify', 'source': 'manual'})
        self.assertIn(r.status_code, (403, 404))


class RetentionWarningTests(PhysBase):

    def test_missing_retention_warns(self):
        self.make_video(retention=None, name='No retention cams')
        pane = _pane(self.tab(self.tech).content.decode())
        self.assertIn('data-retention-warning', pane)
        self.assertIn('Retention not recorded', pane)
        self.assertIn('data-retention-missing', pane)
        r = self.client.get(self.url('physsec_edit', self.org.pk, 'video', VideoSurveillanceSystem.objects.get().pk))
        self.assertContains(r, 'data-retention-warning')

    def test_recorded_retention_does_not_warn(self):
        self.make_video(retention=30)
        pane = _pane(self.tab(self.tech).content.decode())
        self.assertNotIn('data-retention-warning', pane)
        self.assertNotIn('Retention not recorded', pane)
        self.assertIn('30 days', pane)


class SiteSheetTests(PhysBase):

    def test_sheet_shows_what_a_field_tech_needs_for_this_site_only(self):
        self.make_alarm()
        self.make_alarm(name='Branch alarm', location=self.branch)
        access = self.make_access()
        AccessDoor.objects.create(organization=self.org, system=access, name='Front entrance', location=self.hq)
        AccessDoor.objects.create(organization=self.org, system=access, name='Branch back door',
                                  location=self.branch)
        self.make_video(retention=None)
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.hq.pk))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        for text in ('HQ alarm', 'Panel in IT closet, keypad at front door', 'SafeWatch', 'tel:555-0911',
                     'ACC-4455', 'tel:555-0199', 'Call SafeWatch', 'Door access', 'Front entrance', 'NVR-1',
                     'Not recorded'):
            self.assertIn(text, body, text)
        self.assertNotIn('Branch alarm', body)
        self.assertNotIn('Branch back door', body)
        self.assertNotIn(ALARM_SECRET, body)
        self.assertEqual(check_html(body), [])

    def test_sheet_without_systems_invites_editor(self):
        self.login(self.tech)
        r = self.client.get(self.url('site_sheet', self.org.pk, self.branch.pk))
        self.assertContains(r, 'No access control, alarm or video system recorded for this site.')
        self.assertContains(r, self.url('physsec_create', self.org.pk, 'alarm') + f'?location={self.branch.pk}')


class QueryBudgetTests(PhysBase):

    def count(self):
        request = RequestFactory().get('/')
        request.user = self.tech
        physical_security.overview(request, self.org)          # warm per-request and per-user caches
        request = RequestFactory().get('/')
        request.user = self.tech
        with CaptureQueriesContext(connection) as ctx:
            physical_security.section_context(request, self.org)
        return len(ctx.captured_queries)

    def add_rows(self, n):
        for i in range(n):
            a = self.make_access(name=f'Access {i}')
            for j in range(3):
                AccessDoor.objects.create(organization=self.org, system=a, name=f'Door {i}.{j}', location=self.hq,
                                          controller=self.panel)
            v = self.make_video(name=f'Video {i}')
            for j in range(3):
                Camera.objects.create(organization=self.org, system=v, name=f'Cam {i}.{j}', location=self.hq)
            self.make_alarm(name=f'Alarm {i}')

    def test_queries_flat_as_rows_grow(self):
        self.add_rows(1)
        small = self.count()
        self.add_rows(6)
        self.assertEqual(self.count(), small)

    def page_count(self, url):
        """Lower of two warm counts: under a loaded full run a fixed-lifetime
        cache can expire between visits and one request pays the refill (see
        core.tests.test_page_budgets warm_count); a per-row query is paid on
        every visit, so it is still caught."""
        self.client.get(url)
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(url)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_site_sheet_queries_flat(self):
        self.login(self.tech)
        url = self.url('site_sheet', self.org.pk, self.hq.pk)
        self.add_rows(1)
        small = self.page_count(url)
        self.add_rows(5)
        self.assertLessEqual(self.page_count(url), small)


class A11yTests(PhysBase):

    def test_section_and_forms_are_labelled(self):
        alarm = self.make_alarm()
        access = self.make_access()
        door = AccessDoor.objects.create(organization=self.org, system=access, name='Front', location=self.hq)
        video = self.make_video(retention=None)
        cam = Camera.objects.create(organization=self.org, system=video, name='Lobby', location=self.hq)
        pane = _pane(self.tab(self.tech).content.decode())
        self.assertIn('c360-physsec-alarm-h', pane)
        self.assertEqual(check_html(pane), [])
        urls = [self.url('physsec_create', self.org.pk, k) for k in ('access', 'door', 'video', 'camera', 'alarm')]
        urls += [self.url('physsec_edit', self.org.pk, k, pk) for k, pk in (
            ('access', access.pk), ('door', door.pk), ('video', video.pk), ('camera', cam.pk), ('alarm', alarm.pk))]
        for url in urls:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(check_html(r.content.decode()), [], url)
