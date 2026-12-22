"""customer-directory/1: Clientst0r as the hub (docs/agit8or-connect/kit/docs/CUSTOMER_DIRECTORY.md).

Two installations in one process (connect/tests/base.py): this Clientst0r and
in-memory reference peers that advertise and serve customer-directory/1.
Synthetic company names only.
"""
import json
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from agit8or_connect.reference_peer import ReferencePeer

from .base import CS_BASE, ConnectTestCase

DISCOVER = 'customers:discover'
DIR_URL = CS_BASE + '/connect/v1/customer-directory'


class DirectoryTestCase(ConnectTestCase):
    PEER_SCOPES = ['connection:read', 'customers:read', 'events:publish', DISCOVER]

    def setUp(self):
        super().setUp()
        self.dpeer = ReferencePeer('https://opnmgr.test', self.net, app_type='opnmgr', display_name='OPNMGR lab',
                                   tenants={'account-1': 'Northwind Synthetic', 'account-2': 'Contoso Synthetic',
                                            'account-3': 'Fabrikam Synthetic'}, directory=True)

    # --- helpers -------------------------------------------------------------------
    def import_conn(self, peer=None, share=('account-1', 'account-2')):
        """Clientst0r pairs with a directory peer (initiator) and the peer
        shares ``share`` on that connection."""
        peer = peer or self.dpeer
        conn, pconn = self.pair_outbound(peer, tenant=sorted(peer.tenants)[0])
        conn.refresh_from_db()
        self.assertEqual(conn.state, 'active')
        pconn.directory_ids = list(share)
        return conn, pconn

    def preview(self, conn, user=None):
        from connect import directory
        return directory.preview(conn, user or self.admin)

    def row(self, pv, remote_id):
        return next(r for r in pv.rows if r['id'] == remote_id)

    def apply(self, conn, pv, decisions):
        from connect import directory
        return directory.apply(conn, pv, decisions, self.admin)


class NegotiationTests(DirectoryTestCase):
    def test_both_sides_advertise_and_the_connection_keeps_the_version(self):
        from connect import identity
        self.assertEqual(identity.document()['extensions'].get('customer-directory'), 1)
        conn, _ = self.import_conn()
        self.assertEqual(conn.negotiated_extensions, {'customer-directory': 1})
        self.assertIsNotNone(conn.negotiated_at)

    def test_v1_peer_without_the_extension_negotiates_nothing_and_still_works(self):
        self.PEER_SCOPES = ConnectTestCase.PEER_SCOPES   # the v1 peer does not offer customers:discover
        conn, _ = self.pair_outbound(self.peer)          # default reference peer: no directory
        conn.refresh_from_db()
        self.assertEqual(conn.negotiated_extensions, {})
        pv = self.preview(conn)
        self.assertIn('not negotiated', pv.error)
        self.assertEqual(pv.rows, [])

    def test_scope_is_read_only_and_carries_no_tenant_permission(self):
        from connect import catalog
        sc = catalog.CATALOG.get(DISCOVER)
        self.assertTrue(sc.available)
        self.assertEqual(sc.risk, 'read')
        self.assertEqual(tuple(sc.events), ())


