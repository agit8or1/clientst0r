"""
Runtime cross-check of the inventory (117.6): every endpoint classified
protected is requested without credentials and must refuse.

Accepted refusals: a redirect (to the sign-in page or elsewhere), 400, 401,
403, 404, 405, 429 or a GraphQL error body. A 2xx answer with content, or a
server error, means the static classification is wrong for that endpoint.
"""
from __future__ import annotations

import re
import uuid

DUMMY = {
    'int': '987654',
    'uuid': str(uuid.UUID(int=987654)),
    'slug': 'probe-slug',
    'str': 'probe',
    'path': 'probe/path',
}

REFUSALS = {301, 302, 303, 307, 308, 400, 401, 403, 404, 405, 410, 429}


def concrete_path(route):
    """The route with dummy values, or None when it cannot be filled."""
    def sub(m):
        conv = m.group(1) or 'str'
        return DUMMY.get(conv, 'probe')
    path = re.sub(r'<(?:(\w+):)?\w+>', sub, route)
    if '(?P<' in path or '^' in path or '$' in path or '\\' in path or '(' in path:
        return None
    return path


def probe(client, record):
    """(path, method, status, problem) for one protected endpoint."""
    path = concrete_path(record['route'])
    if path is None:
        return None
    methods = record['methods']
    method = 'GET' if ('GET' in methods or methods == ['ANY']) else methods[0]
    caller = getattr(client, method.lower(), client.get)
    kwargs = {'content_type': 'application/json'} if method in ('PUT', 'PATCH', 'DELETE') else {}
    resp = caller(path, **kwargs) if method != 'GET' else client.get(path)
    status = resp.status_code
    problem = None
    if status >= 500:
        problem = 'server error for an anonymous request'
    elif status not in REFUSALS:
        body = b''
        try:
            body = resp.content[:2000]
        except Exception:
            pass
        if record['kind'] == 'graphql' and b'errors' in body:
            problem = None
        else:
            problem = f'answered {status} without credentials'
    return path, method, status, problem
