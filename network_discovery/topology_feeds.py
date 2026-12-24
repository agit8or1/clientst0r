"""Supplied topology data: parsing, validation and staging as proposals.

Nothing is collected here. Rows arrive as an uploaded CSV/JSON export, an API
request, or data an integration already synced, are validated one row at a
time (errors name the row, never echo its content), matched to assets by
strong keys (asset id, serial, MAC) and staged as pending proposals. Only
`topology_review.approve` changes the topology.

Documented formats: docs/NETWORK_TOPOLOGY_DATA.md and
docs/examples/topology/*.csv.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from assets.models import Asset

from .models import (
    TopologyFeed,
    TopologyProposal,
    normalise_mac,
    valid_ipv4,
)

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ROWS = {'link': 5000, 'port': 20000}
MAX_ERRORS_KEPT = 50
MAX_FIELD_LEN = 255

LINK_COLUMNS = (
    'local_asset_id', 'local_serial', 'local_mac', 'local_ip', 'local_name', 'local_port',
    'remote_asset_id', 'remote_serial', 'remote_mac', 'remote_ip', 'remote_name', 'remote_port',
    'remote_description', 'protocol',
)
PORT_COLUMNS = (
    'switch_asset_id', 'switch_serial', 'switch_mac', 'switch_ip', 'switch_name', 'port',
    'vlan', 'mac', 'ip', 'device_asset_id', 'device_serial',
)
COLUMNS = {'link': LINK_COLUMNS, 'port': PORT_COLUMNS}


class FeedRefused(Exception):
    """The whole file or request is refused (nothing staged)."""


# -- parsing ---------------------------------------------------------------

def parse_as_of(value) -> datetime:
    """The supplied as-of time (ISO 8601), default now; never in the future."""
    now = timezone.now()
    if value in (None, ''):
        return now
    parsed = parse_datetime(str(value).strip())
    if parsed is None:
        raise FeedRefused('as_of must be an ISO 8601 date and time, for example 2026-12-24T08:30:00Z.')
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, UTC)
    if parsed > now + timedelta(minutes=5):
        raise FeedRefused('as_of is in the future.')
    return parsed


def _check_columns(kind, header):
    allowed = set(COLUMNS[kind])
    unknown = sorted(set(header) - allowed)
    if unknown:
        raise FeedRefused('Unknown column(s): ' + ', '.join(c[:40] for c in unknown[:10])
                          + '. Allowed: ' + ', '.join(COLUMNS[kind]) + '.')


def parse_csv(kind, raw: bytes):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise FeedRefused('The file is not UTF-8 text.')
    reader = csv.DictReader(io.StringIO(text))
    header = [(h or '').strip().lower() for h in (reader.fieldnames or [])]
    if not header:
        raise FeedRefused('The file has no header row.')
    _check_columns(kind, header)
    reader.fieldnames = header
    rows = []
    for row in reader:
        rows.append({k: v for k, v in row.items() if k})
        if len(rows) > MAX_ROWS[kind]:
            raise FeedRefused(f'More than {MAX_ROWS[kind]} rows; split the file.')
    return rows, None


def parse_json(kind, raw: bytes):
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except (ValueError, UnicodeDecodeError):
        raise FeedRefused('The file is not valid JSON.')
    as_of = None
    if isinstance(data, dict):
        extra = set(data) - {'as_of', 'rows'}
        if extra:
            raise FeedRefused('Unknown top-level key(s): ' + ', '.join(sorted(k[:40] for k in extra)[:10]) + '.')
        as_of = data.get('as_of')
        data = data.get('rows')
    if not isinstance(data, list):
        raise FeedRefused('Expected a JSON list of rows, or an object with "rows" and optional "as_of".')
    if len(data) > MAX_ROWS[kind]:
        raise FeedRefused(f'More than {MAX_ROWS[kind]} rows; split the file.')
    for row in data:
        if isinstance(row, dict):
            _check_columns(kind, [str(k).lower() for k in row])
    return data, as_of


def parse_upload(kind, filename, raw: bytes):
    """(rows, as_of) from an uploaded CSV or JSON file, or FeedRefused."""
    if len(raw) > MAX_FILE_BYTES:
        raise FeedRefused(f'The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.')
    if not raw.strip():
        raise FeedRefused('The file is empty.')
    name = (filename or '').lower()
    if name.endswith('.json'):
        return parse_json(kind, raw)
    if name.endswith('.csv'):
        return parse_csv(kind, raw)
    raise FeedRefused('Upload a .csv or .json file.')


# -- row validation --------------------------------------------------------

def _text(row, key):
    value = row.get(key)
    if value is None:
        return ''
    if isinstance(value, (dict, list)):
        raise TypeError(f'{key} must be a single value')
    return str(value).strip()


def _check_value(col, value):
    """The normalised value of one column, or ValueError."""
    if len(value) > MAX_FIELD_LEN:
        raise ValueError(f'{col} is longer than {MAX_FIELD_LEN} characters')
    if col.endswith('_mac') or col == 'mac':
        return _mac_value(col, value)
    return _other_value(col, value)


def _other_value(col, value):
    if not value:
        return value
    if (col.endswith('_ip') or col == 'ip') and not valid_ipv4(value):
        raise ValueError(f'{col} is not an IPv4 address')
    if col.endswith('_asset_id') and not (value.isdigit() and len(value) <= 12):
        raise ValueError(f'{col} must be a number')
    return value


def _mac_value(col, value):
    mac = normalise_mac(value)
    if value and not mac:
        raise ValueError(f'{col} is not a MAC address')
    return mac


def _clean(row, kind):
    """Normalised dict for one row, or ValueError/TypeError naming the problem."""
    if not isinstance(row, dict):
        raise TypeError('row is not an object')
    lowered = {str(k).lower(): v for k, v in row.items()}
    return {col: _check_value(col, _text(lowered, col)) for col in COLUMNS[kind]}


def _validate_link(out):
    if not any(out[k] for k in ('local_asset_id', 'local_serial', 'local_mac', 'local_ip', 'local_name')):
        raise ValueError('needs a local device (asset id, serial, MAC, IP or name)')
    if not out['local_port']:
        raise ValueError('local_port is required')
    if not any(out[k] for k in ('remote_asset_id', 'remote_serial', 'remote_mac', 'remote_name')):
        raise ValueError('needs a remote device (asset id, serial, MAC or name)')
    proto = out['protocol'].lower()
    if proto and proto not in ('lldp', 'cdp', 'manual'):
        raise ValueError('protocol must be lldp, cdp or manual')
    out['protocol'] = proto or 'manual'


def _validate_port(out):
    if not any(out[k] for k in ('switch_asset_id', 'switch_serial', 'switch_mac', 'switch_ip', 'switch_name')):
        raise ValueError('needs a switch (asset id, serial, MAC, IP or name)')
    if not out['port']:
        raise ValueError('port is required')
    if not out['mac']:
        raise ValueError('mac is required')
    if out['vlan']:
        if not out['vlan'].isdigit() or not 0 <= int(out['vlan']) <= 4094:
            raise ValueError('vlan must be 0 to 4094')
        out['vlan'] = int(out['vlan'])
    else:
        out['vlan'] = None


def validate_row(kind, row):
    out = _clean(row, kind)
    (_validate_link if kind == 'link' else _validate_port)(out)
    return out


# -- matching --------------------------------------------------------------

def match_asset(organization, *, asset_id='', serial='', mac='', ip='', name=''):
    """(asset or None, basis). Strong keys first (asset id, serial, MAC); IP and
    name are weak and are reported as such. More than one asset on a key is
    'ambiguous' and never applied silently."""
    org_assets = Asset.objects.filter(organization=organization)
    if asset_id:
        found = org_assets.filter(pk=int(asset_id)).first()
        if found is not None:
            return found, 'asset_id'
    for basis, lookup in (('serial', {'serial_number__iexact': serial}),
                          ('mac', {'mac_address__iexact': mac}),
                          ('ip', {'ip_address': ip}),
                          ('name', None)):
        found = _match_one(org_assets, basis, lookup, name)
        if found is not None:
            return found
    return None, ''


def _match_one(org_assets, basis, lookup, name):
    if basis == 'name':
        if not name:
            return None
        candidates = list(org_assets.filter(hostname__iexact=name)[:2]) or list(org_assets.filter(name__iexact=name)[:2])
    else:
        if not next(iter(lookup.values())):
            return None
        candidates = list(org_assets.filter(**lookup)[:2])
    if not candidates:
        return None
    if len(candidates) > 1:
        return None, 'ambiguous'
    return candidates[0], basis


def _link_sides(organization, row):
    local = match_asset(organization, asset_id=row['local_asset_id'], serial=row['local_serial'],
                        mac=row['local_mac'], ip=row['local_ip'], name=row['local_name'])
    remote = match_asset(organization, asset_id=row['remote_asset_id'], serial=row['remote_serial'],
                         mac=row['remote_mac'], ip=row['remote_ip'], name=row['remote_name'])
    return local, remote


def _port_sides(organization, row):
    switch = match_asset(organization, asset_id=row['switch_asset_id'], serial=row['switch_serial'],
                         mac=row['switch_mac'], ip=row['switch_ip'], name=row['switch_name'])
    device = match_asset(organization, asset_id=row['device_asset_id'], serial=row['device_serial'],
                         mac=row['mac'], ip=row['ip'])
    return switch, device


# -- staging ---------------------------------------------------------------

def _proposal(feed, kind, number, row):
    (primary, p_basis), (peer, q_basis) = (
        _link_sides if kind == 'link' else _port_sides)(feed.organization, row)
    return TopologyProposal(
        feed=feed, organization=feed.organization, location=feed.location, kind=kind,
        row_number=number, data=row, primary_asset=primary, primary_basis=p_basis,
        peer_asset=peer, peer_basis=q_basis)


@transaction.atomic
def stage(*, organization, location, kind, rows, source_kind, source_label, as_of=None, user=None):
    """Validate `rows` and stage the valid ones as pending proposals.

    Returns the TopologyFeed; its `errors` hold per-row messages (row number
    and reason only). A structurally bad request raises FeedRefused earlier.
    """
    if kind not in COLUMNS:
        raise FeedRefused('Unknown data kind.')
    if len(rows) > MAX_ROWS[kind]:
        raise FeedRefused(f'More than {MAX_ROWS[kind]} rows; split the request.')
    feed = TopologyFeed.objects.create(
        organization=organization, location=location, data_kind=kind,
        source_kind=source_kind, source_label=(source_label or '')[:255],
        as_of=as_of or timezone.now(), created_by=user, row_count=len(rows))
    proposals, errors = [], []
    for number, raw in enumerate(rows, start=1):
        try:
            proposals.append(_proposal(feed, kind, number, validate_row(kind, raw)))
        except (ValueError, TypeError) as exc:
            if len(errors) < MAX_ERRORS_KEPT:
                errors.append({'row': number, 'error': str(exc)})
    TopologyProposal.objects.bulk_create(proposals, batch_size=500)
    feed.accepted_count = len(proposals)
    feed.errors = errors
    feed.save(update_fields=['accepted_count', 'errors'])
    return feed
