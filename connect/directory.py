"""Customer directory (customer-directory/1) — Clientst0r as the hub.

docs/agit8or-connect/kit/docs/CUSTOMER_DIRECTORY.md. Clientst0r imports
selected companies from a connected application (rem0te, OPNMGR, St0r) or
offers selected organizations to one for it to pull. Rules kept here:

- The extension is used only when both installations advertise it in their
  identity-checked discovery documents (``Connection.negotiated_extensions``)
  and the importer holds the separate scope ``customers:discover``, which
  carries no tenant permissions.
- Export: only organizations an administrator selected for THIS connection
  (empty by default, at most 500), never one imported from the same
  connection (no bouncing), id and name only.
- Import: fetch → preview (SDK ``agit8or_connect.directory``) → an
  administrator decides each row (default Skip) → apply re-fetches, locks the
  connection, re-reads the links and writes company + link + audit entry in
  one transaction per row. Never matches by name alone, never merges, never
  deletes a company because the other side stopped sharing it, and never
  creates a TenantGrant: operational access is a separate approval.
- Audit entries carry counts, never company names.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from difflib import SequenceMatcher

from django.db import IntegrityError, transaction
from django.utils import timezone

from agit8or_connect import directory as sdk_directory
from agit8or_connect import quick_connect as qc
from agit8or_connect.canonical import canonical_json, sha256_hex
from agit8or_connect.errors import ConnectError

from . import audit_log, catalog, identity

EXTENSION = sdk_directory.EXTENSION          # 'customer-directory'
SCOPE = sdk_directory.SCOPE                  # 'customers:discover'
OUR_EXTENSIONS = {EXTENSION: (1,)}
MAX_BATCH = 500
MAX_BODY = 256 * 1024
PREVIEW_TTL = timedelta(minutes=30)
DECISIONS = ('skip', 'create', 'link', 'rename', 'keep_local', 'take_remote')
FUZZY_LIMIT = 2000         # organizations above which only exact / normalized names are suggested


class DirectoryError(Exception):
    """Shown to the administrator; never carries a company name."""


# --- negotiation ------------------------------------------------------------------------------------

def negotiate(raw_doc, discovery_url) -> dict:
    """{'customer-directory': 1} when the other installation's discovery
    document advertises it, else {}."""
    return qc.negotiate_extensions(qc.advertised_extensions(raw_doc or {}, discovery_url or ''), OUR_EXTENSIONS)


def record_negotiated(conn, info) -> dict:
    """Store what was negotiated from an identity-checked DiscoveryInfo
    (caller saves the connection)."""
    from . import profiles
    ours = dict(OUR_EXTENSIONS, **profiles.OUR_EXTENSIONS)
    neg = qc.negotiate_extensions(qc.advertised_extensions(info.raw or {}, info.url or ''), ours)
    merged = {k: v for k, v in (conn.negotiated_extensions or {}).items() if k not in ours}
    merged.update(neg)
    conn.negotiated_extensions = merged
    conn.negotiated_at = timezone.now()
    return neg


def negotiated(conn) -> bool:
    v = (conn.negotiated_extensions or {}).get(EXTENSION)
    return type(v) is int and v == 1


def discovery_extensions() -> dict:
    """The member merged into our discovery document's ``extensions``."""
    return {EXTENSION: 1}


# --- export side ------------------------------------------------------------------------------------

def imported_from(conn):
    """Organization ids linked from this connection's directory: never
    offered back to it (no loops)."""
    from .models import CustomerLink
    return set(CustomerLink.objects.filter(connection=conn).values_list('organization_id', flat=True))


def export_rows(conn) -> list:
    """The explicit selection for this connection, intersected with the
    organizations that exist and are active now (read per request)."""
    from .models import DirectoryExportSelection
    blocked = imported_from(conn)
    rows = []
    for sel in DirectoryExportSelection.objects.filter(connection=conn, organization__is_active=True) \
            .select_related('organization').order_by('organization_id')[:MAX_BATCH + 1]:
        if sel.organization_id in blocked:
            continue
        rows.append({'id': catalog.tenant_id(sel.organization), 'label': _label(sel.organization.name)})
    return rows


