"""Search: aliases, full-text matching, nested folders, related records and
the permission rules on all of them (113.25–113.30).

core/search_aliases.py, core/search_fulltext.py, core/search_folders.py,
core/search_related.py, core.search_views.SearchScope, core.palette.search.

What must hold:

* the alias list is well formed and symmetric; ticket number short forms
  resolve; customer initials find the customer;
* every word of a query matches anywhere in a document or KB body, a ticket
  subject or description, or an asset field (FTS5 when the database has it,
  word-by-word otherwise), and an exact name still ranks first;
* the FTS5 index follows inserts, updates and deletes (triggers) and is
  re-created when a table rebuild dropped its triggers;
* documents in nested folders are found by name, folder name and folder
  path, and the result shows the path;
* results list related tickets, assets, documents and the Customer 360 page;
* a user without access to a record gets neither the result, nor a count
  that includes it, nor a snippet or related link naming it; internal-only
  blocks never match or leak to customers; the vault never gets a snippet;
* the number of queries does not grow with the number of rows.
"""
import re
import time

from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Membership, Role
from assets.models import Asset, Relationship
from core import search_aliases, search_fulltext
from core.models import Organization
from docs.models import Document, DocumentCategory
from psa.models import Queue, Ticket, TicketKBLink, TicketPriority, TicketStatus, TicketType
from psa.tests._base import _enable_psa_for, _enable_psa_global, _make_msp_tech, _setup_seed
from vault.models import Password

TEST_MIDDLEWARE = [
    m for m in django_settings.MIDDLEWARE
    if 'Enforce2FAMiddleware' not in m and 'AxesMiddleware' not in m
]
SECRET = 'S3cr3t-quokka-zz'


def _no_portal(org):
    from psa.models import ClientPSASettings
    cps, _ = ClientPSASettings.objects.get_or_create(organization=org)
    if hasattr(cps, 'portal_enabled'):
        cps.portal_enabled = False
        cps.save()


