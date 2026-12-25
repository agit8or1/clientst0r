"""Provider webhook receiver (roadmap 99.1).

POST /telephony/webhooks/<connection id>/ — no sign-in, CSRF-exempt, and
authenticated only by the provider's signature (no secret in the URL):

1. per-address throttle before anything is read (core.public_throttle);
2. body size cap (api_access.webhook_guard.read_body);
3. the adapter verifies the signature, the timestamp window and the payload;
4. per-connection rate limit, counted only after verification
   (events.ingest_limits, database-backed so every worker shares it);
5. replay claim on the signed material, then permanent de-duplication of
   each event (telephony.ingest).

Refusals are counted on the connection without the payload. Telephony off or
the connection inactive answers 404, the same as an unknown id.
"""
from django.db.models import F
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from api_access import webhook_guard as G
from core.public_throttle import throttled
from events.ingest_limits import allow, throttled_response

from .adapters import adapter_for
from .ingest import ingest
from .models import PROVIDER_SIGNED, TelephonyConnection, TelephonySettings

MAX_BODY = 64 * 1024


def _refused(connection, exc):
    note = f'{timezone.now():%Y-%m-%d %H:%M:%S} UTC: {exc.message}'[:200]
    TelephonyConnection.objects.filter(pk=connection.pk).update(refused_count=F('refused_count') + 1,
                                                                last_refusal=note)
    return exc.response()


def _connection(pk):
    if not TelephonySettings.is_enabled():
        raise Http404
    connection = TelephonyConnection.objects.filter(pk=pk, is_active=True).first()
    adapter = adapter_for(connection) if connection else None
    if adapter is None:
        raise Http404
    return connection, adapter


def _claim_material(request, body):
    signature = request.META.get('HTTP_X_TWILIO_SIGNATURE') or request.META.get('HTTP_X_CST0R_SIGNATURE') or ''
    stamp = request.META.get(G.TIMESTAMP_HEADER) or ''
    return f'{request.get_full_path()}\n{stamp}\n{signature}\n'.encode() + body


@csrf_exempt
@require_POST
@throttled('telephony.webhook', '300/m')
def webhook(request, pk):
    connection, adapter = _connection(pk)
    try:
        body = G.read_body(request, MAX_BODY)
        events = adapter.parse(request, connection, body)
    except G.Refused as exc:
        return _refused(connection, exc)
    receiver = f'telephony:{connection.pk}'
    ok, retry_after = allow(receiver, label=f'Phone system: {connection.name}')
    if not ok:
        return throttled_response(retry_after)
    material = _claim_material(request, body)
    if not G.claim(receiver, material, connection.provider == PROVIDER_SIGNED):
        return G.duplicate_response()
    try:
        applied, duplicates = ingest(connection, events)
    except Exception:
        G.release(receiver, material)
        raise
    return JsonResponse({'ok': True, 'applied': applied, 'duplicates': duplicates})