def _label(name) -> str:
    """A display name the contract accepts: control characters removed,
    at most 200 characters."""
    clean = ''.join(c for c in str(name or '') if ord(c) >= 32 and ord(c) != 127 and not 0xd800 <= ord(c) <= 0xdfff)
    return clean[:200] if clean.strip(' ') else 'Unnamed company'


def set_export_selection(conn, org_ids, user) -> dict:
    """Replace the export selection of ``conn`` with ``org_ids``. Refuses
    more than 500 and organizations imported from this connection."""
    from core.models import Organization
    from .models import DirectoryExportSelection
    wanted = {int(i) for i in org_ids}
    if len(wanted) > MAX_BATCH:
        raise DirectoryError(f'At most {MAX_BATCH} companies can be offered on one connection.')
    if wanted & imported_from(conn):
        raise DirectoryError('A company imported from this application cannot be offered back to it.')
    if Organization.objects.filter(pk__in=wanted).count() != len(wanted):
        raise DirectoryError('A selected company does not exist.')
    with transaction.atomic():
        current = set(DirectoryExportSelection.objects.filter(connection=conn)
                      .values_list('organization_id', flat=True))
        DirectoryExportSelection.objects.filter(connection=conn, organization_id__in=current - wanted).delete()
        DirectoryExportSelection.objects.bulk_create(
            [DirectoryExportSelection(connection=conn, organization_id=o, created_by=user)
             for o in sorted(wanted - current)])
        counts = {'offered': len(wanted), 'added': len(wanted - current), 'removed': len(current - wanted)}
        audit_log.record('directory.export_selection', 'ok', connection=conn, user=user, detail=counts)
    return counts


# --- import side: fetch and preview ----------------------------------------------------------------

def binding(conn, scopes) -> dict:
    from .models import Connection
    return {'active': Connection.objects.filter(pk=conn.pk, state=Connection.ACTIVE).exists(),
            'owner_id': identity.installation_id(), 'connection_id': str(conn.pk),
            'peer_installation': conn.remote_installation_id, 'negotiated': dict(conn.negotiated_extensions or {}),
            'scopes': list(scopes)}


def link_key(conn, remote_id) -> str:
    """The SDK's preview key: owner, connection, peer installation, remote id."""
    return sha256_hex(canonical_json([identity.installation_id(), str(conn.pk), conn.remote_installation_id,
                                      remote_id]))


def fetch(conn):
    """(response dict, granted scopes) from the other application. Only a
    token scoped to customers:discover is used for the call."""
    from agit8or_connect.scopes import parse_scope_string
    from . import client
    if not negotiated(conn):
        raise DirectoryError('The other application has not offered customer directory sharing on this '
                             'connection (customer-directory/1 was not negotiated). Check its capabilities.')
    api_base = conn.endpoint('api_base')
    if not api_base:
        raise DirectoryError('The other application did not publish an API address.')
    try:
        token = client.get_token(conn, (SCOPE,))
        r = client.call(conn, 'GET', api_base.rstrip('/') + '/customer-directory', scopes=(SCOPE,))
    except ConnectError as e:
        raise DirectoryError(_refusal(e.code, e.status)) from e
    if r.status in (401, 403):
        raise DirectoryError('The other application refused: it has not granted "customers:discover" to this '
                             'connection, or the connection is no longer authorized there.')
    if r.status != 200:
        raise DirectoryError(f'The other application answered HTTP {r.status}.')
    if len(r.body or b'') > MAX_BODY:
        raise DirectoryError('The directory answer is too large.')
    try:
        data = json.loads(r.body or b'{}')
    except ValueError:
        raise DirectoryError('The directory answer is not JSON.')
    if not isinstance(data, dict) or not isinstance(data.get('customers'), list):
        raise DirectoryError('The directory answer is malformed.')
    granted = parse_scope_string(str(token.get('scope') or SCOPE))
    return {'customers': data['customers']}, granted


