"""Related records next to search results (113.28).

A search result for an asset lists the tickets on it and the documents linked
to it; a document lists the assets it documents and the tickets that cite
it; a ticket lists its device and its documentation. Each result also links
to its customer's Customer 360 profile for MSP staff who may open it.

The links come from the data model only:

* tickets  ↔ assets     Ticket.related_asset, TicketAffectedAsset
* tickets  ↔ documents  Ticket.related_documentation, TicketKBLink
* assets   ↔ documents  Asset.profile_document, assets.Relationship
                        (asset ↔ document rows, either direction)

Every related record is read back through the same `SearchScope` the results
come from (customer boundaries, role flags, access groups, visibility,
feature flags), so a related record the user may not open is never named,
linked or counted. A fixed number of queries per result group, whatever the
number of rows.
"""
from __future__ import annotations

from django.db.models import Q
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext as _

PER_KIND = 3


def _rev(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _item(label, href, icon, kind):
    return {'label': str(label), 'href': href, 'icon': icon, 'type': str(kind)}


def _ticket(number, subject):
    return _item(f'{number} · {subject}', _rev('psa:ticket_detail', number), 'fas fa-ticket', _('Ticket'))


def _asset(pk, name):
    return _item(name, _rev('assets:asset_detail', pk), 'fas fa-server', _('Asset'))


def _doc(slug, title):
    return _item(title, _rev('docs:document_detail', slug), 'fas fa-file-alt', _('Document'))


def _add(out, key, item):
    bucket = out.setdefault(key, [])
    if item['href'] and item not in bucket and sum(1 for b in bucket if b['type'] == item['type']) < PER_KIND:
        bucket.append(item)


def _safe_tickets(scope):
    try:
        return scope.tickets(None)
    except Exception:
        return None


def _c360_orgs(scope):
    """Customers whose Customer 360 page this user may open (staff only:
    the client switcher's rule)."""
    if getattr(scope, '_c360_orgs', None) is None:
        ids = set()
        if scope.staff_user:
            qs = scope.clients(None)
            if qs is not None:
                ids = set(qs.values_list('pk', flat=True))
        scope._c360_orgs = ids
    return scope._c360_orgs


def _customer_360(scope, out, rows):
    org_ids = {getattr(r, 'organization_id', None) for r in rows} - {None}
    if not org_ids:
        return
    allowed = _c360_orgs(scope)
    for r in rows:
        if r.organization_id in allowed:
            _add(out, r.pk, _item(_('Customer 360'), _rev('accounts:organization_detail', r.organization_id),
                                  'fas fa-id-card', _('Customer')))


def _rel_pairs(source_type, ids, other_type):
    """{id: {other ids}} from assets.Relationship, either direction."""
    from assets.models import Relationship
    pairs = {}
    rows = Relationship.objects.filter(
        Q(source_type=source_type, source_id__in=ids, target_type=other_type)
        | Q(target_type=source_type, target_id__in=ids, source_type=other_type)
    ).values_list('source_type', 'source_id', 'target_id')[:500]
    for stype, sid, tid in rows:
        mine, other = (sid, tid) if stype == source_type else (tid, sid)
        pairs.setdefault(mine, set()).add(other)
    return pairs


def for_assets(scope, assets):
    out = {}
    if not assets:
        return out
    ids = [a.pk for a in assets]
    tickets = _safe_tickets(scope)
    if tickets is not None:
        rows = (tickets.filter(Q(related_asset_id__in=ids) | Q(affected_asset_links__asset_id__in=ids))
                .order_by('-created_at')
                .values_list('ticket_number', 'subject', 'related_asset_id', 'affected_asset_links__asset_id')[:200])
        for number, subject, rel, affected in rows:
            for aid in {rel, affected} & set(ids):
                _add(out, aid, _ticket(number, subject))
    links = _rel_pairs('asset', ids, 'document')
    for a in assets:
        if a.profile_document_id:
            links.setdefault(a.pk, set()).add(a.profile_document_id)
    doc_ids = set().union(*links.values()) if links else set()
    if doc_ids:
        docs = {pk: (slug, title) for pk, slug, title in
                scope.documents(None).filter(pk__in=doc_ids).values_list('pk', 'slug', 'title')}
        for aid in ids:
            for did in sorted(links.get(aid, ())):
                if did in docs:
                    _add(out, aid, _doc(*docs[did]))
    _customer_360(scope, out, assets)
    return out


def for_documents(scope, documents):
    out = {}
    docs = [d for d in documents if not getattr(d, 'is_global', False)]
    if not docs:
        return out
    ids = [d.pk for d in docs]
    links = _rel_pairs('document', ids, 'asset')
    rel_asset_ids = set().union(*links.values()) if links else set()
    assets = scope.assets(None).filter(Q(pk__in=rel_asset_ids) | Q(profile_document_id__in=ids)
                                       ).values_list('pk', 'name', 'profile_document_id')[:200]
    for pk, name, profile in assets:
        for did in ids:
            if did == profile or pk in links.get(did, ()):
                _add(out, did, _asset(pk, name))
    tickets = _safe_tickets(scope)
    if tickets is not None:
        rows = (tickets.filter(Q(related_documentation_id__in=ids) | Q(kb_links__article_id__in=ids))
                .order_by('-created_at')
                .values_list('ticket_number', 'subject', 'related_documentation_id', 'kb_links__article_id')[:200])
        for number, subject, rel, kb in rows:
            for did in {rel, kb} & set(ids):
                _add(out, did, _ticket(number, subject))
    _customer_360(scope, out, docs)
    return out


def for_tickets(scope, tickets):
    out = {}
    if not tickets:
        return out
    asset_ids = {t.related_asset_id for t in tickets} - {None}
    doc_ids = {t.related_documentation_id for t in tickets} - {None}
    assets = dict(scope.assets(None).filter(pk__in=asset_ids).values_list('pk', 'name')) if asset_ids else {}
    docs = ({pk: (slug, title) for pk, slug, title in
             scope.documents(None).filter(pk__in=doc_ids).values_list('pk', 'slug', 'title')}
            if doc_ids else {})
    for t in tickets:
        if t.related_asset_id in assets:
            _add(out, t.pk, _asset(t.related_asset_id, assets[t.related_asset_id]))
        if t.related_documentation_id in docs:
            _add(out, t.pk, _doc(*docs[t.related_documentation_id]))
    _customer_360(scope, out, tickets)
    return out
