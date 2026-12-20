"""
Global search views - Search across all content
"""
import logging

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django_ratelimit.decorators import ratelimit
from accounts.permission_utils import filter_by_org_perm, orgs_with_perm
from core.middleware import get_request_organization
from core.search_ranking import ranked
from assets.models import Asset, Contact
from vault.models import Password
from docs.models import Document
from integrations.models import PSACompany, PSAContact

logger = logging.getLogger('core')

# Per content type, matching what the list pages already show.
RESULT_LIMIT = 10
# Longer queries are cut (every category runs several icontains on it).
MAX_QUERY = 200
# Per user, like the command palette's search (core.palette_views).
SEARCH_RATE = '120/m'

# Search ranking (113.11): per result group, the field whose match decides the
# order, then the tie-break. Tickets rank themselves (exact number first).
RANK_FIELDS = {
    'assets': ('name', ('name',)),
    'contacts': ('last_name', ('last_name', 'first_name')),
    'documents': ('title', ('title',)),
    'global_kb': ('title', ('title',)),
    'passwords': ('title', ('title',)),
    'psa_companies': ('name', ('name',)),
    'psa_contacts': ('last_name', ('last_name', 'first_name')),
    'rmm_devices': ('device_name', ('device_name',)),
    'clients': ('name', ('name',)),
}
# Groups ordered by word relevance inside a tier (113.30): their FTS5 index.
RANK_FTS = {'assets': 'assets', 'documents': 'documents', 'global_kb': 'documents'}


def initials(name):
    """'Acme Widget Co' -> 'awc' (113.25: customer short names)."""
    import re
    return ''.join(w[0] for w in re.findall(r'[^\W_]+', (name or '').casefold()))


def short_name_ids(orgs, query):
    """Customers in `orgs` whose initials are the query ("awc" finds Acme
    Widget Co). Only for a short query of letters and digits."""
    q = (query or '').strip().casefold()
    if not (2 <= len(q) <= 6 and q.isalnum()):
        return []
    return [pk for pk, name in orgs.values_list('pk', 'name') if initials(name) == q]


def _search_rate(group, request):
    return SEARCH_RATE