class ImportTests(DirectoryTestCase):
    def test_import_into_an_empty_installation(self):
        from core.models import Organization
        from connect.models import CustomerLink, TenantGrant
        conn, _ = self.import_conn()
        Organization.objects.all().delete()                     # zero customers, zero mappings
        self.assertFalse(TenantGrant.objects.exists())
        pv = self.preview(conn)
        self.assertEqual(pv.error, '')
        self.assertEqual(sorted(r['id'] for r in pv.rows), ['account-1', 'account-2'])
        self.assertTrue(all(r['action'] == 'new' and r['suggestions'] == [] for r in pv.rows))
        out = self.apply(conn, pv, [{'key': r['key'], 'action': 'create'} for r in pv.rows])
        self.assertEqual(out['applied'], 2)
        self.assertEqual(sorted(Organization.objects.values_list('name', flat=True)),
                         ['Contoso Synthetic', 'Northwind Synthetic'])
        self.assertEqual(CustomerLink.objects.filter(connection=conn, origin='created').count(), 2)
        # Creating a company never grants operational access.
        self.assertFalse(TenantGrant.objects.exists())

    def test_only_explicitly_shared_customers_are_visible(self):
        conn, pconn = self.import_conn(share=('account-2',))
        pv = self.preview(conn)
        self.assertEqual([r['id'] for r in pv.rows], ['account-2'])
        pconn.directory_ids = []
        self.assertEqual(self.preview(conn).rows, [])

    def test_peer_that_did_not_grant_the_scope_is_refused(self):
        conn, pconn = self.import_conn()
        pconn.inbound_scopes = [s for s in pconn.inbound_scopes if s != DISCOVER]
        pv = self.preview(conn)
        self.assertIn('customers:discover', pv.error)
        self.assertEqual(pv.rows, [])

    def test_every_row_starts_at_skip_and_name_matches_are_only_suggestions(self):
        from core.models import Organization
        from connect.models import CustomerLink
        Organization.objects.create(name='Northwind Synthetic, LLC', slug='nw-llc')
        conn, _ = self.import_conn()
        pv = self.preview(conn)
        row = self.row(pv, 'account-1')
        self.assertEqual(row['action'], 'new')
        # The pairing's existing operational mapping (account-1 ↔ Acme) is offered first, then the
        # similar name; both are suggestions only.
        self.assertEqual([(s['confidence'], s['org_id']) for s in row['suggestions']],
                         [('mapped', self.org_a.pk), ('medium', Organization.objects.get(slug='nw-llc').pk)])
        out = self.apply(conn, pv, [{'key': row['key'], 'action': 'skip'}])
        self.assertEqual(out['applied'], 0)
        self.assertFalse(CustomerLink.objects.exists())

    def test_link_existing_company_keeps_its_name(self):
        from connect.models import CustomerLink
        conn, _ = self.import_conn()
        pv = self.preview(conn)
        row = self.row(pv, 'account-1')
        out = self.apply(conn, pv, [{'key': row['key'], 'action': 'link', 'local_id': str(self.org_b.pk)}])
        self.assertEqual(out['applied'], 1)
        self.org_b.refresh_from_db()
        self.assertEqual(self.org_b.name, 'Beta Customer')
        link = CustomerLink.objects.get(connection=conn)
        self.assertEqual((link.organization_id, link.origin, link.remote_id), (self.org_b.pk, 'linked', 'account-1'))
        self.assertEqual(self.row(self.preview(conn), 'account-1')['action'], 'unchanged')

    def test_identical_names_belonging_to_different_customers(self):
        from core.models import Organization
        from connect.models import CustomerLink
        self.dpeer.tenants.update({'account-1': 'Same Name Synthetic', 'account-2': 'Same Name Synthetic'})
        conn, _ = self.import_conn()
        pv = self.preview(conn)
        a, b = self.row(pv, 'account-1'), self.row(pv, 'account-2')
        out = self.apply(conn, pv, [{'key': a['key'], 'action': 'create'}, {'key': b['key'], 'action': 'create'}])
        self.assertEqual((out['applied'], out['name_taken']), (1, 1))     # never merged into one company
        pv = self.preview(conn)
        b = self.row(pv, 'account-2')
        self.assertTrue(b['name_taken'])
        # The same-named company is already linked on this connection, so it is not offered again.
        self.assertNotIn('high', [s['confidence'] for s in b['suggestions']])
        out = self.apply(conn, pv, [{'key': b['key'], 'action': 'create', 'local_name': 'Same Name Synthetic (East)'}])
        self.assertEqual(out['applied'], 1)
        self.assertEqual(Organization.objects.filter(name__startswith='Same Name Synthetic').count(), 2)
        self.assertEqual(CustomerLink.objects.filter(connection=conn).values('organization').distinct().count(), 2)
        # A deliberate local name is not a local edit: both rows are unchanged.
        self.assertEqual(sorted(r['action'] for r in self.preview(conn).rows), ['unchanged', 'unchanged'])

    def test_repeated_imports_create_no_duplicates(self):
        from core.models import Organization
        from connect import directory
        conn, _ = self.import_conn()
        pv = self.preview(conn)
        decisions = [{'key': r['key'], 'action': 'create'} for r in pv.rows]
        self.apply(conn, pv, decisions)
        before = Organization.objects.count()
        with self.assertRaises(directory.DirectoryError):          # the same preview again
            self.apply(conn, pv, decisions)
        pv2 = self.preview(conn)
        self.assertEqual({r['action'] for r in pv2.rows}, {'unchanged'})
        # A retried decision carrying the old review digest is stale, not a second company.
        pv2.rows = [dict(r, review=old['review'], action='new') for r, old in zip(pv2.rows, pv.rows)]
        pv2.save()
        out = self.apply(conn, pv2, decisions)
        self.assertEqual((out['applied'], out['stale']), (0, 2))
        self.assertEqual(Organization.objects.count(), before)

    def test_concurrent_imports_of_the_same_batch(self):
        """Two administrators review the same batch; the second apply finds
        the links the first wrote (locked connection, links re-read) and
        writes nothing."""
        from core.models import Organization
        from connect.models import CustomerLink
        conn, _ = self.import_conn()
        pv_a, pv_b = self.preview(conn), self.preview(conn, self.admin2)
        dec = lambda pv: [{'key': r['key'], 'action': 'create'} for r in pv.rows]   # noqa: E731
        self.assertEqual(self.apply(conn, pv_a, dec(pv_a))['applied'], 2)
        out = self.apply(conn, pv_b, dec(pv_b))
        self.assertEqual((out['applied'], out['stale']), (0, 2))
        self.assertEqual(CustomerLink.objects.count(), 2)
        self.assertEqual(Organization.objects.filter(name__endswith='Synthetic').count(), 2)

    def test_concurrent_insert_of_the_same_link_rolls_back_the_company(self):
        """A concurrent writer that commits the same link first: the unique
        link key refuses ours and the company created with it is rolled back."""
        from core.models import Organization
        from connect import directory
        from connect.models import CustomerLink
        conn, _ = self.import_conn(share=('account-1',))
        pv = self.preview(conn)
        row = pv.rows[0]
        real = directory._links

        def racing(c, lock=False):
            out = real(c, lock)
            if lock and not CustomerLink.objects.filter(link_key=row['key']).exists():
                CustomerLink.objects.create(link_key=row['key'], owner_id='x', connection=c, peer_installation='x',
                                            remote_id='other-id', organization=self.org_a, last_label='x',
                                            local_name_at_sync='x')
            return out
        with mock.patch('connect.directory._links', racing):
            out = self.apply(conn, pv, [{'key': row['key'], 'action': 'create'}])
        self.assertEqual((out['applied'], out['stale']), (0, 1))
        self.assertFalse(Organization.objects.filter(name='Northwind Synthetic').exists())

    def test_rename_is_offered_and_applied_only_on_approval(self):
        from connect.models import CustomerLink
        conn, _ = self.import_conn(share=('account-1',))
        pv = self.preview(conn)
        self.apply(conn, pv, [{'key': pv.rows[0]['key'], 'action': 'create'}])
        self.dpeer.tenants['account-1'] = 'Northwind Synthetic Holdings'
        pv = self.preview(conn)
        row = pv.rows[0]
        self.assertEqual(row['action'], 'rename')
        link = CustomerLink.objects.get(connection=conn)
        self.assertEqual(link.organization.name, 'Northwind Synthetic')     # nothing changed yet
        self.apply(conn, pv, [{'key': row['key'], 'action': 'rename'}])
        link.refresh_from_db()
        self.assertEqual((link.organization.name, link.last_label), ('Northwind Synthetic Holdings',) * 2)

    def test_conflicting_edits_need_a_decision(self):
        from connect.models import CustomerLink
        conn, _ = self.import_conn(share=('account-1',))
        pv = self.preview(conn)
        self.apply(conn, pv, [{'key': pv.rows[0]['key'], 'action': 'create'}])
        link = CustomerLink.objects.get(connection=conn)
        link.organization.name = 'Northwind (local edit)'
        link.organization.save()
        self.dpeer.tenants['account-1'] = 'Northwind (remote edit)'
        pv = self.preview(conn)
        row = pv.rows[0]
        self.assertEqual(row['action'], 'conflict')
        out = self.apply(conn, pv, [{'key': row['key'], 'action': 'rename'}])   # not allowed on a conflict
        self.assertEqual(out['applied'], 0)
        pv = self.preview(conn)
        self.apply(conn, pv, [{'key': pv.rows[0]['key'], 'action': 'keep_local'}])
        self.assertEqual(self.preview(conn).rows[0]['action'], 'kept')
        link.refresh_from_db()
        self.assertEqual(link.organization.name, 'Northwind (local edit)')
        self.dpeer.tenants['account-1'] = 'Northwind (second remote edit)'
        pv = self.preview(conn)
        self.assertEqual(pv.rows[0]['action'], 'conflict')
        self.apply(conn, pv, [{'key': pv.rows[0]['key'], 'action': 'take_remote'}])
        link.refresh_from_db()
        self.assertEqual(link.organization.name, 'Northwind (second remote edit)')
        self.assertEqual(self.preview(conn).rows[0]['action'], 'unchanged')

    def test_a_company_no_longer_shared_is_kept(self):
        from core.models import Organization
        conn, pconn = self.import_conn(share=('account-1',))
        pv = self.preview(conn)
        self.apply(conn, pv, [{'key': pv.rows[0]['key'], 'action': 'create'}])
        pconn.directory_ids = []
        pv = self.preview(conn)
        self.assertEqual([r['action'] for r in pv.rows], ['not_shared'])
        self.assertTrue(Organization.objects.filter(name='Northwind Synthetic').exists())

    def test_revoked_connection_stops_preview_and_apply(self):
        from core.models import Organization
        from connect import directory, lifecycle
        conn, _ = self.import_conn()
        pv = self.preview(conn)
        lifecycle.revoke(conn, self.admin)
        conn.refresh_from_db()
        self.assertNotEqual(conn.state, 'active')
        with self.assertRaises(directory.DirectoryError):
            self.apply(conn, pv, [{'key': r['key'], 'action': 'create'} for r in pv.rows])
        self.assertFalse(Organization.objects.filter(name__endswith='Synthetic').exists())
        self.assertNotEqual(self.preview(conn).error, '')

    def test_offline_peer_is_recorded_and_recovers(self):
        conn, _ = self.import_conn()
        from agit8or_connect import discovery
        origin = discovery.origin('https://opnmgr.test/')
        self.net.down.add(origin)
        pv = self.preview(conn)
        self.assertNotEqual(pv.error, '')
        conn.refresh_from_db()
        self.assertEqual(conn.directory_last_error, pv.error)
        self.net.down.discard(origin)
        from connect import client
        client.clear_cache()
        pv = self.preview(conn)
        self.assertEqual(pv.error, '')
        conn.refresh_from_db()
        self.assertEqual(conn.directory_last_error, '')

    def test_failure_inside_the_write_rolls_back_company_and_link(self):
        from core.models import Organization
        from connect.models import CustomerLink
        conn, _ = self.import_conn(share=('account-1',))
        pv = self.preview(conn)
        real = __import__('connect.audit_log', fromlist=['record']).record

        def failing(op, *a, **kw):
            if op == 'directory.create':
                raise RuntimeError('audit store down')
            return real(op, *a, **kw)
        with mock.patch('connect.directory.audit_log.record', failing):
            with self.assertRaises(RuntimeError):
                self.apply(conn, pv, [{'key': pv.rows[0]['key'], 'action': 'create'}])
        self.assertFalse(Organization.objects.filter(name='Northwind Synthetic').exists())
        self.assertFalse(CustomerLink.objects.exists())

    def test_audit_entries_carry_counts_not_names(self):
        from connect.models import ConnectAuditEvent
        conn, _ = self.import_conn()
        pv = self.preview(conn)
        self.apply(conn, pv, [{'key': r['key'], 'action': 'create'} for r in pv.rows])
        blob = json.dumps(list(ConnectAuditEvent.objects.filter(operation__startswith='directory.')
                               .values('detail', 'tenant')))
        self.assertIn('"applied": 2', blob)
        self.assertNotIn('Synthetic', blob)


