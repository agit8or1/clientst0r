"""Prepared, not advertised: msp-company/1, msp-site/1, msp-contact/1 receive path (79.75).

The contracts are proposals (docs/agit8or-connect/proposals). These tests use the
draft schemas and the proposal fixtures beside them; the end-to-end test
turns the capability on only inside the test (``OFFERED`` patched), as a
future release would after the contracts exist upstream.
"""
import json
from pathlib import Path
from unittest import mock

from django.conf import settings

from .test_hub_profiles import ProfileTestCase

EXAMPLES = Path(settings.BASE_DIR) / 'docs' / 'agit8or-connect' / 'proposals' / 'examples'


def fixture(kind, name):
    return json.loads((EXAMPLES / kind / name).read_text())


class DraftSchemaTests(ProfileTestCase):
    def test_valid_fixtures_validate_and_unknown_members_are_dropped(self):
        from connect import msp_contracts
        for name in ('company.json', 'site.json', 'contact.json'):
            fx = fixture('valid', name)
            kind = msp_contracts.TYPES[fx['type']][1]
            data, errors = msp_contracts.validate(kind, dict(fx['data'], **{'pass' + 'word': 'synthetic'}))
            self.assertEqual(errors, [], name)
            self.assertNotIn('password', data)

    def test_invalid_fixtures_are_refused(self):
        from connect import msp_contracts
        for path in sorted((EXAMPLES / 'invalid').glob('*.json')):
            fx = json.loads(path.read_text())
            _, errors = msp_contracts.validate(msp_contracts.TYPES[fx['type']][1], fx['data'])
            self.assertTrue(errors, path.name)

    def test_nothing_is_advertised_or_handled(self):
        from connect import identity, msp_contracts
        self.assertEqual(msp_contracts.OFFERED, frozenset())
        ext = identity.document()['extensions']
        for name in ('msp-company', 'msp-site', 'msp-contact'):
            self.assertNotIn(name, ext)
        self.conn.negotiated_extensions = dict(self.conn.negotiated_extensions, **{'msp-company': 1})
        self.assertFalse(msp_contracts.handles(self.conn, 'msp.company.snapshot'))


class MapperBase(ProfileTestCase):
    def setUp(self):
        super().setUp()
        from connect.models import CustomerLink
        self.link = CustomerLink.objects.create(
            link_key='c' * 64, owner_id='me', connection=self.conn, peer_installation=self.conn.remote_installation_id,
            remote_id='cust-1', organization=self.org_a, last_label='Acme Customer',
            local_name_at_sync=self.org_a.name)
        self.grant = self.conn.tenant_grants.get()

    def apply(self, name, **changes):
        from django.db import transaction

        from connect import msp_contracts
        fx = fixture('valid', name)
        kind = msp_contracts.TYPES[fx['type']][1]
        data, errors = msp_contracts.validate(kind, dict(fx['data'], **changes))
        self.assertEqual(errors, [])
        with transaction.atomic():
            return msp_contracts.apply_snapshot(self.conn, self.grant, kind, data)


