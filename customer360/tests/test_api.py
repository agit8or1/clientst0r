"""116.28 (part): read-only REST endpoints for the Customer 360 records."""
import itertools
import json
import re
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone

from accounts.models import Membership, Role, RoleTemplate
from api.models import APIKey, APIKeyScope
from assets.models import Asset, Contact, Service, Vendor
from core.models import Organization
from customer360.api import ROUTES
from customer360.models.security import SECURITY_AREAS
from customer360.models import (
    AccessControlSystem, AccessDoor, BackupPlan, BusinessApplication, Camera, CloudService, ContactRole,
    CustomerDomain, CustomerHostname, CustomerProfile, CustomerVendorAccount, DisasterRecoveryPlan,
    HostingService, IntrusionAlarmSystem, PhoneNumber, PhoneSystem, PhoneTrunk, RecoveryObjective,
    SecurityControl, TechnologyRoadmapItem, VideoSurveillanceSystem,
)
from locations.models import Location
from psa.tests._base import TEST_MIDDLEWARE, _make_msp_tech
from vault.models import Password

SECRETS = {
    'admin': 'Adm1n-Secret-Never-Shown',
    'pin': 'P0rt-PIN-Never-Shown',
    'alarm': 'Alarm-C0de-Never-Shown',
    'passcode': 'Verbal-Passc0de-Never-Shown',
}
USERNAME = 'vault-username-never-shown'
FORBIDDEN_KEYS = {'password', 'encrypted_password', 'secret', 'otp_secret', 'username', 'pin', 'passcode_value',
                  'license_key', 'expiry_notified_key', 'cert_expiry_notified_key'}
_SEQ = itertools.count(1)
ALL_FLAGS = dict(assets_view=True, monitoring_view=True, security_alerts_view=True, view_backup_status=True,
                 vault_view=True, api_access=True)


def _tech(username, org, template):
    user = _make_msp_tech(User.objects.create_user(username, f'{username}@x.test', 'pw'))
    profile = user.profile
    profile.client_scope = 'selected'
    profile.save()
    profile.scope_organizations.add(org)
    Membership.objects.create(user=user, organization=org, role=Role.OWNER, role_template=template)
    return user


def _key_client(user, org, scope=APIKeyScope.ALL, role=Role.OWNER):
    _, raw = APIKey.create_key(organization=org, user=user, name='c360', role=role, scope=scope)
    return Client(HTTP_AUTHORIZATION=f'Bearer {raw}')


def _walk_keys(data):
    if isinstance(data, dict):
        for k, v in data.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(data, list):
        for v in data:
            yield from _walk_keys(v)