class AliasListTests(TestCase):

    def test_groups_are_lower_case_unique_and_symmetric(self):
        seen = set()
        for group in search_aliases.ALIAS_GROUPS:
            self.assertGreater(len(group), 1, group)
            self.assertEqual(len(group), len(set(group)), group)
            for member in group:
                self.assertEqual(member, member.strip().casefold(), member)
                self.assertNotIn(member, seen, f'{member} is in two groups')
                seen.add(member)
            for a in group:
                for b in group:
                    if a != b:
                        self.assertIn(b, search_aliases.expand(a))
                        self.assertIn(a, search_aliases.expand(b))

    def test_common_abbreviations(self):
        self.assertIn('password', search_aliases.expand('pw'))
        self.assertIn('credential', search_aliases.expand('PW'))
        self.assertIn('firewall', search_aliases.expand('fw'))
        self.assertIn('domain controller', search_aliases.expand('dc'))
        self.assertIn('dc', search_aliases.expand('Domain Controller'))
        self.assertEqual(search_aliases.expand('zzqq'), ())

    def test_ticket_number_forms(self):
        for form in ('#123', 'T-123', 't123', 'ticket 123', 'Ticket #123', 'PSA-123', '123', '000123'):
            self.assertEqual(search_aliases.ticket_number(form), 123, form)
            self.assertEqual(search_aliases.ticket_number_suffix(form), '-000123', form)
        for form in ('firewall', '#', 'T-', '1234567', 'PSA-2026-000123', '#0'):
            self.assertIsNone(search_aliases.ticket_number(form), form)

    def test_match_expression_quotes_every_word(self):
        expr = search_fulltext.match_expression('fw "rules" OR x')
        self.assertIn('"fw"*', expr)
        self.assertIn('"firewall"*', expr)
        self.assertNotIn(' OR x', expr.replace('"x"*', ''))
        self.assertIsNone(search_fulltext.match_expression('!!'))

    def test_snippet_is_plain_text_around_the_match(self):
        body = '<p>' + 'lorem ipsum ' * 30 + 'the <b>VLAN</b> trunk on port 24 ' + 'dolor ' * 30 + '</p>'
        parts = search_fulltext.snippet(body, 'vlan')
        text = search_fulltext.snippet_text(parts)
        self.assertIn('VLAN trunk', text)
        self.assertNotIn('<', text)
        self.assertTrue(text.startswith('… '))
        self.assertIn(('VLAN', True), parts)
        self.assertEqual(search_fulltext.snippet('nothing here', 'vlan'), [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class SearchBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        _setup_seed()
        _enable_psa_global()
        cls.a = Organization.objects.create(name='Quokka Widget Co', slug='qk-a')
        cls.b = Organization.objects.create(name='Bravo Other', slug='qk-b')
        for org in (cls.a, cls.b):
            _enable_psa_for(org)
            _no_portal(org)
        cls.su = User.objects.create_superuser('qk_root', 'root@msp.test', 'pw-qk-123')
        cls.tech = _make_msp_tech(User.objects.create_user('qk_tech', 'tech@msp.test', 'pw-qk-123'))
        # A technician limited to customer A (membership boundary).
        cls.tech_a = _make_msp_tech(User.objects.create_user('qk_tech_a', 'ta@msp.test', 'pw-qk-123'))
        profile = cls.tech_a.profile
        profile.client_scope = 'selected'
        profile.save()
        profile.scope_organizations.set([cls.a])
        cls.cust_a = User.objects.create_user('qk_cust', 'c@a.test', 'pw-qk-123')
        Membership.objects.create(user=cls.cust_a, organization=cls.a, role=Role.OWNER, is_active=True)

        # Nested folders at A: Network / Firewalls / Site A
        net = DocumentCategory.objects.create(organization=cls.a, name='Network', slug='network')
        fws = DocumentCategory.objects.create(organization=cls.a, name='Firewalls', slug='firewalls', parent=net)
        cls.site = DocumentCategory.objects.create(organization=cls.a, name='Site A', slug='site-a', parent=fws)

        cls.doc_exact = Document.objects.create(
            organization=cls.a, title='Trunk', body='nothing to see', is_published=True, is_client_visible=True)
        cls.doc_body = Document.objects.create(
            organization=cls.a, title='Edge runbook', category=cls.site, is_published=True, is_client_visible=True,
            body='<p>Steps for the core switch. Configure the trunk on port 24 and tag the voice VLAN.</p>')
        cls.doc_internal = Document.objects.create(
            organization=cls.a, title='Printer notes', is_published=True, is_client_visible=True,
            body='<p>Public intro.</p><div class="kb-internal">platypuskey is in the safe</div>')
        cls.doc_b = Document.objects.create(
            organization=cls.b, title='Bravo design', is_published=True, is_client_visible=True,
            body='The trunk on port 24 carries the voice VLAN at bravo. wombatword')
        cls.fw_doc = Document.objects.create(
            organization=cls.a, title='Firewall policy', body='rules', is_published=True, is_client_visible=True)

        cls.asset_a = Asset.objects.create(
            organization=cls.a, name='QK-DC01', hostname='dc01.quokka.local', serial_number='SNQK777',
            ip_address='10.44.0.10', notes='Primary domain controller in rack 3', profile_document=cls.doc_body)
        cls.asset_b = Asset.objects.create(
            organization=cls.b, name='BR-DC01', hostname='dc01.bravo.local', serial_number='SNBR888',
            ip_address='10.55.0.10', notes='bravo controller wombatword')
        # A relationship row at A pointing at B's document: must never surface it.
        Relationship.objects.create(organization=cls.a, source_type='asset', source_id=cls.asset_a.pk,
                                    target_type='document', target_id=cls.doc_b.pk)

        cls.ticket_a = cls._ticket(cls.a, 'Phones drop calls', 'Users report the voice VLAN drops every hour',
                                   asset=cls.asset_a, doc=cls.doc_body)
        cls.ticket_b = cls._ticket(cls.b, 'Bravo outage', 'wombatword voice VLAN outage at bravo')
        TicketKBLink.objects.create(ticket=cls.ticket_a, article=cls.doc_body)

        pw = Password(organization=cls.a, title='Core switch admin', username='admin',
                      notes='quokkanote rotate yearly')
        if hasattr(pw, 'set_password'):
            pw.set_password(SECRET)
        pw.save()
        cls.pw = pw

    @classmethod
    def _ticket(cls, org, subject, description, asset=None, doc=None):
        return Ticket.objects.create(
            organization=org, subject=subject, description=description, client_can_view=True,
            related_asset=asset, related_documentation=doc,
            ticket_type=TicketType.objects.first(), queue=Queue.objects.first(),
            priority=TicketPriority.objects.first(),
            status=TicketStatus.objects.filter(is_terminal=False).first())

    def setUp(self):
        cache.clear()
        search_fulltext.reset_cache()

    def c(self, user, org=None):
        c = Client()
        c.force_login(user)
        s = c.session
        s['2fa_prompted'] = True
        if org is not None:
            s['current_organization_id'] = org.pk
        else:
            s['global_view_mode'] = True
        s.save()
        return c

    def page(self, client, q):
        r = client.get(reverse('core:search'), {'q': q})
        self.assertEqual(r.status_code, 200)
        return r

    def palette(self, client, q):
        r = client.get(reverse('core:palette_search'), HTTP_X_PALETTE_QUERY=q)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    @staticmethod
    def items(data, key=None):
        return [i for g in data['groups'] if key in (None, g['key']) for i in g['items']]


class FullTextIndexTests(SearchBase):

    def test_index_exists_on_sqlite(self):
        if connection.vendor != 'sqlite':
            self.skipTest('FTS5 is SQLite only')
        for key in search_fulltext.INDEXES:
            self.assertTrue(search_fulltext.available(key), key)

    def test_index_follows_insert_update_delete(self):
        if connection.vendor != 'sqlite':
            self.skipTest('FTS5 is SQLite only')
        q = Document.objects.filter(search_fulltext.words_q('documents', 'xylophonic', ('title', 'body')))
        self.assertFalse(q.exists())
        d = Document.objects.create(organization=self.a, title='t', body='a xylophonic note', is_published=True)
        self.assertEqual(list(q.values_list('pk', flat=True)), [d.pk])
        Document.objects.filter(pk=d.pk).update(body='plain')
        self.assertFalse(q.exists())
        Document.objects.filter(pk=d.pk).update(body='xylophonic again')
        self.assertTrue(q.exists())
        d.delete()
        self.assertFalse(q.exists())

    def test_missing_triggers_are_recreated_and_index_rebuilt(self):
        if connection.vendor != 'sqlite':
            self.skipTest('FTS5 is SQLite only')
        with connection.cursor() as cur:
            for t in ('search_fts_documents_ai', 'search_fts_documents_ad', 'search_fts_documents_au'):
                cur.execute(f'DROP TRIGGER {t}')
        # A write while the triggers are gone (as after a table rebuild).
        Document.objects.filter(pk=self.fw_doc.pk).update(body='kangaroo rules')
        self.assertIn('documents', search_fulltext.ensure_indexes())
        hits = Document.objects.filter(search_fulltext.words_q('documents', 'kangaroo', ('body',)))
        self.assertEqual(list(hits.values_list('pk', flat=True)), [self.fw_doc.pk])
        self.assertEqual(search_fulltext.ensure_indexes(), [])

    def test_word_by_word_fallback_without_fts(self):
        search_fulltext._available.update({k: False for k in search_fulltext.INDEXES})
        try:
            r = self.page(self.c(self.su, self.a), 'vlan trunk')
            self.assertIn(self.doc_body, r.context['documents'])
            r = self.page(self.c(self.su, self.a), 'controller domain')
            self.assertIn(self.asset_a, r.context['assets'])
        finally:
            search_fulltext.reset_cache()


class MatchingAndRankingTests(SearchBase):

    def test_words_in_body_any_order(self):
        r = self.page(self.c(self.su, self.a), 'vlan trunk')
        self.assertIn(self.doc_body, r.context['documents'])
        html = r.content.decode()
        self.assertIn('<mark>trunk</mark>', html.replace('<mark>Trunk</mark>', '<mark>trunk</mark>'))

    def test_exact_title_ranks_before_body_match(self):
        r = self.page(self.c(self.su, self.a), 'trunk')
        docs = r.context['documents']
        self.assertEqual(docs[0], self.doc_exact)
        self.assertIn(self.doc_body, docs)

    def test_palette_finds_body_words_and_shows_snippet(self):
        items = self.items(self.palette(self.c(self.su, self.a), 'voice vlan'), 'documents')
        hit = [i for i in items if i['label'] == 'Edge runbook']
        self.assertTrue(hit)
        self.assertIn('voice VLAN', hit[0]['snippet'])

    def test_alias_finds_the_long_form_and_ranks_it(self):
        r = self.page(self.c(self.su, self.a), 'fw')
        self.assertEqual(r.context['documents'][0], self.fw_doc)
        items = self.items(self.palette(self.c(self.su, self.a), 'domain controller'), 'devices')
        self.assertIn('QK-DC01', [i['label'] for i in items])

    def test_ticket_number_short_forms_and_description(self):
        n = int(self.ticket_a.ticket_number.rsplit('-', 1)[1])
        for form in (f'#{n}', f'T-{n}', f'ticket {n}'):
            r = self.page(self.c(self.su, self.a), form)
            self.assertEqual(r.context['tickets'][0], self.ticket_a, form)
        r = self.page(self.c(self.su, self.a), 'drops hour')
        self.assertIn(self.ticket_a, r.context['tickets'])
        self.assertIn('voice VLAN', search_fulltext.snippet_text(r.context['tickets'][0].search_snippet))

    def test_asset_by_hostname_serial_and_ip_shows_the_field(self):
        c = self.c(self.su, self.a)
        for q, label in (('dc01.quokka', 'Hostname: dc01.quokka.local'), ('SNQK777', 'Serial: SNQK777'),
                         ('10.44.0', 'IP: 10.44.0.10')):
            r = self.page(c, q)
            self.assertEqual(list(r.context['assets']), [self.asset_a], q)
            self.assertEqual(r.context['assets'][0].search_match, label)
        items = self.items(self.palette(c, '10.44.0'), 'devices')
        self.assertEqual(items[0]['snippet'], 'IP: 10.44.0.10')

    def test_customer_initials(self):
        r = self.page(self.c(self.tech), 'qwc')
        self.assertIn(self.a, r.context['clients'])
        self.assertNotIn(self.b, r.context['clients'])


class FolderTests(SearchBase):

    def test_found_by_path_folder_and_name(self):
        c = self.c(self.su, self.a)
        for q in ('Network/Firewalls/site A', 'firewalls/site a', 'Firewalls/edge', 'network / fire',
                  'Firewalls', 'Edge runbook'):
            r = self.page(c, q)
            self.assertIn(self.doc_body, r.context['documents'], q)
        r = self.page(c, 'Network/Routers')
        self.assertNotIn(self.doc_body, r.context['documents'])

    def test_result_shows_the_folder_path(self):
        c = self.c(self.su, self.a)
        html = self.page(c, 'Firewalls/site A').content.decode()
        self.assertIn('Network / Firewalls / Site A', html)
        items = self.items(self.palette(c, 'Network/Firewalls'), 'documents')
        hit = [i for i in items if i['label'] == 'Edge runbook'][0]
        self.assertIn('Network / Firewalls / Site A', hit['detail'])

    def test_path_never_reaches_another_customer(self):
        other = DocumentCategory.objects.create(organization=self.b, name='Firewalls', slug='firewalls')
        Document.objects.create(organization=self.b, title='Bravo fw', category=other, body='x',
                                is_published=True, is_client_visible=True)
        r = self.page(self.c(self.cust_a, self.a), 'Firewalls')
        titles = [d.title for d in r.context['documents']]
        self.assertNotIn('Bravo fw', titles)
        self.assertIn('Edge runbook', titles)


class RelatedRecordTests(SearchBase):

    def test_asset_shows_tickets_documents_and_customer_360(self):
        r = self.page(self.c(self.su, self.a), 'QK-DC01')
        rel = r.context['assets'][0].search_related
        labels = [x['label'] for x in rel]
        self.assertIn(f'{self.ticket_a.ticket_number} · Phones drop calls', labels)
        self.assertIn('Edge runbook', labels)
        self.assertIn('Customer 360', labels)
        self.assertIn(reverse('accounts:organization_detail', args=[self.a.pk]), [x['href'] for x in rel])

    def test_document_shows_assets_and_tickets(self):
        r = self.page(self.c(self.su, self.a), 'Edge runbook')
        labels = [x['label'] for x in r.context['documents'][0].search_related]
        self.assertIn('QK-DC01', labels)
        self.assertIn(f'{self.ticket_a.ticket_number} · Phones drop calls', labels)

    def test_ticket_shows_device_and_documentation(self):
        r = self.page(self.c(self.su, self.a), 'Phones drop calls')
        labels = [x['label'] for x in r.context['tickets'][0].search_related]
        self.assertIn('QK-DC01', labels)
        self.assertIn('Edge runbook', labels)

    def test_palette_lists_related_labels(self):
        items = self.items(self.palette(self.c(self.su, self.a), 'QK-DC01'), 'devices')
        rel = items[0]['related']
        self.assertIn('Edge runbook', [x['label'] for x in rel])

    def test_link_to_a_record_of_another_customer_is_not_shown(self):
        # asset_a's Relationship row points at B's document.
        for user in (self.cust_a, self.tech_a):
            if user is self.tech_a:
                Membership.objects.get_or_create(user=user, organization=self.a,
                                                 defaults={'role': 'admin', 'is_active': True})
            r = self.page(self.c(user, self.a), 'QK-DC01')
            for a in r.context['assets']:
                self.assertNotIn('Bravo design', [x['label'] for x in a.search_related])
            self.assertNotIn('Bravo design', r.content.decode())

    def test_customer_user_gets_no_customer_360_link(self):
        r = self.page(self.c(self.cust_a, self.a), 'QK-DC01')
        for a in r.context['assets']:
            self.assertNotIn('Customer 360', [x['label'] for x in a.search_related])


class PermissionTests(SearchBase):
    """No result, no count including it, no snippet of it."""

    def assert_absent(self, r, word):
        html = r.content.decode()
        self.assertNotIn(word, html)
        return html

    def test_customer_user_never_sees_another_customer(self):
        c = self.c(self.cust_a, self.a)
        r = self.page(c, 'wombatword')
        self.assertEqual(r.context['total_count'], 0)
        self.assertEqual(sum(r.context['counts'].values()), 0)
        self.assert_absent(r, 'bravo')
        self.assertEqual(self.items(self.palette(c, 'wombatword')), [])
        # A query both customers match counts only A's rows.
        r = self.page(c, 'voice vlan')
        self.assertNotIn(self.doc_b, r.context['documents'])
        self.assertEqual(r.context['counts']['documents'], len([d for d in r.context['documents']]))
        self.assert_absent(r, 'bravo')

    def test_limited_technician_never_sees_another_customer(self):
        Membership.objects.create(user=self.tech_a, organization=self.a, role='admin', is_active=True)
        c = self.c(self.tech_a, self.a)
        r = self.page(c, 'wombatword')
        self.assertEqual(r.context['total_count'], 0)
        r = self.page(c, 'voice vlan')
        self.assertNotIn(self.doc_b, r.context['documents'])
        self.assertNotIn(self.ticket_b, r.context['tickets'])
        self.assert_absent(r, 'bravo')
        flat = str(self.palette(c, 'voice vlan'))
        self.assertNotIn('bravo', flat.lower())

    def test_internal_block_never_matches_or_leaks_to_customers(self):
        r = self.page(self.c(self.cust_a, self.a), 'platypuskey')
        self.assertEqual(r.context['total_count'], 0)
        self.assert_absent(r, 'is in the safe')
        r = self.page(self.c(self.cust_a, self.a), 'printer intro')
        hit = [d for d in r.context['documents'] if d.pk == self.doc_internal.pk]
        self.assertTrue(hit)
        self.assertNotIn('platypus', search_fulltext.snippet_text(hit[0].search_snippet))
        # Staff see the internal note.
        r = self.page(self.c(self.su, self.a), 'platypuskey')
        self.assertIn(self.doc_internal, r.context['documents'])

    def test_vault_never_gets_a_snippet_or_secret(self):
        c = self.c(self.su, self.a)
        r = self.page(c, 'quokkanote')
        self.assertEqual(list(r.context['passwords']), [self.pw])
        html = r.content.decode()
        # Found by its notes, shown by title and username only.
        self.assertNotIn('rotate yearly', html)
        self.assertNotIn('<mark>quokkanote</mark>', html)
        self.assertNotIn(SECRET, html)
        data = self.palette(c, 'Core switch admin')
        self.assertNotIn(SECRET, str(data))
        self.assertNotIn('vault', [g['key'] for g in data['groups']])

    def test_alias_does_not_widen_scope(self):
        r = self.page(self.c(self.cust_a, self.a), 'domain controller')
        self.assertNotIn(self.asset_b, r.context['assets'])
        self.assertEqual(r.context['counts'].get('assets', 0), len(r.context['assets']))


class SearchBudgetTests(SearchBase):
    """Query counts do not grow with the rows shown; a search stays fast."""

    def _grow(self, n):
        start = Document.objects.filter(title__startswith='Gen doc').count()
        for i in range(start, start + n):
            d = Document.objects.create(organization=self.a, title=f'Gen doc {i}', category=self.site,
                                        body=f'generated budgetword body {i}', is_published=True)
            asset = Asset.objects.create(organization=self.a, name=f'Gen host {i}', notes='budgetword',
                                         profile_document=d)
            self._ticket(self.a, f'Gen ticket {i}', 'budgetword', asset=asset, doc=d)

    def _count(self, c, url, **kw):
        c.get(url, **kw)  # warm per-process caches
        with CaptureQueriesContext(connection) as ctx:
            start = time.monotonic()
            r = c.get(url, **kw)
            elapsed = time.monotonic() - start
        self.assertEqual(r.status_code, 200)
        return len(ctx.captured_queries), elapsed

    def test_query_count_independent_of_rows(self):
        c = self.c(self.su, self.a)
        page = reverse('core:search') + '?q=budgetword'
        pal = reverse('core:palette_search')
        self._grow(2)
        small_page, _ = self._count(c, page)
        small_pal, _ = self._count(c, pal, HTTP_X_PALETTE_QUERY='budgetword')
        self._grow(25)
        big_page, t_page = self._count(c, page)
        big_pal, t_pal = self._count(c, pal, HTTP_X_PALETTE_QUERY='budgetword')
        self.assertEqual(big_page, small_page)
        self.assertEqual(big_pal, small_pal)
        # Ceilings: the search page with snippets, folders and related records;
        # the palette's record search.
        self.assertLessEqual(big_page, 60, big_page)
        self.assertLessEqual(big_pal, 40, big_pal)
        # Generous wall-clock ceilings (a loaded CI host), not targets.
        self.assertLess(t_page, 3.0)
        self.assertLess(t_pal, 3.0)


class RelevanceTests(SearchBase):
    """113.30: inside a match tier, records are ordered by how relevant they
    are to the words of the query (title weighted), not alphabetically."""

    def setUp(self):
        super().setUp()
        # Neither title holds the whole query: both are body/word matches (one tier).
        self.weak = Document.objects.create(
            organization=self.a, title='Aaa handbook', is_published=True,
            body='Long page. ' * 40 + 'quolltwo and zebrafish appear once here. ' + 'Filler text. ' * 40)
        self.strong = Document.objects.create(
            organization=self.a, title='Quolltwo setup', is_published=True,
            body='zebrafish zebrafish: the zebrafish procedure.')

    def test_title_words_and_density_outrank_alphabetical_order(self):
        c = self.c(self.su, self.a)
        docs = list(self.page(c, 'quolltwo zebrafish').context['documents'])
        self.assertEqual(docs[:2], [self.strong, self.weak])
        labels = [i['label'] for i in self.items(self.palette(c, 'quolltwo zebrafish'), 'documents')]
        self.assertEqual(labels[:2], ['Quolltwo setup', 'Aaa handbook'])

    def test_exact_title_still_first(self):
        exact = Document.objects.create(organization=self.a, title='quolltwo zebrafish', body='x',
                                        is_published=True)
        docs = list(self.page(self.c(self.su, self.a), 'quolltwo zebrafish').context['documents'])
        self.assertEqual(docs[0], exact)

    def test_word_count_fallback_without_fts(self):
        search_fulltext._available.update({k: False for k in search_fulltext.INDEXES})
        try:
            docs = list(self.page(self.c(self.su, self.a), 'quolltwo zebrafish').context['documents'])
        finally:
            search_fulltext.reset_cache()
        self.assertEqual(docs[:2], [self.strong, self.weak])

    def test_tickets_by_relevance_inside_a_tier(self):
        older_strong = self._ticket(self.a, 'Wallabyx printer', 'wallabyx jams wallabyx tray')
        newer_weak = self._ticket(self.a, 'Misc', 'Some words. ' * 30 + 'wallabyx tray once.')
        tickets = list(self.page(self.c(self.su, self.a), 'wallabyx tray').context['tickets'])
        self.assertEqual(tickets[:2], [older_strong, newer_weak])

    def test_relevance_never_widens_results(self):
        Document.objects.create(organization=self.b, title='Quolltwo zebrafish at bravo', body='zebrafish',
                                is_published=True)
        docs = self.page(self.c(self.tech_a, self.a), 'quolltwo zebrafish').context['documents']
        self.assertTrue(all(d.organization_id == self.a.pk for d in docs))