def _refusal(code, status) -> str:
    if code in ('insufficient_scope', 'invalid_scope'):
        return ('The other application has not granted "customers:discover" to this connection. Ask its '
                'administrator to approve it and to select the companies to share.')
    if code in ('connection_inactive', 'kill_switch', 'connection_revoked', 'connection_suspended'):
        return 'The connection is not active.'
    return f'The other application refused the request ({code or status}).'


def _links(conn, lock=False):
    from .models import CustomerLink
    qs = CustomerLink.objects.filter(connection=conn).select_related('organization')
    if lock:
        qs = qs.select_for_update()
    return {link.link_key: link for link in qs}


def link_view(link) -> dict:
    """What the SDK lookup returns. ``local_label`` is the last synchronized
    remote name while the company keeps the name it had at the last sync
    (an import under a deliberately different local name is not an edit);
    otherwise the company's current name, so a local edit is reviewed."""
    org_name = link.organization.name
    local = link.last_label if org_name == link.local_name_at_sync else org_name
    return {'local_id': str(link.organization_id), 'local_label': local, 'last_label': link.last_label}


def _norm(name) -> str:
    from imports.org_matcher import OrganizationMatcher
    return OrganizationMatcher().normalize_name(name)


def _suggestions(label, remote_id, conn, orgs, by_lower, by_norm, grants, linked):
    """Possible local matches with a confidence. Suggestions only: the
    default stays Skip and a link needs an administrator's choice."""
    out, seen = [], set()

    def add(org_id, confidence, why):
        if org_id in seen or org_id in linked:
            return
        seen.add(org_id)
        out.append({'org_id': org_id, 'name': orgs[org_id], 'confidence': confidence, 'why': why})
    if remote_id in grants:
        add(grants[remote_id], 'mapped', 'already mapped to this id for operational access')
    for oid in by_lower.get(label.casefold(), ()):
        add(oid, 'high', 'same name')
    for oid in by_norm.get(_norm(label), ()):
        add(oid, 'medium', 'same name apart from punctuation or company suffix')
    if len(orgs) <= FUZZY_LIMIT and len(out) < 3:
        want = _norm(label)
        scored = []
        for oid, name in orgs.items():
            if oid in seen or oid in linked:
                continue
            sm = SequenceMatcher(None, want, _norm(name))
            if sm.real_quick_ratio() >= 0.85 and sm.quick_ratio() >= 0.85 and sm.ratio() >= 0.85:
                scored.append((sm.ratio(), oid))
        for _, oid in sorted(scored, reverse=True)[:3 - len(out)]:
            add(oid, 'low', 'similar name')
    return out[:5]


def _org_index():
    from core.models import Organization
    orgs, by_lower, by_norm = {}, {}, {}
    for oid, name in Organization.objects.values_list('pk', 'name'):
        orgs[oid] = name
        by_lower.setdefault(name.casefold(), []).append(oid)
        by_norm.setdefault(_norm(name), []).append(oid)
    return orgs, by_lower, by_norm


def _earlier_links(conn) -> dict:
    """remote id -> organization id linked on an EARLIER connection to the same
    installation (after a disconnect and a new pairing). A suggestion only."""
    from .models import CustomerLink
    out = {}
    for remote_id, org_id in (CustomerLink.objects.filter(peer_installation=conn.remote_installation_id)
                              .exclude(connection=conn).order_by('created_at')
                              .values_list('remote_id', 'organization_id')):
        out.setdefault(remote_id, org_id)
    return out


def _with_earlier(row, org_id, orgs, linked):
    if org_id is None or org_id in linked or org_id not in orgs:
        return
    row['suggestions'] = [s for s in row['suggestions'] if s['org_id'] != org_id]
    row['suggestions'].insert(0, {'org_id': org_id, 'name': orgs[org_id], 'confidence': 'mapped',
                                  'why': 'linked to this id on an earlier connection to the same installation'})
    row['suggestions'] = row['suggestions'][:5]


