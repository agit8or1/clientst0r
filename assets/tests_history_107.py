"""107.3: asset field history, point-in-time and two-asset compare, and bulk edit (staff, permission-checked,
audited per asset, customer isolation, preview before apply)."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership, Role
from assets import bulk, history
from assets.models import Asset, AssetChange
from audit.models import AuditLog
from core.models import Organization
from docs.tests import _TEST_MIDDLEWARE
from psa.tests._base import _make_msp_tech


def _login(client, user, org):
    client.force_login(user)
    s = client.session
    s['2fa_prompted'] = True
    s['current_organization_id'] = org.pk
    s.save()


def _staff(name, org, role=Role.OWNER):
    user = _make_msp_tech(User.objects.create_user(name, password='pw'))
    Membership.objects.create(user=user, organization=org, role=role)
    return user


@override_settings(MIDDLEWARE=_TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class AssetHistoryBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Hist A', slug='hist-a')
        cls.other = Organization.objects.create(name='Hist B', slug='hist-b')
        cls.staff = _staff('hist-staff', cls.org)
        cls.reader = _staff('hist-reader', cls.org, Role.READONLY)
        cls.other_staff = _staff('hist-other', cls.other)
        cls.customer = User.objects.create_user('hist-customer', password='pw')
        Membership.objects.create(user=cls.customer, organization=cls.org, role=Role.EDITOR)
        cls.a1 = Asset.objects.create(organization=cls.org, name='fw-1', asset_type='firewall',
                                      manufacturer='Acme', custom_fields={'status': 'active'})
        cls.a2 = Asset.objects.create(organization=cls.org, name='fw-2', asset_type='firewall', manufacturer='Zed')
        cls.b1 = Asset.objects.create(organization=cls.other, name='other-1', asset_type='server')

    def client_for(self, user=None, org=None):
        c = Client()
        _login(c, user or self.staff, org or self.org)
        return c


class RecordingTests(AssetHistoryBase):
    def test_creation_and_unchanged_saves_write_nothing(self):
        self.assertEqual(AssetChange.objects.count(), 0)
        self.a1.save()
        self.assertEqual(AssetChange.objects.count(), 0)

    def test_field_and_custom_field_changes_are_recorded_with_actor(self):
        a = Asset.objects.get(pk=self.a1.pk)
        a.manufacturer = 'Beta'
        a.custom_fields = {'status': 'retired', 'location': 'HQ'}
        a.ram_gb = 8
        a._change_actor = self.staff
        a.save()
        rows = {c.field: c for c in AssetChange.objects.filter(asset=a)}
        self.assertEqual(set(rows), {'manufacturer', 'custom_fields.status', 'custom_fields.location', 'ram_gb'})
        self.assertEqual((rows['manufacturer'].old_value, rows['manufacturer'].new_value), ('Acme', 'Beta'))
        self.assertEqual((rows['ram_gb'].old_value, rows['ram_gb'].new_value), ('', '8'))
        self.assertEqual(rows['custom_fields.location'].old_value, '')
        self.assertTrue(all(c.changed_by == self.staff and c.source == 'web' for c in rows.values()))
        self.assertTrue(all(c.organization == self.org for c in rows.values()))

    def test_unattributed_saves_are_system(self):
        a = Asset.objects.get(pk=self.a1.pk)
        a.os_name = 'Linux'
        a.save()
        change = AssetChange.objects.get()
        self.assertEqual((change.source, change.changed_by), ('system', None))

    def test_secret_looking_custom_fields_are_never_stored(self):
        a = Asset.objects.get(pk=self.a1.pk)
        a.custom_fields = {'status': 'active', 'admin_password': 'S3cr3tValue!'}
        a.save()
        rows = AssetChange.objects.filter(field='custom_fields.admin_password')
        self.assertEqual([(r.old_value, r.new_value) for r in rows], [('', history.HIDDEN)])  # a change, value hidden
        self.assertFalse(AssetChange.objects.filter(new_value__contains='S3cr3t').exists())
        self.assertEqual(history.compare_state(a)['custom_fields.admin_password'], history.HIDDEN)

    def test_bookkeeping_fields_are_not_changes(self):
        a = Asset.objects.get(pk=self.a1.pk)
        a.firmware_checked_at = timezone.now()
        a.save()
        self.assertEqual(AssetChange.objects.count(), 0)

    def test_history_survives_asset_deletion(self):
        a = Asset.objects.get(pk=self.a2.pk)
        a.model = 'X1'
        a.save()
        a.delete()
        change = AssetChange.objects.get()
        self.assertIsNone(change.asset)
        self.assertEqual(change.asset_name, 'fw-2')

    def test_state_at_undoes_later_changes(self):
        a = Asset.objects.get(pk=self.a1.pk)
        a.manufacturer = 'Beta'
        a.save()
        AssetChange.objects.update(created_at=timezone.now() - timedelta(days=2))
        a.manufacturer = 'Gamma'
        a.save()
        past = history.state_at(a, timezone.now() - timedelta(days=3))
        mid = history.state_at(a, timezone.now() - timedelta(days=1))
        self.assertEqual((past['manufacturer'], mid['manufacturer'], history.state_at(a, timezone.now())['manufacturer']),
                         ('Acme', 'Beta', 'Gamma'))

    def test_web_edit_form_records_the_user(self):
        c = self.client_for()
        resp = c.post(reverse('assets:asset_edit', args=[self.a1.pk]), {
            'name': 'fw-1', 'asset_type': 'firewall', 'manufacturer': 'Edited', 'custom_status': 'active'})
        self.assertEqual(resp.status_code, 302)
        change = AssetChange.objects.get(field='manufacturer')
        self.assertEqual((change.changed_by, change.source), (self.staff, 'web'))


class PagesTests(AssetHistoryBase):
    def test_history_page_lists_changes_and_compares_with_a_moment(self):
        a = Asset.objects.get(pk=self.a1.pk)
        a.manufacturer = 'Beta'
        a._change_actor = self.staff
        a.save()
        c = self.client_for()
        page = c.get(reverse('assets:asset_history', args=[a.pk]))
        self.assertContains(page, 'history-table')
        self.assertContains(page, 'Beta')
        self.assertContains(page, 'hist-staff')
        yesterday = (timezone.now() - timedelta(days=2)).strftime('%Y-%m-%d')
        past = c.get(reverse('assets:asset_history', args=[a.pk]), {'at': yesterday})
        self.assertContains(past, 'history-at-compare')
        bad = c.get(reverse('assets:asset_history', args=[a.pk]), {'at': 'tomorrow-ish'})
        self.assertEqual(bad.status_code, 200)

    def test_history_is_customer_isolated_and_permission_checked(self):
        url = reverse('assets:asset_history', args=[self.a1.pk])
        self.assertEqual(self.client_for(self.other_staff, self.other).get(url).status_code, 404)
        self.assertEqual(Client().get(url).status_code, 302)
        self.assertEqual(self.client_for(self.reader).get(url).status_code, 200)

    def test_compare_two_assets(self):
        resp = self.client_for().get(reverse('assets:asset_compare'), {'a': self.a1.pk, 'b': self.a2.pk})
        self.assertContains(resp, 'compare-table')
        self.assertEqual(resp.context['differences'] > 0, True)
        rows = {r['field']: r for r in resp.context['rows']}
        self.assertFalse(rows['manufacturer']['same'])
        self.assertTrue(rows['asset_type']['same'])

    def test_compare_rejects_other_customers_and_bad_input(self):
        c = self.client_for()
        self.assertEqual(c.get(reverse('assets:asset_compare'), {'a': self.a1.pk, 'b': self.b1.pk}).status_code, 404)
        self.assertEqual(c.get(reverse('assets:asset_compare'), {'a': 'x', 'b': self.a2.pk}).status_code, 404)
        o = self.client_for(self.other_staff, self.other)
        self.assertEqual(o.get(reverse('assets:asset_compare'), {'a': self.a1.pk, 'b': self.a2.pk}).status_code, 404)


class BulkEditTests(AssetHistoryBase):
    url = property(lambda self: reverse('assets:asset_bulk_edit'))

    def post(self, client, step, ids, **fields):
        data = {'step': step, 'ids': ids}
        for name, value in fields.items():
            data[f'use_{name}'] = '1'
            data[f'val_{name}'] = value
        return client.post(self.url, data)

    def test_choose_preview_apply_flow(self):
        c = self.client_for()
        ids = [self.a1.pk, self.a2.pk]
        self.assertContains(self.post(c, 'choose', ids), 'Preview changes')
        preview = c.post(self.url, {'step': 'preview', 'ids': ids, 'use_manufacturer': '1',
                                    'val_manufacturer': 'Shared Co'})
        self.assertContains(preview, 'bulk-preview')
        self.assertEqual(preview.context['changed'], 2)
        self.a1.refresh_from_db()
        self.assertEqual(self.a1.manufacturer, 'Acme')  # a preview changes nothing
        self.assertEqual(AssetChange.objects.count(), 0)
        applied = c.post(self.url, {'step': 'apply', 'ids': ids, 'use_manufacturer': '1',
                                    'val_manufacturer': 'Shared Co'})
        self.assertEqual(applied.status_code, 302)
        self.assertEqual(set(Asset.objects.filter(pk__in=ids).values_list('manufacturer', flat=True)), {'Shared Co'})
        changes = AssetChange.objects.all()
        self.assertEqual({(c_.source, c_.changed_by_id) for c_ in changes}, {('bulk', self.staff.pk)})
        self.assertEqual(len({c_.batch for c_ in changes}), 1)
        logs = AuditLog.objects.filter(object_type='assets.Asset', action='update', description__startswith='Bulk edit')
        self.assertEqual(sorted(logs.values_list('object_id', flat=True)), sorted(ids))

    def test_custom_field_and_boolean_and_date(self):
        c = self.client_for()
        c.post(self.url, {'step': 'apply', 'ids': [self.a1.pk], 'use_custom_fields.status': '1',
                          'val_custom_fields.status': 'spare', 'use_needs_reorder': '1', 'val_needs_reorder': 'true',
                          'use_warranty_expiry': '1', 'val_warranty_expiry': '2030-01-31'})
        self.a1.refresh_from_db()
        self.assertEqual(self.a1.custom_fields['status'], 'spare')
        self.assertTrue(self.a1.needs_reorder)
        self.assertEqual(str(self.a1.warranty_expiry), '2030-01-31')

    def test_invalid_values_are_refused_and_nothing_changes(self):
        c = self.client_for()
        for field, value in (('asset_type', 'not-a-type'), ('warranty_expiry', 'soon'), ('needs_reorder', 'maybe'),
                             ('manufacturer', 'x' * 300)):
            resp = c.post(self.url, {'step': 'apply', 'ids': [self.a1.pk], f'use_{field}': '1', f'val_{field}': value})
            self.assertEqual(resp.status_code, 400, field)
        self.assertEqual(c.post(self.url, {'step': 'apply', 'ids': [self.a1.pk]}).status_code, 400)
        self.assertEqual(AssetChange.objects.count(), 0)

    def test_fields_outside_the_whitelist_are_ignored(self):
        c = self.client_for()
        c.post(self.url, {'step': 'apply', 'ids': [self.a1.pk], 'use_name': '1', 'val_name': 'renamed',
                          'use_organization': '1', 'val_organization': self.other.pk,
                          'use_manufacturer': '1', 'val_manufacturer': 'OK'})
        self.a1.refresh_from_db()
        self.assertEqual((self.a1.name, self.a1.organization_id, self.a1.manufacturer), ('fw-1', self.org.pk, 'OK'))

    def test_other_customers_assets_are_never_touched(self):
        c = self.client_for()
        resp = c.post(self.url, {'step': 'apply', 'ids': [self.a1.pk, self.b1.pk], 'use_manufacturer': '1',
                                 'val_manufacturer': 'Mixed'})
        self.assertEqual(resp.status_code, 302)
        self.b1.refresh_from_db()
        self.assertEqual(self.b1.manufacturer, '')
        only_other = c.post(self.url, {'step': 'apply', 'ids': [self.b1.pk], 'use_manufacturer': '1',
                                       'val_manufacturer': 'Mixed'})
        self.assertEqual(only_other.status_code, 302)
        self.b1.refresh_from_db()
        self.assertEqual(self.b1.manufacturer, '')
        o = self.client_for(self.other_staff, self.other)
        o.post(self.url, {'step': 'apply', 'ids': [self.a2.pk], 'use_manufacturer': '1', 'val_manufacturer': 'Hijack'})
        self.a2.refresh_from_db()
        self.assertEqual(self.a2.manufacturer, 'Zed')

    def test_needs_staff_edit_permission_and_post(self):
        payload = {'step': 'apply', 'ids': [self.a1.pk], 'use_manufacturer': '1', 'val_manufacturer': 'Nope'}
        self.assertEqual(self.client_for(self.customer).post(self.url, payload).status_code, 403)
        self.client_for(self.reader).post(self.url, payload)
        self.assertEqual(self.client_for().get(self.url).status_code, 405)
        self.a1.refresh_from_db()
        self.assertEqual(self.a1.manufacturer, 'Acme')
        self.assertEqual(Client().post(self.url, payload).status_code, 302)

    def test_limits_and_empty_selection(self):
        c = self.client_for()
        self.assertEqual(c.post(self.url, {'step': 'choose'}).status_code, 302)
        too_many = list(range(1, bulk.MAX_ASSETS + 2))
        self.assertEqual(c.post(self.url, {'step': 'choose', 'ids': too_many}).status_code, 302)

    def test_apply_replans_from_stored_rows(self):
        c = self.client_for()
        c.post(self.url, {'step': 'apply', 'ids': [self.a1.pk], 'use_manufacturer': '1', 'val_manufacturer': 'Acme'})
        self.assertEqual(AssetChange.objects.count(), 0)  # already equal: nothing to write

    def test_list_shows_bulk_controls_to_staff_only(self):
        self.assertContains(self.client_for().get(reverse('assets:asset_list')), 'bulk-form')
        self.assertNotContains(self.client_for(self.customer).get(reverse('assets:asset_list')), 'bulk-form')
