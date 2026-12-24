"""Caller matching by normalized number (roadmap 99.3).

* Only exact E.164 equality against ``PhoneIndex`` counts. Never names,
  never partial digits.
* One contact (or one customer's main number) -> ``single``.
* Several contacts, or several customers -> ``ambiguous``: every candidate
  is kept and a technician chooses; nothing is picked automatically.
* A match is a hint for the technician, never identity or authorization:
  the call pages label the caller "unverified".
"""
from django.db import transaction

from .models import MATCH_AMBIGUOUS, MATCH_NONE, MATCH_SINGLE, PhoneIndex
from .numbers import to_e164

ORG_FIELDS = ('phone', 'primary_contact_phone')


def index_region():
    from .models import TelephonyConnection
    conn = TelephonyConnection.objects.filter(is_active=True).order_by('pk').first()
    return (conn.default_region if conn else 'US') or 'US'


def _replace(kind, object_id, org_id, numbers, region):
    """numbers: {source_field: raw}. Rewrites this record's index rows."""
    PhoneIndex.objects.filter(kind=kind, object_id=object_id).delete()
    rows = []
    for field, raw in numbers.items():
        e164 = to_e164(raw, region)
        if e164 and org_id:
            rows.append(PhoneIndex(number_e164=e164, kind=kind, object_id=object_id,
                                   organization_id=org_id, source_field=field))
    PhoneIndex.objects.bulk_create(rows)
    return len(rows)


def refresh_contact(contact, region=None):
    return _replace(PhoneIndex.KIND_CONTACT, contact.pk, contact.organization_id,
                    {'phone': contact.phone}, region or index_region())


def refresh_organization(org, region=None):
    return _replace(PhoneIndex.KIND_ORGANIZATION, org.pk, org.pk,
                    {f: getattr(org, f, '') for f in ORG_FIELDS}, region or index_region())


def forget(kind, object_id):
    PhoneIndex.objects.filter(kind=kind, object_id=object_id).delete()


def rebuild_all():
    """Rebuild the whole index. Returns the number of rows written."""
    from assets.models import Contact
    from core.models import Organization
    region = index_region()
    total = 0
    with transaction.atomic():
        PhoneIndex.objects.all().delete()
        for contact in Contact.objects.only('pk', 'organization_id', 'phone').exclude(phone='').iterator():
            total += refresh_contact(contact, region)
        for org in Organization.objects.only('pk', *ORG_FIELDS).iterator():
            total += refresh_organization(org, region)
    return total


def match_number(e164):
    """(match_state, candidates, client_org_id, contact_id) for an E.164 number."""
    if not e164:
        return MATCH_NONE, [], None, None
    rows = list(PhoneIndex.objects.filter(number_e164=e164, organization__is_active=True)
                .order_by('kind', 'object_id').values('kind', 'object_id', 'organization_id'))
    candidates = [{'kind': r['kind'], 'id': r['object_id'], 'org': r['organization_id']} for r in rows]
    if not candidates:
        return MATCH_NONE, [], None, None
    orgs = {c['org'] for c in candidates}
    contacts = sorted({c['id'] for c in candidates if c['kind'] == PhoneIndex.KIND_CONTACT})
    if len(orgs) > 1 or len(contacts) > 1:
        return MATCH_AMBIGUOUS, candidates, None, None
    return MATCH_SINGLE, candidates, orgs.pop(), (contacts[0] if contacts else None)


def apply_match(call):
    """Set the call's match from its remote number (unless a person confirmed one)."""
    from .models import MATCH_CONFIRMED
    if call.match_state == MATCH_CONFIRMED:
        return
    state, candidates, org_id, contact_id = match_number(call.remote_e164)
    call.match_state, call.match_candidates = state, candidates
    call.client_org_id, call.contact_id = org_id, contact_id