def build_rows(conn, response, scopes) -> list:
    """SDK preview plus what the administrator needs to decide each row."""
    from .models import TenantGrant
    links = _links(conn)
    plan = sdk_directory.preview(binding(conn, scopes), response,
                                 lambda key: link_view(links[key]) if key in links else None)
    orgs, by_lower, by_norm = _org_index()
    grants = dict(TenantGrant.objects.filter(connection=conn, active=True)
                  .values_list('remote_tenant_id', 'organization_id'))
    linked = {link.organization_id for link in links.values()}
    earlier = _earlier_links(conn)
    seen_ids, rows = set(), []
    for p in plan:
        link = links.get(p['key'])
        row = {'key': p['key'], 'id': p['id'], 'label': p['label'], 'action': p['action'], 'review': p['review'],
               'local_id': p['local_id'], 'local_name': link.organization.name if link else '',
               'last_label': link.last_label if link else '', 'authority': link.name_authority if link else
               conn.directory_default_authority, 'synced_at': link.last_synced_at.isoformat() if link else '',
               'suggestions': [], 'name_taken': False, 'attention': p['action'] in ('new', 'rename', 'conflict')}
        seen_ids.add(p['id'])
        if p['action'] == 'new':
            row['suggestions'] = _suggestions(p['label'], p['id'], conn, orgs, by_lower, by_norm, grants, linked)
            _with_earlier(row, earlier.get(p['id']), orgs, linked)
            row['name_taken'] = bool(by_lower.get(p['label'].casefold()))
        elif p['action'] in ('rename', 'conflict') and link and link.acknowledged_label == p['label']:
            row['action'], row['attention'] = 'kept', False   # an administrator already chose the local name
        rows.append(row)
    for link in links.values():
        if link.remote_id not in seen_ids:
            rows.append({'key': link.link_key, 'id': link.remote_id, 'label': link.last_label, 'action': 'not_shared',
                         'review': '', 'local_id': str(link.organization_id), 'local_name': link.organization.name,
                         'last_label': link.last_label, 'authority': link.name_authority,
                         'synced_at': link.last_synced_at.isoformat(), 'suggestions': [], 'name_taken': False,
                         'attention': False})
    return rows


def counts_of(rows) -> dict:
    out = {}
    for r in rows:
        out[r['action']] = out.get(r['action'], 0) + 1
    out['total'] = len(rows)
    return out


def preview(conn, user=None, kind='manual'):
    """Fetch, build and store one reviewed batch. Errors are stored on the
    preview and on the connection, never raised past the caller."""
    from .models import Connection, DirectoryPreview
    now = timezone.now()
    try:
        response, scopes = fetch(conn)
        rows = build_rows(conn, response, scopes)
        error = ''
    except (DirectoryError, ConnectError) as e:
        rows, error = [], (str(e) if isinstance(e, DirectoryError) else _refusal(e.code, e.status))
    counts = counts_of(rows)
    pv = DirectoryPreview.objects.create(connection=conn, kind=kind, rows=rows, counts=counts, error=error[:300],
                                         created_by=user)
    nxt = now + timedelta(hours=conn.directory_preview_hours) if conn.directory_preview_hours else None
    Connection.objects.filter(pk=conn.pk).update(directory_last_preview_at=now, directory_last_error=error[:300],
                                                 directory_last_counts=counts, directory_next_preview_at=nxt)
    audit_log.record('directory.preview', 'error' if error else 'ok', connection=conn, user=user,
                     app=conn.remote_installation_id, scopes=[SCOPE], detail=dict(counts, kind=kind))
    return pv


# --- import side: apply ----------------------------------------------------------------------------

class _Stale(Exception):
    pass


def _unique_name_or_raise(name, exclude_pk=None):
    from core.models import Organization
    qs = Organization.objects.filter(name__iexact=name)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise _Stale('name_taken')


def _unique_slug(name):
    from django.utils.text import slugify
    from core.models import Organization
    base = (slugify(name) or 'company')[:200]
    slug, n = base, 2
    while Organization.objects.filter(slug=slug).exists():
        slug, n = f'{base}-{n}', n + 1
    return slug


def _clean_local_name(value, fallback) -> str:
    name = re.sub(r'\s+', ' ', ''.join(c for c in str(value or '') if ord(c) >= 32 and ord(c) != 127)).strip()
    return (name or fallback)[:255]