def populate(org, tag, vault):
    """One record of every exposed kind for `org`; returns {segment: pk}."""
    contact = Contact.objects.create(organization=org, first_name='Pat', last_name=f'Lee {tag}')
    loc = Location.objects.create(organization=org, name=f'HQ {tag}')
    asset = Asset.objects.create(organization=org, name=f'SRV {tag}', asset_type='server')
    vendor = Vendor.objects.get_or_create(name='C360 API Vendor', slug='c360-api-vendor')[0]
    vacct = CustomerVendorAccount.objects.create(organization=org, vendor=vendor, account_number=f'AC-{tag}',
                                                 credential=vault['admin'])
    vacct.authorized_contacts.add(contact)
    domain = CustomerDomain.objects.create(organization=org, name=f'{tag}.example.test', credential=vault['admin'])
    hosting = HostingService.objects.create(organization=org, name=f'Hosting {tag}', vendor_account=vacct,
                                            credential=vault['admin'])
    hosting.domains.add(domain)
    cloud = CloudService.objects.create(organization=org, platform='m365', name=f'Tenant {tag}',
                                        credential=vault['admin'])
    service = Service.objects.create(organization=org, name=f'App {tag}')
    app = BusinessApplication.objects.create(service=service, version='1', cloud_service=cloud)
    app.credentials.add(vault['admin'])
    app.server_assets.add(asset)
    hostname = CustomerHostname.objects.create(organization=org, fqdn=f'www.{tag}.example.test',
                                               hosting_service=hosting)
    system = PhoneSystem.objects.create(organization=org, name=f'Phones {tag}', credential=vault['admin'])
    system.locations.add(loc)
    number = PhoneNumber.objects.create(organization=org, phone_system=system, number=f'+1 555 {next(_SEQ):04d}',
                                        porting_pin=vault['pin'])
    trunk = PhoneTrunk.objects.create(organization=org, phone_system=system, name=f'Trunk {tag}')
    acs = AccessControlSystem.objects.create(organization=org, name=f'Doors {tag}', uses_pin=True,
                                             admin_credential=vault['admin'])
    door = AccessDoor.objects.create(organization=org, system=acs, name=f'Front {tag}', location=loc)
    video = VideoSurveillanceSystem.objects.create(organization=org, name=f'NVR {tag}',
                                                   admin_credential=vault['admin'])
    camera = Camera.objects.create(organization=org, system=video, name=f'Cam {tag}')
    alarm = IntrusionAlarmSystem.objects.create(organization=org, name=f'Alarm {tag}', passcode=vault['passcode'])
    alarm.alarm_codes.add(vault['alarm'])
    alarm.call_list.add(contact)
    plan = BackupPlan.objects.create(organization=org, name=f'Backup {tag}')
    plan.protected_assets.add(asset)
    dr = DisasterRecoveryPlan.objects.create(organization=org, name=f'DR {tag}')
    RecoveryObjective.objects.create(plan=dr, asset=asset, rto_minutes=60, rpo_minutes=15)
    control = SecurityControl.objects.create(
        organization=org, area=next(a for a, _l, _h in SECURITY_AREAS if not SecurityControl.objects.filter(organization=org, area=a).exists()))
    item = TechnologyRoadmapItem.objects.create(organization=org, title=f'Replace {tag}')
    profile, _ = CustomerProfile.objects.get_or_create(organization=org, defaults={'industry': f'Ind {tag}'})
    role = ContactRole.objects.create(organization=org, contact=contact, role=ContactRole.BILLING)
    return {
        'profiles': profile.pk, 'contact-roles': role.pk, 'domains': domain.pk, 'hostnames': hostname.pk,
        'hosting-services': hosting.pk, 'vendor-accounts': vacct.pk, 'cloud-services': cloud.pk,
        'business-applications': app.pk, 'phone-systems': system.pk, 'phone-numbers': number.pk,
        'phone-trunks': trunk.pk, 'access-control-systems': acs.pk, 'access-doors': door.pk,
        'video-systems': video.pk, 'cameras': camera.pk, 'alarm-systems': alarm.pk, 'backup-plans': plan.pk,
        'dr-plans': dr.pk, 'security-controls': control.pk, 'roadmap-items': item.pk,
    }


def make_vault(org, tag):
    out = {}
    for name, secret in SECRETS.items():
        pw = Password.objects.create(organization=org, title=f'{name} entry {tag}', username=USERNAME)
        pw.set_password(secret)
        pw.save()
        out[name] = pw
    return out


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class C360APIBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Acme API', slug='acme-c360api')
        cls.other = Organization.objects.create(name='Globex API', slug='globex-c360api')
        cls.full = RoleTemplate.objects.create(name='c360 api full', **ALL_FLAGS)
        cls.tech = _tech('c360api-tech', cls.org, cls.full)
        cls.vault = make_vault(cls.org, 'acme')
        cls.other_vault = make_vault(cls.other, 'globex')
        cls.ids = populate(cls.org, 'acme', cls.vault)
        cls.other_ids = populate(cls.other, 'globex', cls.other_vault)

    def setUp(self):
        self.api = _key_client(self.tech, self.org)

    @staticmethod
    def url(segment, pk=None):
        return f'/api/customer360/{segment}/' + (f'{pk}/' if pk else '')