class SearchScope:
    """The rows one search may look at, per content type — shared by the
    search page (`global_search`) and the command palette
    (`core.palette_views`), so the two can never disagree about scoping.

    Each method returns a queryset already narrowed to what this user may
    open (customer scoping, role flag, feature flag), or None when the
    content type is not searchable for them at all. `query` narrows by text;
    None returns the scoped rows unfiltered (used to re-check stored
    favorites and recent items). `fields` overrides the text fields matched.
    See `global_search` for why the scoping is what it is.
    """

    def __init__(self, request):
        self.request = request
        self.user = request.user
        self.org = get_request_organization(request)
        # Global View (every customer) only for superusers and unscoped MSP
        # staff: a scoped technician with no customer selected sees nothing.
        from core.tenancy import is_cross_tenant_user
        self.in_global_view = not self.org and is_cross_tenant_user(request)
        self._staff_user = None

    @property
    def staff_user(self):
        if self._staff_user is None:
            from psa.visibility import is_msp_staff
            self._staff_user = bool(is_msp_staff(self.user))
        return self._staff_user

    def scoped(self, model):
        """The rows this search may look at, before the query is applied."""
        if self.in_global_view:
            return model.objects.all()
        if self.org is None:
            # Not staff and no organization — nothing to search.
            return model.objects.none()
        return model.objects.for_organization(self.org)

    def permitted(self, model, perm):
        """`scoped()` narrowed to the customers whose role grants `perm`.

        Role flags vault_view / docs_view / assets_view / integrations_view
        are enforced here the same way the section middleware enforces them
        on /vault/, /docs/, /assets/ and /integrations/ — search must not
        list titles a user can't open.
        """
        return filter_by_org_perm(self.scoped(model), self.user, perm)

    @classmethod
    def _text(cls, qs, query, fields, fts=None, alias_fields=()):
        if query is None:
            return qs
        return qs.filter(cls._text_q(query, fields, fts, alias_fields))

    @staticmethod
    def _text_q(query, fields, fts=None, alias_fields=()):
        """Rows matching `query`: the whole query inside one of `fields` (as
        before), an alias of the whole query inside one of `alias_fields`,
        or — with `fts` — every word of the query (or one of its aliases)
        somewhere in the record (core.search_fulltext)."""
        cond = Q()
        for f in fields:
            cond |= Q(**{f'{f}__icontains': query})
        if alias_fields:
            from core.search_aliases import whole_query_aliases
            from core.search_fulltext import alias_q
            for a in whole_query_aliases(query):
                for f in alias_fields:
                    cond |= alias_q(f, a)
        if fts:
            from core.search_fulltext import words_q
            wq = words_q(fts, query, fields)
            if wq is not None:
                cond |= wq
        return cond

    # Asset fields a search matches (113.25: hostnames, IP and MAC addresses).
    ASSET_FIELDS = ('name', 'asset_tag', 'serial_number', 'hostname', 'ip_address', 'mac_address',
                    'manufacturer', 'model', 'notes')

    def assets(self, query, fields=ASSET_FIELDS):
        return self._text(self.permitted(Asset, 'assets_view'), query, fields, fts='assets',
                          alias_fields=('name',)).select_related('organization')

    # -- folders, snippets (113.26 / 113.27) -------------------------------

    @property
    def folders(self):
        if getattr(self, '_folders', None) is None:
            from core.search_folders import FolderTree
            self._folders = FolderTree()
        return self._folders

    def folder_path(self, doc):
        return self.folders.path(doc.category_id) if getattr(doc, 'category_id', None) else ''

    @property
    def customer_reader(self):
        if getattr(self, '_customer_reader', None) is None:
            from docs.permissions import is_customer_user
            self._customer_reader = bool(is_customer_user(self.user))
        return self._customer_reader

    @staticmethod
    def rank_query(query):
        """What titles are ranked against: the last part of a folder path."""
        from core.search_folders import split_path
        parts = split_path(query)
        return parts[-1] if parts else query

    def _doc_text_q(self, qs, query, fields):
        """Text match for documents: the whole query in `fields`, every word
        anywhere in title or body, or the folder (path) it sits in. A
        customer user matches only the copy they would receive: words inside
        internal-only blocks never make a document match."""
        from core.search_folders import folder_q
        fq, _title = folder_q(self.folders, query)
        if not self.customer_reader:
            cond = self._text_q(query, fields, fts='documents', alias_fields=('title',))
            return qs.filter(cond | fq) if fq is not None else qs.filter(cond)
        from docs.kb_visibility import (INTERNAL_CLASS, TEXT_RECHECK_LIMIT, client_text,
                                        has_internal_blocks, text_search_q)
        from core.search_aliases import word_variants
        from core.search_fulltext import words_q
        cond = text_search_q(qs, query, customer_copy=True, fields=fields)
        for f in ('title',):
            if f in fields:
                from core.search_aliases import whole_query_aliases
                from core.search_fulltext import alias_q
                for a in whole_query_aliases(query):
                    cond |= alias_q('title', a)
        wq = words_q('documents', query, ('title', 'body'))
        if wq is not None:
            marker = Q(body__icontains=INTERNAL_CLASS) | Q(body__icontains=':::')
            cond |= wq & ~marker
            variants = word_variants(query)
            ok = []
            for doc in (qs.model._default_manager.filter(pk__in=qs.filter(wq & marker).values('pk'))
                        .only('pk', 'body', 'content_type', 'title')[:TEXT_RECHECK_LIMIT]):
                if not has_internal_blocks(doc):
                    ok.append(doc.pk)
                    continue
                text = (doc.title + ' ' + client_text(doc)).casefold()
                if all(any(v in text for v in alts) for alts in variants):
                    ok.append(doc.pk)
            if ok:
                cond |= Q(pk__in=ok)
        if fq is not None:
            cond |= fq
        return qs.filter(cond)

    def doc_snippet(self, doc, query):
        """Matched words from the body a reader may see, or []. Customer users
        get the customer copy (no internal-only blocks)."""
        from core.search_fulltext import snippet
        from core.search_aliases import words
        title = (doc.title or '').casefold()
        if all(w in title for w in words(self.rank_query(query))):
            return []
        if self.customer_reader:
            from docs.kb_visibility import client_text
            return snippet(client_text(doc), query)
        return snippet(doc.body, query)

    @staticmethod
    def ticket_snippet(ticket, query):
        from core.search_fulltext import snippet
        from core.search_aliases import words
        subject = (ticket.subject or '').casefold()
        if all(w in subject for w in words(query)):
            return []
        return snippet(ticket.description, query)

    ASSET_LABELS = (('hostname', 'Hostname'), ('ip_address', 'IP'), ('serial_number', 'Serial'),
                    ('asset_tag', 'Tag'), ('mac_address', 'MAC'), ('model', 'Model'),
                    ('manufacturer', 'Manufacturer'))

    @classmethod
    def asset_match(cls, asset, query):
        """'Serial: ABC123' for the first field other than the name that holds
        the query, or a snippet of the notes, or ''."""
        from core.search_fulltext import snippet, snippet_text
        from core.search_aliases import words
        q = (query or '').strip().casefold()
        ws = words(query)
        name = (asset.name or '').casefold()
        if q and (q in name or all(w in name for w in ws)):
            return ''
        for field, label in cls.ASSET_LABELS:
            val = str(getattr(asset, field, '') or '')
            low = val.casefold()
            if val and (q in low or any(w in low for w in ws)):
                return f'{label}: {val}'
        return snippet_text(snippet(asset.notes, query))

    def contacts(self, query):
        # They live under /assets/contacts/ — assets_view.
        return self._text(self.permitted(Contact, 'assets_view'), query,
                          ('first_name', 'last_name', 'email', 'phone', 'title')
                          ).select_related('organization')

    def documents(self, query, fields=('title', 'body')):
        """Org-specific documents. `.published()` is the one definition of
        live: published, not a pending draft, not archived. A customer user
        additionally sees only what the document list shows them
        (docs.permissions.visible_documents: no internal-only articles)."""
        from docs.permissions import visible_documents
        qs = visible_documents(self.permitted(Document, 'docs_view').published().filter(
            is_global=False), self.user)
        if query is None:
            return qs.select_related('organization')
        # 113.26/113.27: words anywhere in title or body, folder paths. A
        # customer matches the body they would receive: internal-only blocks
        # are not part of it (docs.kb_visibility.text_search_q).
        return self._doc_text_q(qs, query, fields).select_related('organization')

    def global_kb(self, query, fields=('title', 'body')):
        """Global KB. Not org-scoped by definition — a global article belongs
        to no client — so it needs docs_view across every customer, which
        only superusers and MSP staff can hold (same reach as the old
        staff-only rule, minus staff whose global role drops docs_view)."""
        if orgs_with_perm(self.user, 'docs_view') is not None:
            return None
        from core.models import SystemSetting
        if not getattr(SystemSetting.get_settings_for_request(), 'global_kb_enabled', True):
            # Module switched off: its pages are gone, so are its titles.
            return None
        qs = Document.objects.published().filter(is_global=True)
        if query is None:
            return qs
        return self._doc_text_q(qs, query, fields)

    def passwords(self, query):
        """Title, username, URL and notes only — never the secret."""
        qs = self.permitted(Password, 'vault_view').filter(is_personal=False)
        if query is None:
            return qs.select_related('organization')
        # 151.17: encrypted metadata matches by exact blind index only, never by
        # a substring of its ciphertext (vault.metadata).
        from vault.metadata import search_q
        cond = search_q(query, ('title', 'username', 'url', 'notes')) | self._text_q(query, (), alias_fields=('title',))
        return qs.filter(cond).select_related('organization')

    def _psa_rows(self, model):
        """PSA companies / contacts, scoped by their own organization the way
        `integrations.views` does, not via the connection — same rows, and
        it picks up descendants like everything else here. They open under
        /integrations/, so integrations_view governs them. Rows a
        platform-owned connection has not assigned to a customer yet
        (organization empty) are platform data: only platform staff see
        them, and only in global view."""
        qs = self.permitted(model, 'integrations_view')
        # 64.8: the pages need integrations_view_synced_psa too (MSP staff
        # only, integrations.views.psa_staff_only), so search does.
        qs = filter_by_org_perm(qs, self.user, 'integrations_view_synced_psa')
        from integrations.ownership import can_view_platform
        if not (self.in_global_view and can_view_platform(self.user)):
            qs = qs.exclude(organization__isnull=True)
        return qs

    def psa_companies(self, query):
        return self._text(self._psa_rows(PSACompany), query, ('name',))

    def psa_contacts(self, query):
        return self._text(self._psa_rows(PSAContact), query, ('first_name', 'last_name', 'email'))

    def tickets(self, query):
        """Tickets (PSA on): the ticket list's own scoping — every ticket for
        MSP staff, shared tickets of their customers for customer users. A
        ticket number typed exactly is listed first."""
        from core.models import SystemSetting
        if not getattr(SystemSetting.get_settings_for_request(), 'psa_enabled', False):
            return None
        from django.db.models import Case, IntegerField, Value, When
        from psa.views import _scoped_ticket_qs
        from psa.visibility import customer_ticket_q
        user = self.user
        tickets = filter_by_org_perm(_scoped_ticket_qs(self.request), user, 'tickets_view')
        if not self.staff_user:
            # A customer user finds the tickets they could open: their
            # own, or the whole organization's when their role allows.
            tickets = tickets.filter(customer_ticket_q(
                user, user.memberships.filter(is_active=True,
                                              organization__is_active=True)
                .select_related('role_template')))
        if query is None:
            return tickets
        # 113.25: "#123", "T-123", "ticket 123" and "123" find PSA-YYYY-000123.
        # 113.26: every word of the subject or description, in any order.
        from core.search_aliases import ticket_number_suffix
        from core.search_fulltext import words_q
        from core.search_ranking import rank_expression
        cond = Q(ticket_number__icontains=query) | Q(subject__icontains=query)
        number = Q(ticket_number__iexact=query)
        suffix = ticket_number_suffix(query)
        if suffix:
            number |= Q(ticket_number__endswith=suffix)
            cond |= Q(ticket_number__endswith=suffix)
        wq = words_q('tickets', query, ('subject', 'description'))
        if wq is not None:
            cond |= wq
        qs = tickets.filter(cond).annotate(
            _exact=Case(When(number, then=Value(0)), default=Value(1), output_field=IntegerField()),
            _subject_rank=rank_expression('subject', query),
        )
        # 113.30: inside a tier, by relevance of the words (subject weighted), then newest.
        from core.search_ranking import relevance_expression
        rel = relevance_expression(qs, 'tickets', query, 'subject')
        if rel is not None:
            return qs.annotate(_relevance=rel).order_by('_exact', '_subject_rank', '_relevance', '-created_at')
        return qs.order_by('_exact', '_subject_rank', '-created_at')

    def rmm_devices(self, query):
        """RMM devices (MSP staff): the same customer scoping as assets,
        settled customers only. Results open through core:open_device, so a
        device of another customer switches context instead of 404ing."""
        if not self.staff_user:
            return None
        from integrations.models import RMMDevice
        # The RMM pages live under /integrations/, so integrations_view
        # (SectionPermissionMiddleware) decides them as well as assets_view:
        # a technician role without it (tech_l1/l2/l3) is refused the RMM
        # list and must not read device names and hostnames here either.
        # Then the RMM rule itself (integrations.rmm_visibility): explicit
        # denies, deny overrides, containment and single-customer connections
        # hide devices here exactly as on the device list.
        from integrations.rmm_visibility import scope_devices
        qs = scope_devices(filter_by_org_perm(self.permitted(RMMDevice, 'assets_view'), self.user,
                                              'integrations_view'), self.user)
        return self._text(qs, query, ('device_name', 'hostname', 'serial_number', 'ip_address'),
                          alias_fields=('device_name',)).select_related('organization')

    def clients(self, query):
        """Clients the technician may switch to (the client switcher's rule).
        Staff only: a customer user's only "client" is their own company, and
        the results link to the staff Customer Operations page."""
        if not self.staff_user:
            return None
        from core.client_switcher import authorized_organizations
        orgs = authorized_organizations(self.request)
        if query is None:
            return orgs.order_by('name')
        cond = self._text_q(query, ('name', 'slug'))
        short = short_name_ids(orgs, query)
        if short:
            cond |= Q(pk__in=short)
        return orgs.filter(cond).order_by('name')