def _check_preview(conn, preview_obj):
    if preview_obj.connection_id != conn.pk:
        raise DirectoryError('That preview belongs to another connection.')
    if preview_obj.applied_at is not None:
        raise DirectoryError('That preview was already applied. Fetch a new preview.')
    if timezone.now() - preview_obj.created_at > PREVIEW_TTL:
        raise DirectoryError('That preview is more than 30 minutes old. Fetch a new preview.')


def _apply_decision(conn, row, fresh, d, scopes, user) -> str:
    """One decision in its own transaction (connection locked). Returns the outcome key."""
    from .models import Connection
    try:
        with transaction.atomic():
            locked = Connection.objects.select_for_update().get(pk=conn.pk)
            if locked.state != Connection.ACTIVE or not negotiated(locked):
                raise DirectoryError('The connection is no longer active.')
            remote = fresh.get(row['id'])
            if remote is None:
                raise _Stale('not_shared')
            _apply_one(locked, row, remote, d, scopes, user)
        return 'applied'
    except _Stale as e:
        return 'name_taken' if str(e) == 'name_taken' else 'stale'
    except (IntegrityError, ConnectError):
        return 'stale'                  # e.g. a concurrent import of the same company: nothing written


def apply(conn, preview_obj, decisions, user) -> dict:
    """Apply administrator decisions ``[{key, action, local_id, local_name}]``
    from ``preview_obj``. Re-fetches the directory first; each row is its own
    transaction (connection locked, links re-read); a row whose state moved
    since the preview is reported stale and changes nothing.
    Returns counts per outcome."""
    _check_preview(conn, preview_obj)
    rows = {r['key']: r for r in preview_obj.rows}
    chosen = [d for d in decisions if d.get('action') in DECISIONS and d.get('action') != 'skip'
              and d.get('key') in rows]
    if len(chosen) > MAX_BATCH:
        raise DirectoryError(f'At most {MAX_BATCH} decisions at a time.')
    response, scopes = fetch(conn)        # re-fetch the selection before commit
    fresh = {}
    for row in response['customers']:
        if isinstance(row, dict) and isinstance(row.get('id'), str):
            fresh.setdefault(row['id'], row)
    out = {'applied': 0, 'stale': 0, 'name_taken': 0, 'skipped': len(decisions) - len(chosen)}
    for d in chosen:
        out[_apply_decision(conn, rows[d['key']], fresh, d, scopes, user)] += 1
    preview_obj.applied_at, preview_obj.applied_by, preview_obj.applied_counts = timezone.now(), user, out
    preview_obj.save(update_fields=['applied_at', 'applied_by', 'applied_counts'])
    audit_log.record('directory.applied', 'ok' if not (out['stale'] or out['name_taken']) else 'partial',
                     connection=conn, user=user, app=conn.remote_installation_id, scopes=[SCOPE], detail=out)
    return out


