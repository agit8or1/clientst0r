"""Phase 71.7: QuickBooks Online and Xero webhooks.

Signatures
  QuickBooks Online  `intuit-signature`: base64(HMAC-SHA256(verifier token, body))
  Xero               `x-xero-signature`: base64(HMAC-SHA256(webhook key, body))

The key is the "verifier token" (Intuit) or "webhooks key" (Xero) from the
provider's developer portal, stored encrypted with the connection's other
credentials (`webhook_key`); it never appears in a URL. Xero's
intent-to-receive check sends correctly and incorrectly signed payloads and
expects 200 for the first and 401 for the second, with an empty body — which is
exactly what the receiver does for every delivery.

The receiver does no provider I/O. Each changed entity becomes one
`webhook_refresh` job; the queue worker re-reads it with the normal bounded
timeouts. A redelivery (same body) is acknowledged and not processed again;
the same entity change arriving in a different body is refused by the job's
unique event key.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging

logger = logging.getLogger('integrations.accounting.webhooks')

SIGNATURE_HEADERS = {
    'quickbooks_online': 'intuit-signature',
    'xero': 'x-xero-signature',
}

# Provider entity name -> what the refresh job re-reads.
QBO_ENTITIES = {'Invoice': 'Invoice', 'Payment': 'Payment', 'CreditMemo': 'Payment',
                'RefundReceipt': 'Payment'}
XERO_CATEGORIES = {'INVOICE': 'Invoice'}


def expected_signature(key: str, body: bytes) -> str:
    mac = hmac.new(key.encode('utf-8'), body, hashlib.sha256).digest()
    return base64.b64encode(mac).decode('ascii')


def verify(connection, headers, body: bytes) -> bool:
    """Constant-time check of the provider's signature header. A connection
    with no webhook key configured accepts nothing."""
    header = SIGNATURE_HEADERS.get(connection.provider_type)
    if not header:
        return False
    key = (connection.get_credentials() or {}).get('webhook_key') or ''
    sent = ''
    for name, value in headers.items():
        if name.lower() == header:
            sent = value or ''
            break
    if not key or not sent:
        return False
    return hmac.compare_digest(sent.strip(), expected_signature(key, body))


def parse_entities(connection, payload):
    """[(entity, id, stamp)] for this connection, plus the number ignored
    (another company / tenant, or an entity type that is not synced)."""
    creds = connection.get_credentials() or {}
    out, ignored = [], 0
    if connection.provider_type == 'quickbooks_online':
        realm = str(creds.get('realm_id') or '')
        for note in payload.get('eventNotifications') or []:
            entities = ((note.get('dataChangeEvent') or {}).get('entities')) or []
            if not realm or str(note.get('realmId') or '') != realm:
                ignored += len(entities)
                continue
            for ent in entities:
                kind = QBO_ENTITIES.get(str(ent.get('name') or ''))
                ext = str(ent.get('id') or '')
                if not kind or not ext:
                    ignored += 1
                    continue
                out.append((kind, ext, str(ent.get('lastUpdated') or ent.get('operation') or '')))
    elif connection.provider_type == 'xero':
        tenant = str(creds.get('tenant_id') or '')
        for ev in payload.get('events') or []:
            kind = XERO_CATEGORIES.get(str(ev.get('eventCategory') or '').upper())
            ext = str(ev.get('resourceId') or '')
            if not tenant or str(ev.get('tenantId') or '') != tenant or not kind or not ext:
                ignored += 1
                continue
            out.append((kind, ext, str(ev.get('eventDateUtc') or '')))
    return out, ignored


def handle(connection, body: bytes):
    """Record a verified delivery and queue a refresh per entity. Raises
    ValueError for a body that is not JSON."""
    from integrations.models import AccountingSyncJob, AccountingWebhookEvent
    from integrations.providers.accounting.base import log_accounting_call
    from integrations.services.accounting_queue import enqueue

    try:
        payload = json.loads(body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f'not JSON: {exc}')
    if not isinstance(payload, dict):
        raise ValueError('not a JSON object')

    entities, ignored = parse_entities(connection, payload)
    created = 0
    for kind, ext, stamp in entities:
        _job, new = enqueue(
            AccountingSyncJob.KIND_WEBHOOK_REFRESH, connection,
            event_key=f'wh:{connection.pk}:{kind}:{ext}:{stamp}'[:160],
            payload={'entity': kind, 'id': ext, 'stamp': stamp})
        created += int(new)
    event = AccountingWebhookEvent.objects.create(
        connection=connection, provider_type=connection.provider_type,
        entity_count=len(entities), jobs_created=created, ignored=ignored,
        summary=', '.join(f'{k} {i}' for k, i, _ in entities[:20])[:500],
        body_sha256=hashlib.sha256(body).hexdigest())
    log_accounting_call(
        connection=connection, action='webhook', resource_type='webhook',
        resource_id=event.pk, success=True,
        request_summary=f'entities={len(entities)} ignored={ignored}',
        response_summary=f'jobs={created}')
    return event