class MapperTests(MapperBase):
    def test_company_fills_empty_fields_and_never_overwrites_hub_fields(self):
        from connect.models import SyncConflict
        self.org_a.phone = '+1 555 9999'
        self.org_a.save(update_fields=['phone'])
        self.assertEqual(self.apply('company.json'), 'applied')
        self.org_a.refresh_from_db()
        self.assertEqual((self.org_a.legal_name, self.org_a.city, self.org_a.website),
                         ('Acme Customer LLC', 'Springfield', 'https://acme.example'))
        self.assertEqual(self.org_a.phone, '+1 555 9999')                        # hub keeps it
        c = SyncConflict.objects.get(kind='field', field='phone')
        self.assertEqual((c.local_value, c.peer_value), ('+1 555 9999', '+1 555 0100'))
        self.assertEqual(self.apply('company.json', revision=2), 'applied')    # same value again: one conflict
        self.assertEqual(SyncConflict.objects.filter(kind='field', field='phone').count(), 1)

    def test_status_is_never_applied(self):
        self.apply('company.json', status='inactive')
        self.org_a.refresh_from_db()
        self.assertTrue(getattr(self.org_a, 'is_active', True))

    def test_revision_order(self):
        from connect.models import SyncConflict
        self.assertEqual(self.apply('company.json', revision=5), 'applied')
        self.assertEqual(self.apply('company.json', revision=5), 'unchanged')
        self.assertEqual(self.apply('company.json', revision=4), 'stale')
        self.assertEqual(self.apply('company.json', revision=5, phone='+1 555 0000'), 'conflict')
        self.assertTrue(SyncConflict.objects.filter(kind='revision', schema='msp.company/1').exists())

    def test_peer_authority_applies_unless_edited_here(self):
        from connect import msp_contracts
        from connect.models import MspRecordLink
        self.apply('company.json')
        link = MspRecordLink.objects.get(kind='company')
        link.field_authority = {'phone': 'peer'}
        link.save()
        self.assertEqual(msp_contracts.decide('peer', 'b', 'a', 'a'), 'apply')
        self.apply('company.json', revision=2, phone='+1 555 0200')
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.phone, '+1 555 0200')
        self.org_a.phone = '+1 555 0300'                                         # edited here
        self.org_a.save(update_fields=['phone'])
        self.apply('company.json', revision=3, phone='+1 555 0400')
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.phone, '+1 555 0300')

    def test_company_must_be_linked_to_the_granted_customer(self):
        from agit8or_connect.errors import ConnectError
        from connect.models import CustomerLink
        with self.assertRaises(ConnectError):
            self.apply('company.json', company_id='cust-unknown')
        CustomerLink.objects.filter(pk=self.link.pk).update(organization=self.org_b)
        with self.assertRaises(ConnectError):
            self.apply('company.json')

    def test_site_is_pending_until_confirmed_then_synchronized(self):
        from connect import msp_contracts, sync_review
        from connect.models import MspRecordLink, SyncConflict
        from locations.models import Location
        self.assertEqual(self.apply('site.json'), 'pending')
        self.assertFalse(Location.objects.exists())
        link = MspRecordLink.objects.get(kind='site')
        elsewhere = Location.objects.create(organization=self.org_b, name='B', street_address='x', city='y',
                                            postal_code='1')
        with self.assertRaises(sync_review.Refused):
            msp_contracts.confirm_record(link.pk, self.admin, local_id=elsewhere.pk)   # other customer
        link, _ = msp_contracts.confirm_record(link.pk, self.admin, create=True)
        loc = Location.objects.get(pk=link.local_id)
        self.assertEqual((loc.organization_id, loc.name, loc.city, loc.phone), (self.org_a.pk, 'Head office',
                                                                                'Springfield', '+1 555 0101'))
        self.assertEqual(self.apply('site.json', revision=2, phone='+1 555 0999'), 'applied')
        c = SyncConflict.objects.get(record_link=link, field='phone')
        sync_review.resolve(c.pk, 'keep_local', self.admin)
        self.apply('site.json', revision=3, phone='+1 555 0999')                 # acknowledged: not raised again
        self.assertEqual(SyncConflict.objects.filter(record_link=link, field='phone').count(), 1)
        loc.refresh_from_db()
        self.assertEqual(loc.phone, '+1 555 0101')

    def test_accept_peer_resolves_a_field_conflict(self):
        from connect import sync_review
        from connect.models import SyncConflict
        self.org_a.legal_name = 'Old Legal'
        self.org_a.save(update_fields=['legal_name'])
        self.apply('company.json')
        c = SyncConflict.objects.get(field='legal_name')
        sync_review.resolve(c.pk, 'accept_peer', self.admin)
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.legal_name, 'Acme Customer LLC')

    def test_contact_mapping(self):
        from assets.models import Contact
        from connect import msp_contracts
        from connect.models import MspRecordLink
        self.assertEqual(self.apply('contact.json'), 'pending')
        link, _ = msp_contracts.confirm_record(MspRecordLink.objects.get(kind='contact').pk, self.admin, create=True)
        ct = Contact.objects.get(pk=link.local_id)
        self.assertEqual((ct.first_name, ct.last_name, ct.title, ct.email),
                         ('Pat', 'Example', 'Office manager', 'pat@acme.example'))


class ReceivePathTests(MapperBase):
    """End to end over a signed event, with the capability turned on for the test only."""

    def _on(self):
        from connect.models import Connection
        neg = dict(self.conn.negotiated_extensions, **{'msp-company': 1, 'msp-contact': 1})
        Connection.objects.filter(pk=self.conn.pk).update(negotiated_extensions=neg)
        return mock.patch('connect.msp_contracts.OFFERED', frozenset({'msp-company', 'msp-contact'}))

    def test_company_snapshot_end_to_end_and_replay(self):
        fx = fixture('valid', 'company.json')
        env = {'type': fx['type'], 'data': fx['data']}
        eid = '7d1f1b0e-5a52-4c1e-9d0f-0000000000f1'
        with self._on():
            status, body = self.send(env, event_id=eid)
            self.assertEqual((status, body.get('outcome')), (200, 'applied'), body)
            self.assertEqual(self.send(env, event_id=eid)[1]['status'], 'duplicate')
            self.assertEqual(self.send(env)[1]['outcome'], 'unchanged')
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.legal_name, 'Acme Customer LLC')

    def test_not_negotiated_is_refused(self):
        fx = fixture('valid', 'company.json')
        status, _ = self.send({'type': fx['type'], 'data': fx['data']})
        self.assertEqual(status, 403)
        self.org_a.refresh_from_db()
        self.assertEqual(self.org_a.legal_name, '')

    def test_contacts_need_contacts_read(self):
        from assets.models import Contact
        from connect.models import MspRecordLink
        fx = fixture('valid', 'contact.json')
        with self._on():
            status, _ = self.send({'type': fx['type'], 'data': fx['data']})
        self.assertEqual(status, 403)
        self.assertFalse(MspRecordLink.objects.filter(kind='contact').exists())
        self.assertFalse(Contact.objects.exists())
        self.grant.scopes = list(self.grant.scopes) + ['contacts:read']
        self.grant.save(update_fields=['scopes'])
        with self._on():
            status, body = self.send({'type': fx['type'], 'data': fx['data']})
        self.assertEqual((status, body.get('outcome')), (200, 'pending'), body)
