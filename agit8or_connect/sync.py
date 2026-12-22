"""Direct profile sync. Use after signature, source, envelope and live grant validation."""
import time

from .canonical import canonical_json, sha256_hex
from .errors import ConnectError


def routes(catalog, local, peer, negotiated):
    """Candidate directions only. Hosts still intersect implemented, advertised and granted types."""
    result = []
    for pid, profile in catalog.profiles.items():
        ext = profile['extension']
        version = negotiated.get(ext['name'])
        if type(version) is not int or version != ext['version'] or local == peer:
            continue
        for event in profile['events']:
            if (event['sender'], event['receiver']) == (peer, local):
                direction = 'in'
            elif (event['sender'], event['receiver']) == (local, peer):
                direction = 'out'
            else:
                continue
            result.append(dict(profile=pid, direction=direction, type=event['type']))
    return sorted(result, key=lambda r: (r['profile'], r['direction'], r['type']))


def _hash(parts):
    return sha256_hex(canonical_json(parts))


def prepare(catalog, binding, envelope):
    """Binding comes from host storage. Return only validated data and transaction metadata."""
    b, e = binding, envelope
    required = ('owner_id', 'connection_id', 'peer_installation', 'local_tenant', 'remote_tenant',
                'local_app', 'peer_app')
    if (not all(isinstance(b.get(k), str) and b[k] for k in required) or b.get('active') is not True
            or e.get('tenant') != b['remote_tenant'] or e.get('sender') != b['peer_installation']
            or not isinstance(b.get('scopes'), list) or 'events:publish' not in b['scopes']
            or not isinstance(b.get('inbound_events'), list) or e.get('type') not in b['inbound_events']
            or e.get('origin', e['sender']) != e['sender']
            or type(e.get('hops', 0)) is not int or e.get('hops', 0) != 0):
        raise ConnectError('event_type_not_allowed', 'no active direct route', 403)
    matches = [r['profile'] for r in routes(catalog, b['local_app'], b['peer_app'], b['negotiated'])
               if r['direction'] == 'in' and r['type'] == e['type']]
    if len(matches) != 1:
        raise ConnectError('event_type_not_allowed', 'expected one negotiated profile', 403)
    pid = matches[0]
    data, errors = catalog.receive_event_data(pid, e['type'], e.get('data'))
    if (errors or not isinstance(e.get('id'), str) or not e['id']
            or type(e.get('version', 1)) is not int or e.get('version', 1) != 1):
        raise ConnectError('invalid_request', 'invalid profile event')
    obj = (data.get('incident_id') or data.get('device_id') or data.get('asset_id')
           or data.get('firewall', {}).get('id'))
    rev = data.get('revision')
    if not obj or type(rev) is not int or not 1 <= rev <= 9007199254740991:
        raise ConnectError('invalid_request', 'invalid subject or revision')
    scope = [b['owner_id'], b['connection_id'], b['peer_installation']]
    subject = scope + [b['remote_tenant'], b['local_tenant'], pid, data['schema'], obj]
    return dict(profile=pid, type=e['type'], data=data, revision=rev, event_key=_hash(scope + [e['id']]),
                subject_key=_hash(subject), payload_hash=_hash([e['type'], data]))


def apply_change(cursor, change, apply, *, dialect, placeholder='%s'):
    """Caller owns the transaction and must roll back on any exception. SQLite uses BEGIN IMMEDIATE."""
    if dialect not in ('sqlite', 'mysql', 'postgres') or placeholder not in ('%s', '?'):
        raise ValueError('unsupported database')
    def run(sql, args):
        cursor.execute(sql.replace('?', placeholder), args)

    def reserve(table, key, columns, values):
        suffix = (f' ON DUPLICATE KEY UPDATE {key}={key}' if dialect == 'mysql'
                  else f' ON CONFLICT ({key}) DO NOTHING')
        run(f'INSERT INTO {table} ({columns}) VALUES ({",".join("?" for _ in values)})' + suffix, values)

    lock = '' if dialect == 'sqlite' else ' FOR UPDATE'
    event, subject, digest, rev = (change[k] for k in ('event_key', 'subject_key', 'payload_hash', 'revision'))
    reserve('connect_sync_receipt', 'event_key', 'event_key,subject_key,payload_hash,outcome,received_at',
            (event, subject, digest, 'pending', int(time.time())))
    run('SELECT subject_key,payload_hash,outcome FROM connect_sync_receipt WHERE event_key=?' + lock, (event,))
    previous, old_hash, outcome = cursor.fetchone()
    if previous != subject or old_hash != digest:
        raise ConnectError('conflict', 'event id reused for different content', 409)
    if outcome != 'pending':
        return 'duplicate'
    reserve('connect_sync_cursor', 'subject_key', 'subject_key,revision,payload_hash', (subject, 0, '0' * 64))
    run('SELECT revision,payload_hash FROM connect_sync_cursor WHERE subject_key=?' + lock, (subject,))
    last, old_hash = cursor.fetchone()
    if rev > last:
        apply(change)
        run('UPDATE connect_sync_cursor SET revision=?,payload_hash=? WHERE subject_key=?', (rev, digest, subject))
        outcome = 'applied'
    elif rev < last:
        outcome = 'stale'
    else:
        outcome = 'unchanged' if digest == old_hash else 'conflict'
    run('UPDATE connect_sync_receipt SET outcome=? WHERE event_key=?', (outcome, event))
    return outcome
