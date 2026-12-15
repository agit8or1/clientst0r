"""Minimal client for the Clientst0r threat intelligence ingestion API (v1).

Usage:
    CLIENTST0R_URL=https://clientst0r.example.com CLIENTST0R_KEY=... \
        python3 ingest_client.py <source key> observations observations.json

Standard library only. The API key must be limited to the "Threat intelligence
ingestion" resource with write access. The Idempotency-Key is derived from the
body, so re-sending the same file is safe (the stored response comes back).
"""
import hashlib
import http.client
import json
import os
import re
import sys
from urllib.parse import quote, urlsplit

_SEGMENT = re.compile(r'^[A-Za-z0-9_.-]{1,100}$')


def push(base_url, api_key, source, endpoint, body: bytes, timeout=30):
    """POST `body`; returns the decoded JSON response. HTTPS only: the API key
    is a bearer token and must never travel in clear text (and no other URL
    scheme, such as file:, can be reached through this client)."""
    url = urlsplit(base_url)
    if url.scheme != 'https' or not url.hostname or url.username or url.password:
        raise ValueError('CLIENTST0R_URL must be an https:// URL without credentials')
    if not (_SEGMENT.match(source) and _SEGMENT.match(endpoint)):
        raise ValueError('source and endpoint must be plain path segments')
    path = f'{url.path.rstrip("/")}/api/threat-intel/v1/sources/{quote(source)}/{quote(endpoint)}/'
    conn = http.client.HTTPSConnection(url.hostname, url.port or 443, timeout=timeout)
    try:
        conn.request('POST', path, body=body, headers={
            'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json',
            'Idempotency-Key': hashlib.sha256(body).hexdigest()[:64]})
        resp = conn.getresponse()
        data = resp.read()
    finally:
        conn.close()
    if resp.status >= 400:
        raise RuntimeError(f'HTTP {resp.status}: {data[:500].decode("utf-8", "replace")}')
    return json.loads(data.decode('utf-8'))


if __name__ == '__main__':
    source, endpoint, path = sys.argv[1:4]
    with open(path, 'rb') as fh:
        result = push(os.environ['CLIENTST0R_URL'], os.environ['CLIENTST0R_KEY'], source, endpoint, fh.read())
    print(json.dumps(result, indent=2))
