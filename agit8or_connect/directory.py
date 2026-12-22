"""customer-directory/1. Pass live authorization and only rows explicitly shared with this peer."""
from .canonical import canonical_json, sha256_hex
from .errors import ConnectError

EXTENSION = 'customer-directory'
SCOPE = 'customers:discover'


def directory(negotiated, scopes, shared):
    """Call after DPoP authentication and live connection checks. Strip all other fields."""
    version = negotiated.get(EXTENSION)
    if type(version) is not int or version != 1 or not isinstance(scopes, (list, tuple, set)) or SCOPE not in scopes:
        raise ConnectError('insufficient_scope', 'customer directory unavailable', 403)
    if not isinstance(shared, list) or len(shared) > 500:
        raise ConnectError('invalid_request', 'expected at most 500 customers')
    seen, customers = set(), []
    for row in shared:
        if not isinstance(row, dict):
            raise ConnectError('invalid_request', 'invalid customer')
        for key in ('id', 'label'):
            v = row.get(key)
            if (not isinstance(v, str) or not v.strip(' ') or len(v) > (128 if key == 'id' else 200)
                    or any(ord(c) < 32 or ord(c) == 127 or 0xd800 <= ord(c) <= 0xdfff for c in v)):
                raise ConnectError('invalid_request', 'invalid customer field')
        if row['id'] in seen:
            raise ConnectError('invalid_request', 'duplicate customer id')
        seen.add(row['id'])
        customers.append({'id': row['id'], 'label': row['label']})
    return {'customers': customers}


def preview(binding, response, lookup):
    """lookup(key) returns a trusted local link with local_id, local_label and last_label, or None."""
    scope = [binding.get(k) for k in ('owner_id', 'connection_id', 'peer_installation')]
    if binding.get('active') is not True or not all(isinstance(v, str) and v for v in scope):
        raise ConnectError('invalid_request', 'inactive customer connection', 403)
    rows = directory(binding['negotiated'], binding['scopes'], response.get('customers'))
    plan = []
    for row in rows['customers']:
        key = sha256_hex(canonical_json(scope + [row['id']]))
        link = lookup(key)
        action = 'new'
        if link is not None:
            if row['label'] == link['local_label']:
                action = 'unchanged'
            elif link['local_label'] == link['last_label']:
                action = 'rename'
            else:
                action = 'conflict'
        review = sha256_hex(canonical_json([key, row['label'], link]))
        plan.append(dict(row, key=key, action=action, local_id=link['local_id'] if link else None, review=review))
    return plan


def apply_customer(binding, response, lookup, decision, write):
    """Under host lock, recheck one admin decision. write must persist company and link atomically."""
    if decision.get('action') == 'skip':
        return 'skipped'
    for row in preview(binding, response, lookup):
        if row['review'] != decision.get('review'):
            continue
        action = decision.get('action')
        target = decision.get('local_id') if action == 'link' else row['local_id']
        if ((row['action'] == 'new' and (action == 'create' or
             (action == 'link' and isinstance(target, str) and target))) or
                (row['action'] == 'rename' and action == 'rename' and target)):
            write(action, row, target)
            return 'applied'
    raise ConnectError('conflict', 'refresh customer preview', 409)
