"""Minimal client for the Clientst0r threat intelligence ingestion API (v1).

Usage:
    CLIENTST0R_URL=https://clientst0r.example.com CLIENTST0R_KEY=... \
        python3 ingest_client.py <source key> observations observations.json

Standard library only. The API key must be limited to the "Threat intelligence
ingestion" resource with write access. The Idempotency-Key is derived from the
body, so re-sending the same file is safe (the stored response comes back).
"""
import hashlib
import json
import os
import sys
import urllib.request


def push(base_url, api_key, source, endpoint, body: bytes, timeout=30):
    req = urllib.request.Request(
        f'{base_url.rstrip("/")}/api/threat-intel/v1/sources/{source}/{endpoint}/', data=body, method='POST',
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json',
                 'Idempotency-Key': hashlib.sha256(body).hexdigest()[:64]})
    with urllib.request.urlopen(req, timeout=timeout) as resp:   # raises HTTPError on 4xx / 5xx
        return json.loads(resp.read().decode('utf-8'))


if __name__ == '__main__':
    source, endpoint, path = sys.argv[1:4]
    with open(path, 'rb') as fh:
        result = push(os.environ['CLIENTST0R_URL'], os.environ['CLIENTST0R_KEY'], source, endpoint, fh.read())
    print(json.dumps(result, indent=2))