class MultipleInstallationsTests(DirectoryTestCase):
    def test_same_remote_id_from_two_installations_stays_separate(self):
        from connect import hub
        from connect.models import CustomerLink
        st0r = ReferencePeer('https://st0r.test', self.net, app_type='st0r', display_name='St0r lab',
                             tenants={'account-1': 'Northwind Synthetic'}, directory=True)
        c1, _ = self.import_conn(share=('account-1',))
        c2, _ = self.import_conn(st0r, share=('account-1',))
        pv1 = self.preview(c1)
        self.apply(c1, pv1, [{'key': pv1.rows[0]['key'], 'action': 'create'}])
        pv2 = self.preview(c2)
        row = pv2.rows[0]
        self.assertNotEqual(row['key'], pv1.rows[0]['key'])            # keyed by installation + connection
        self.assertEqual(row['action'], 'new')
        high = [s for s in row['suggestions'] if s['confidence'] == 'high']   # a suggestion, not a merge
        self.assertEqual(len(high), 1)
        org_id = high[0]['org_id']
        self.apply(c2, pv2, [{'key': row['key'], 'action': 'link', 'local_id': str(org_id)}])
        self.assertEqual(CustomerLink.objects.filter(organization_id=org_id).count(), 2)
        data = hub.organization_rows([org_id])[0]
        self.assertEqual({c['app']: len(c['entries']) for c in data['cells']}, {'rem0te': 0, 'opnmgr': 1, 'st0r': 1})
        self.assertEqual({h['state'] for h in data['health_list']}, {'not_reported'})