class C360APIListDetailTests(C360APIBase):

    def test_every_endpoint_lists_and_details_own_records(self):
        for segment, _viewset, _basename in ROUTES:
            with self.subTest(segment=segment):
                r = self.api.get(self.url(segment))
                self.assertEqual(r.status_code, 200, r.content[:300])
                body = r.json()
                self.assertEqual({row['id'] for row in body['results']}, {self.ids[segment]})
                self.assertEqual(body['results'][0]['organization'], self.org.pk)
                d = self.api.get(self.url(segment, self.ids[segment]))
                self.assertEqual(d.status_code, 200)
                self.assertEqual(d.json()['id'], self.ids[segment])
                self.assertEqual(d.json()['organization_name'], 'Acme API')

    def test_read_only(self):
        # Record types without write endpoints (116.28 writes: customer360.record_types).
        r = self.api.post(self.url('field-provenance'), data=json.dumps({'status': 'x'}),
                          content_type='application/json')
        self.assertEqual(r.status_code, 405)
        r = self.api.post(self.url('site-sheets'), data=json.dumps({}), content_type='application/json')
        self.assertEqual(r.status_code, 405)
        # Writable types still refuse a key user without the edit permission.
        r = self.api.delete(self.url('cameras', self.ids['cameras']))
        self.assertEqual(r.status_code, 403)
        self.assertTrue(Camera.objects.filter(pk=self.ids['cameras']).exists())
        # The full-flag role here has no edit permission: writes are refused.
        r = self.api.delete(self.url('domains', self.ids['domains']))
        self.assertEqual(r.status_code, 403)
        self.assertTrue(CustomerDomain.objects.filter(pk=self.ids['domains']).exists())

    def test_vault_references_are_title_only(self):
        r = self.api.get(self.url('alarm-systems', self.ids['alarm-systems'])).json()
        self.assertEqual(r['passcode'], {'id': self.vault['passcode'].pk, 'title': 'passcode entry acme',
                                         'restricted': False})
        self.assertEqual(r['alarm_codes'], [{'id': self.vault['alarm'].pk, 'title': 'alarm entry acme',
                                             'restricted': False}])
        num = self.api.get(self.url('phone-numbers', self.ids['phone-numbers'])).json()
        self.assertEqual(num['porting_pin']['id'], self.vault['pin'].pk)

    def test_updated_since_and_archived_filters(self):
        CustomerDomain.objects.filter(pk=self.ids['domains']).update(
            updated_at=timezone.now() - timedelta(days=10))
        since = (timezone.now() - timedelta(days=1)).date().isoformat()
        self.assertEqual(self.api.get(self.url('domains') + f'?updated_since={since}').json()['count'], 0)
        old = (timezone.now() - timedelta(days=30)).isoformat().replace('+', '%2B')
        self.assertEqual(self.api.get(self.url('domains') + f'?updated_since={old}').json()['count'], 1)
        self.assertEqual(self.api.get(self.url('domains') + '?updated_since=yesterday').status_code, 400)
        CustomerDomain.objects.filter(pk=self.ids['domains']).update(is_archived=True)
        self.assertEqual(self.api.get(self.url('domains')).json()['count'], 0)
        self.assertEqual(self.api.get(self.url('domains') + '?include_archived=true').json()['count'], 1)

    def test_session_auth_works_for_staff(self):
        c = Client()
        c.force_login(self.tech)
        s = c.session
        s['2fa_prompted'] = True
        s['current_organization_id'] = self.org.pk
        s.save()
        r = c.get(self.url('cameras'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['count'], 1)


class C360APIIsolationTests(C360APIBase):

    def test_other_customer_never_listed_or_detailed(self):
        for segment, _viewset, _basename in ROUTES:
            with self.subTest(segment=segment):
                for query in ('', f'?organization={self.other.pk}', f'?organization={self.other.slug}',
                              '?organization=all'):
                    r = self.api.get(self.url(segment) + query)
                    self.assertIn(r.status_code, (200, 403))
                    if r.status_code == 200:
                        ids = {row['id'] for row in r.json()['results']}
                        self.assertNotIn(self.other_ids[segment], ids)
                        self.assertFalse(any(row['organization'] == self.other.pk for row in r.json()['results']))
                self.assertEqual(self.api.get(self.url(segment, self.other_ids[segment])).status_code, 404)

    def test_single_key_asking_for_other_customer_is_403(self):
        api = _key_client(self.tech, self.org, scope=APIKeyScope.SINGLE)
        self.assertEqual(api.get(self.url('domains') + f'?organization={self.other.pk}').status_code, 403)
        self.assertEqual(api.get(self.url('domains')).json()['count'], 1)

    def test_customer_user_key_is_403(self):
        user = User.objects.create_user('c360api-cust', 'c@x.test', 'pw')
        Membership.objects.create(user=user, organization=self.org, role=Role.OWNER)
        api = _key_client(user, self.org)
        self.assertEqual(api.get('/api/assets/').status_code, 200)  # the key itself works
        for segment, _viewset, _basename in ROUTES:
            with self.subTest(segment=segment):
                self.assertEqual(api.get(self.url(segment)).status_code, 403)
                self.assertEqual(api.get(self.url(segment, self.ids[segment])).status_code, 403)

    def test_anonymous_is_refused(self):
        self.assertIn(Client().get(self.url('domains')).status_code, (401, 403))

    def test_key_level_without_read_is_403(self):
        from unittest import mock
        with mock.patch('customer360.api.key_role_allows', return_value=False):
            self.assertEqual(self.api.get(self.url('domains')).status_code, 403)

    def test_section_flags_limit_rows(self):
        assets_only = RoleTemplate.objects.create(
            name='c360 api assets only', assets_view=True, api_access=True, monitoring_view=False,
            security_alerts_view=False, view_backup_status=False, vault_view=False, vault_view_password=False)
        tech = _tech('c360api-assets', self.org, assets_only)
        api = _key_client(tech, self.org)
        self.assertEqual(api.get(self.url('phone-systems')).json()['count'], 1)
        for segment in ('domains', 'hostnames', 'hosting-services', 'security-controls', 'backup-plans', 'dr-plans'):
            with self.subTest(segment=segment):
                self.assertEqual(api.get(self.url(segment)).json()['count'], 0)
                self.assertEqual(api.get(self.url(segment, self.ids[segment])).status_code, 404)
        # Without vault_view the reference shows only that one exists.
        system = api.get(self.url('phone-systems', self.ids['phone-systems'])).json()
        self.assertEqual(system['credential'], {'restricted': True})

    def test_vault_entry_of_another_customer_is_restricted(self):
        PhoneSystem.objects.filter(pk=self.ids['phone-systems']).update(credential=self.other_vault['admin'])
        system = self.api.get(self.url('phone-systems', self.ids['phone-systems'])).json()
        self.assertEqual(system['credential'], {'restricted': True})


class C360APISecretTests(C360APIBase):

    def test_no_secret_in_any_response(self):
        for segment, _viewset, _basename in ROUTES:
            for url in (self.url(segment), self.url(segment, self.ids[segment])):
                with self.subTest(url=url):
                    r = self.api.get(url)
                    self.assertEqual(r.status_code, 200)
                    text = r.content.decode()
                    for secret in SECRETS.values():
                        self.assertNotIn(secret, text)
                    self.assertNotIn(USERNAME, text)
                    for pw in self.vault.values():
                        self.assertNotIn(pw.encrypted_password, text)
                    self.assertFalse(FORBIDDEN_KEYS & set(_walk_keys(r.json())))

    def test_serializers_list_fields_explicitly(self):
        for segment, viewset, _basename in ROUTES:
            with self.subTest(segment=segment):
                fields = viewset.serializer_class.Meta.fields
                self.assertIsInstance(fields, tuple)
                vault = set(viewset.serializer_class.vault_fk) | set(viewset.serializer_class.vault_m2m)
                model = viewset.model
                for f in model._meta.get_fields():
                    if f.is_relation and getattr(f, 'related_model', None) is Password:
                        self.assertIn(f.name, vault, f'{segment}.{f.name} must render as a vault reference')
                        self.assertNotIn(f.name, fields)


class C360APIQueryBudgetTests(C360APIBase):

    def _count(self, url):
        """Lower of two warm counts (a timed cache can expire between calls)."""
        self.api.get(url)
        counts = []
        for _ in range(2):
            with CaptureQueriesContext(connection) as ctx:
                r = self.api.get(url)
            self.assertEqual(r.status_code, 200)
            counts.append(len(ctx.captured_queries))
        return min(counts)

    def test_lists_flat_as_rows_grow(self):
        urls = [self.url(segment) for segment, _v, _b in ROUTES]
        small = [self._count(u) for u in urls]
        for i in range(4):
            vault = make_vault(self.org, f'more{i}')
            populate(self.org, f'more{i}', vault)
        large = [self._count(u) for u in urls]
        for url, a, b in zip(urls, small, large):
            self.assertLessEqual(b, a, f'{url}: {a} -> {b} queries')


class C360APIDocTests(SimpleTestCase):
    """user-guide/api.md lists every Customer 360 route, and every listed one is routed."""

    def test_documented_routes_match(self):
        text = (Path(settings.BASE_DIR) / 'user-guide' / 'api.md').read_text()
        documented = set(re.findall(r'`/api/customer360/([a-z-]+)/`', text))
        from customer360.api_sites import SITE_ROUTES
        self.assertEqual(documented, {segment for segment, _v, _b in ROUTES + SITE_ROUTES})
        for segment in documented:
            resolve(f'/api/customer360/{segment}/')
            resolve(f'/api/customer360/{segment}/1/')