def _apply_one(conn, row, remote, decision, scopes, user):
    """One decision inside the caller's transaction."""
    from core.models import Organization
    from .models import CustomerLink
    action = decision['action']
    links = _links(conn, lock=True)
    lookup = (lambda key: link_view(links[key]) if key in links else None)
    one = {'customers': [{'id': remote.get('id'), 'label': remote.get('label')}]}
    bind = binding(conn, scopes)
    now = timezone.now()
    if action in ('keep_local', 'take_remote'):
        plan = sdk_directory.preview(bind, one, lookup)[0]
        link = links.get(plan['key'])
        if link is None or plan['review'] != row['review'] or plan['action'] not in ('rename', 'conflict'):
            raise _Stale('stale')
        if action == 'keep_local':
            link.acknowledged_label = plan['label']
            link.save(update_fields=['acknowledged_label', 'updated_at'])
        else:
            org = Organization.objects.select_for_update().get(pk=link.organization_id)
            _unique_name_or_raise(plan['label'], exclude_pk=org.pk)
            org.name = plan['label'][:255]
            org.save()
            link.last_label = link.local_name_at_sync = org.name
            link.acknowledged_label, link.last_synced_at = '', now
            link.save()
        return

    def write(act, prow, target):
        if act == 'create':
            name = _clean_local_name(decision.get('local_name'), prow['label'])
            _unique_name_or_raise(name)
            org = Organization.objects.create(name=name, slug=_unique_slug(name),
                                              description='Imported from a connected application')
            CustomerLink.objects.create(link_key=prow['key'], owner_id=bind['owner_id'], connection=conn,
                                        peer_installation=conn.remote_installation_id, remote_id=prow['id'],
                                        organization=org, origin='created',
                                        name_authority=conn.directory_default_authority, last_label=prow['label'],
                                        local_name_at_sync=org.name, last_synced_at=now, created_by=user)
        elif act == 'link':
            org = Organization.objects.select_for_update().filter(pk=int(target)).first()
            if org is None or CustomerLink.objects.filter(connection=conn, organization=org).exists():
                raise _Stale('stale')
            CustomerLink.objects.create(link_key=prow['key'], owner_id=bind['owner_id'], connection=conn,
                                        peer_installation=conn.remote_installation_id, remote_id=prow['id'],
                                        organization=org, origin='linked',
                                        name_authority=conn.directory_default_authority, last_label=prow['label'],
                                        local_name_at_sync=org.name, last_synced_at=now, created_by=user)
        elif act == 'rename':
            link = links[prow['key']]
            org = Organization.objects.select_for_update().get(pk=link.organization_id)
            _unique_name_or_raise(prow['label'], exclude_pk=org.pk)
            org.name = prow['label'][:255]
            org.save()
            link.last_label = link.local_name_at_sync = org.name
            link.acknowledged_label, link.last_synced_at = '', now
            link.save()
        audit_log.record(f'directory.{act}', 'ok', connection=conn, user=user, app=conn.remote_installation_id,
                         scopes=[SCOPE], detail={'link': prow['key'][:16]})

    local_id = str(decision.get('local_id') or '') if action == 'link' else None
    if action == 'link' and not local_id.isdigit():
        raise _Stale('stale')
    try:
        sdk_directory.apply_customer(bind, one, lookup, {'action': action, 'review': row['review'],
                                                         'local_id': local_id}, write)
    except ConnectError as e:
        if e.code == 'conflict':
            raise _Stale('stale') from e
        raise


def set_authority(conn, link_id, authority, user):
    from .models import CustomerLink
    if authority not in (CustomerLink.AUTHORITY_HUB, CustomerLink.AUTHORITY_PEER):
        raise DirectoryError('Unknown name authority.')
    n = CustomerLink.objects.filter(connection=conn, pk=link_id).update(name_authority=authority,
                                                                        updated_at=timezone.now())
    if n:
        audit_log.record('directory.authority', 'ok', connection=conn, user=user, detail={'authority': authority})
    return n


# --- scheduled previews ----------------------------------------------------------------------------

def run_due(now=None, limit=20) -> dict:
    """Scheduled previews that are due. Previews only: nothing is applied."""
    from .models import Connection
    now = now or timezone.now()
    if not identity.enabled() or identity.kill_switch_engaged():
        return {'previewed': 0}
    due = Connection.objects.filter(state=Connection.ACTIVE, directory_preview_hours__gt=0) \
        .exclude(directory_next_preview_at__gt=now).order_by('directory_next_preview_at')[:limit]
    n = 0
    for conn in due:
        if negotiated(conn):
            preview(conn, None, kind='scheduled')
            n += 1
        else:
            Connection.objects.filter(pk=conn.pk).update(
                directory_next_preview_at=now + timedelta(hours=conn.directory_preview_hours),
                directory_last_error='customer-directory/1 is not negotiated on this connection.')
    return {'previewed': n}


def prune_previews(now=None, keep_days=30) -> int:
    from .models import DirectoryPreview
    cutoff = (now or timezone.now()) - timedelta(days=keep_days)
    return DirectoryPreview.objects.filter(created_at__lt=cutoff).delete()[0]