class ExportTests(DirectoryTestCase):
    SCOPES = ['connection:read', 'customers:read', 'events:publish', DISCOVER]

    def setUp(self):
        super().setUp()
        self.ipeer = ReferencePeer('https://rmm2.test', self.net, app_type='rem0te', display_name='Rem0te lab',
                                   tenants={'cust-1': 'Peer One'}, directory=True)
        self.pconn, self.conn = self.pair_inbound(self.ipeer)

    def fetch(self):
        r = self.ipeer.call(self.pconn.id, 'GET', DIR_URL)
        return r.status, json.loads(r.body or b'{}'), r.headers

    def test_empty_by_default_and_no_store(self):
        self.conn.refresh_from_db()
        self.assertEqual(self.conn.negotiated_extensions, {'customer-directory': 1})
        status, body, headers = self.fetch()
        self.assertEqual((status, body), (200, {'customers': []}))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')

    def test_only_selected_active_organizations_with_id_and_name(self):
        from core.models import Organization
        from connect import directory
        hidden = Organization.objects.create(name='Hidden Synthetic', slug='hidden-s')
        directory.set_export_selection(self.conn, [self.org_a.pk, self.org_b.pk], self.admin)
        Organization.objects.filter(pk=self.org_b.pk).update(is_active=False)
        status, body, _ = self.fetch()
        self.assertEqual(status, 200)
        self.assertEqual(body, {'customers': [{'id': f'org-{self.org_a.pk}', 'label': 'Acme Customer'}]})
        self.assertNotIn(str(hidden.pk), json.dumps(body))

    def test_scope_is_required(self):
        from connect.models import Connection
        Connection.objects.filter(pk=self.conn.pk).update(
            inbound_scopes=[s for s in self.conn.inbound_scopes if s != DISCOVER])
        status, body, _ = self.fetch()
        self.assertEqual(status, 403)

    def test_negotiation_is_required(self):
        from connect.models import Connection
        Connection.objects.filter(pk=self.conn.pk).update(negotiated_extensions={})
        status, _, _ = self.fetch()
        self.assertEqual(status, 403)

    def test_revoked_connection_is_refused(self):
        from agit8or_connect.errors import ConnectError
        from connect import lifecycle
        lifecycle.revoke(self.conn, self.admin)
        # Revocation removes the connection's source rules, so even the token
        # request is refused before any directory data is read.
        with self.assertRaises(ConnectError) as cm:
            self.fetch()
        self.assertIn(cm.exception.status, (401, 403))

    def test_unauthenticated_request_is_refused(self):
        r = self.net.request('GET', DIR_URL, {}, b'')
        self.assertIn(r.status, (401, 403))          # default-deny source layer answers first
        self.assertNotIn(b'customers', r.body)

    def test_selection_limits_and_no_bounce(self):
        from core.models import Organization
        from connect import directory
        from connect.models import CustomerLink
        with self.assertRaises(directory.DirectoryError):
            directory.set_export_selection(self.conn, list(range(1, 502)), self.admin)
        CustomerLink.objects.create(link_key='k' * 64, owner_id='x', connection=self.conn, peer_installation='x',
                                    remote_id='cust-1', organization=self.org_b, last_label='Peer One',
                                    local_name_at_sync='Beta Customer')
        with self.assertRaises(directory.DirectoryError):
            directory.set_export_selection(self.conn, [self.org_b.pk], self.admin)
        self.assertEqual(Organization.objects.filter(pk=self.org_b.pk).count(), 1)

    def test_granting_discover_after_pairing_needs_the_negotiated_extension(self):
        from connect import permissions
        from connect.models import Connection
        Connection.objects.filter(pk=self.conn.pk).update(
            inbound_scopes=['connection:read', 'customers:read', 'events:publish'],
            peer_requested_scopes=['connection:read', 'customers:read', 'events:publish'])
        self.conn.refresh_from_db()
        permissions.propose(self.conn, scopes=['connection:read', 'customers:read', 'events:publish', DISCOVER],
                            grants=[(g.organization_id, g.remote_tenant_id, g.scopes)
                                    for g in self.conn.tenant_grants.filter(active=True)], user=self.admin)
        Connection.objects.filter(pk=self.conn.pk).update(negotiated_extensions={})
        self.conn.refresh_from_db()
        with self.assertRaises(permissions.PermissionChangeRefused):
            permissions.propose(self.conn, scopes=['connection:read', 'customers:read', 'events:publish',
                                                   DISCOVER],
                                grants=[(g.organization_id, g.remote_tenant_id, g.scopes)
                                        for g in self.conn.tenant_grants.filter(active=True)], user=self.admin)