def decorate(scope, query, results):
    """Snippets, folder paths and related records for the rows shown
    (113.26–113.28). Everything is derived from rows already scoped for this
    user, and related records are scoped again (core.search_related). Vault
    entries get none of it: no snippet can ever carry a secret."""
    from core import search_related
    for key in ('documents', 'global_kb'):
        for d in results[key]:
            d.search_snippet = scope.doc_snippet(d, query)
            d.folder_path = scope.folder_path(d)
    for t in results['tickets']:
        t.search_snippet = scope.ticket_snippet(t, query)
    for a in results['assets']:
        a.search_match = scope.asset_match(a, query)
    for key, build in (('assets', search_related.for_assets), ('documents', search_related.for_documents),
                       ('tickets', search_related.for_tickets)):
        rows = results[key]
        if not rows:
            continue
        try:
            related = build(scope, rows)
        except Exception:
            logger.debug('related records for %s skipped', key, exc_info=True)
            related = {}
        for r in rows:
            r.search_related = related.get(r.pk, [])


@login_required
@ratelimit(group='core.global_search', key='user', rate=_search_rate, method='GET', block=False)
def global_search(request):
    """
    Global search across all content types.

    Scoping follows the list pages exactly (`assets.views.asset_list` is the
    reference): a staff user or superuser with no organization selected is in
    global view and searches everything; anyone else searches their current
    organization *and its descendants*, via `OrganizationManager`.

    Both halves of that were wrong before v3.17.570. Every branch filtered a
    bare `organization=org`, so:

      * Phase 18's organization hierarchy was ignored. A user at a parent org
        sees a subsidiary's assets, contacts, documents and passwords on every
        list page, and got no hits for any of them here.
      * In global view `org` is None, so `organization=None` matched nothing
        and search came back empty across all six content types — while every
        list page showed the whole install.

    Both are under-returns, which is why neither was ever reported: search
    saying "no results" is indistinguishable from the thing not existing.
    """
    scope = SearchScope(request)
    org = scope.org
    query = request.GET.get('q', '').strip()[:MAX_QUERY]
    in_global_view = scope.in_global_view
    limited = getattr(request, 'limited', False)

    results = {
        'query': query,
        'rate_limited': limited,
        'assets': [],
        'contacts': [],
        'documents': [],
        'global_kb': [],
        'passwords': [],
        'psa_companies': [],
        'psa_contacts': [],
        'tickets': [],
        'rmm_devices': [],
        'clients': [],
        'total_count': 0,
        # Real match counts per category, before the RESULT_LIMIT slice, so
        # the page can say "showing 10 of 37" instead of implying 10 is all.
        'counts': {},
        'in_global_view': in_global_view,
        # A result set can now span organizations — the whole install in
        # global view, or an org plus its subsidiaries — so each row says
        # whose it is. When it cannot span, the badge would be noise.
        'show_org_badge': in_global_view or (
            org is not None and org.children.exists()
        ),
    }
    user = request.user

    def take(key, qs):
        """Record the real count, then keep the first RESULT_LIMIT rows,
        best matches first (core.search_ranking, 113.11)."""
        if qs is None:
            return
        if key in RANK_FIELDS:
            field, then = RANK_FIELDS[key]
            rq = scope.rank_query(query) if key in ('documents', 'global_kb') else query
            qs = ranked(qs, rq, field, then=then, fts=RANK_FTS.get(key))
        results['counts'][key] = qs.count()
        if key == 'tickets':
            # 153.13 (OPT-002): the ticket page is picked by primary key
            # first; selected with its joins and ranking columns in one
            # statement, SQLite nested the joins around every matching ticket
            # (19 s at 100,000 tickets against 0.13 s for the page's keys).
            from core.paging import page_by_pk
            results[key] = page_by_pk(qs, RESULT_LIMIT)
        else:
            results[key] = list(qs[:RESULT_LIMIT])

    if limited:
        return render(request, 'core/search_results.html', results, status=429)

    if query and len(query) >= 2:
        take('assets', scope.assets(query))
        take('contacts', scope.contacts(query))
        take('documents', scope.documents(query))
        take('global_kb', scope.global_kb(query))
        # Title and username only, not actual passwords.
        take('passwords', scope.passwords(query))
        try:
            take('psa_companies', scope.psa_companies(query))
            take('psa_contacts', scope.psa_contacts(query))
        except Exception:
            # The PSA tables are optional on an install that has never had an
            # integration configured; a search must not 500 over that.
            logger.debug('PSA search skipped', exc_info=True)
        try:
            take('tickets', scope.tickets(query))
        except Exception:
            logger.debug('ticket search skipped', exc_info=True)
        try:
            take('rmm_devices', scope.rmm_devices(query))
        except Exception:
            logger.debug('RMM device search skipped', exc_info=True)
        take('clients', scope.clients(query))

        decorate(scope, query, results)

        # Real total across categories, not the sum of the sliced lists.
        results['total_count'] = sum(results['counts'].values())

        # Zero-result searches feed KB analytics. The total includes password
        # matches, so a query that found anything in the vault is never zero
        # and its text is never stored.
        if results['total_count'] == 0:
            from docs.models import SearchQueryLog
            SearchQueryLog.record(query, result_count=0, source='global',
                                  user=user, organization=org)

    return render(request, 'core/search_results.html', results)