class WizardUiTests(DirectoryTestCase):
    def test_pages_render_and_apply_from_the_browser(self):
        from connect.models import CustomerLink, DirectoryPreview
        conn, _ = self.import_conn()
        base = reverse('connect:directory', args=[conn.pk])
        for path in ('', 'import/', 'offer/', 'settings/'):
            self.assertEqual(self.ui.get(base + path).status_code, 200, path)
        self.assertEqual(self.ui.get(reverse('connect:hub')).status_code, 200)
        r = self.ui.post(base + 'import/', {'op': 'fetch'})
        self.assertEqual(r.status_code, 302)
        pv = DirectoryPreview.objects.get(connection=conn)
        page = self.ui.get(base + f'import/?preview={pv.pk}&view=all')
        self.assertContains(page, 'Northwind Synthetic')
        row = self.row(pv, 'account-1')
        post = {'op': 'apply', 'preview': str(pv.pk), 'key': [r['key'] for r in pv.rows],
                f'action_{row["key"]}': 'create'}
        self.ui.post(base + 'import/', post)                      # not confirmed: nothing happens
        self.assertFalse(CustomerLink.objects.exists())
        post['confirm'] = 'yes'
        self.ui.post(base + 'import/', post)
        self.assertEqual(CustomerLink.objects.get().remote_id, 'account-1')
        r = self.ui.get(reverse('connect:hub_org', args=[CustomerLink.objects.get().organization_id]))
        self.assertContains(r, 'Not reported')

    def test_user_without_connection_permissions_is_refused(self):
        from connect.models import DirectoryPreview
        conn, _ = self.import_conn()
        plain = User.objects.create_user('tech1', 't1@example.test', 'pw-Tech-1!x')
        c = Client()
        c.force_login(plain)
        base = reverse('connect:directory', args=[conn.pk])
        for path in ('', 'import/', 'offer/', 'settings/'):
            self.assertEqual(c.get(base + path).status_code, 403, path)
        self.assertEqual(c.post(base + 'import/', {'op': 'fetch'}).status_code, 403)
        self.assertEqual(c.get(reverse('connect:hub')).status_code, 403)
        self.assertFalse(DirectoryPreview.objects.exists())


class ScheduledPreviewTests(DirectoryTestCase):
    def test_scheduled_preview_fetches_but_never_applies(self):
        from django.core.management import call_command
        from django.utils import timezone
        from connect.models import Connection, CustomerLink, DirectoryPreview
        conn, _ = self.import_conn()
        Connection.objects.filter(pk=conn.pk).update(directory_preview_hours=6,
                                                     directory_next_preview_at=timezone.now())
        call_command('connect_directory_previews', stdout=__import__('io').StringIO())
        pv = DirectoryPreview.objects.get(connection=conn)
        self.assertEqual((pv.kind, pv.counts.get('new')), ('scheduled', 2))
        self.assertIsNone(pv.applied_at)
        self.assertFalse(CustomerLink.objects.exists())
        conn.refresh_from_db()
        self.assertGreater(conn.directory_next_preview_at, timezone.now())
        call_command('connect_directory_previews', stdout=__import__('io').StringIO())
        self.assertEqual(DirectoryPreview.objects.count(), 1)          # not due again yet
