"""Policy profiles: which version is in use, updates and their review (158).

    profile_for(organization)      the Profile a customer is compared with
    sync()                         offers a changed bundled profile for review
    offer(data, user)              the same for a file an administrator imports
    impact(version)                what a proposed version would change
    decide(version, user, approve) and roll_back(version, user)

A profile is declarative data checked by engine.policy; nothing in it is run.
Official profiles come only with a Clientst0r release, whose tag is signed.
Their keys can't be imported, so a file can't pose as an official source.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .engine.policy import PolicyError, load_profile
from .models import (
    CryptoRecord,
    CryptoSecuritySettings,
    ProfileChoice,
    ScopeSwitch,
    StandardVersion,
)

FOLDER = Path(__file__).resolve().parent / 'standards'
BUNDLED = ('nist', 'usg_joint', 'bsi', 'ncsc')
DEFAULT = 'nist'
IMPORT_KINDS = frozenset({'organization', 'customer', 'industry', 'vendor', 'informational'})
MAX_BYTES = 1024 * 1024
IMPACT_CUSTOMERS, IMPACT_RECORDS = 500, 20000
STALE_DAYS = 180


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


@lru_cache(maxsize=8)
def _bundled(key):
    return json.loads((FOLDER / f'{key}.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=32)
def _loaded(sha256, text):
    return load_profile(json.loads(text))


def load(version):
    return _loaded(version.sha256, json.dumps(version.document))


def active(key):
    """The profile in use for a key; the bundled one until a version is stored."""
    row = StandardVersion.objects.filter(key=key, status=StandardVersion.ACTIVE).order_by('-decided_at', '-pk').first()
    if row is not None:
        return load(row)
    if key not in BUNDLED:
        raise ValidationError('This policy is not in use.')
    data = _bundled(key)
    return _loaded(_digest(data), json.dumps(data))


def key_for(organization=None):
    keys = [0] if organization is None else [organization.pk, 0]
    rows = dict(ProfileChoice.objects.filter(organization_key__in=keys).values_list('organization_key', 'profile_key'))
    return next((rows[key] for key in keys if key in rows), DEFAULT)


def profile_for(organization=None):
    return active(key_for(organization))


def profiles_for(organizations):
    """{customer id: Profile} for many customers."""
    chosen = dict(ProfileChoice.objects.values_list('organization_key', 'profile_key'))
    keys = {org.pk: chosen.get(org.pk) or chosen.get(0, DEFAULT) for org in organizations}
    loaded = {key: active(key) for key in set(keys.values())}
    return {pk: loaded[key] for pk, key in keys.items()}


def usable():
    """[(key, title)] of the profiles that can be chosen."""
    rows = {key: _bundled(key)['title'] for key in BUNDLED}
    rows.update(StandardVersion.objects.filter(status=StandardVersion.ACTIVE).values_list('key', 'title'))
    return sorted(rows.items(), key=lambda row: row[1])


def choose(key, user, organization=None):
    if key not in dict(usable()):
        raise ValidationError('Choose a policy from the list.')
    return ProfileChoice.objects.update_or_create(
        organization_key=organization.pk if organization else 0,
        defaults={'organization': organization, 'profile_key': key, 'updated_by': user})[0]


# --- updates -----------------------------------------------------------------------

def _store(data, origin, status, user=None):
    return StandardVersion.objects.get_or_create(key=data['key'], sha256=_digest(data), defaults={
        'version': data['version'], 'title': data['title'], 'document': data, 'origin': origin, 'status': status,
        'created_by': user, 'decided_at': timezone.now() if status == StandardVersion.ACTIVE else None})


def sync():
    """Record the bundled profiles. The first version is in use at once; a
    changed one waits for review. Returns how many now wait."""
    waiting = 0
    for key in BUNDLED:
        first = not StandardVersion.objects.filter(key=key).exists()
        _row, new = _store(_bundled(key), 'bundled', StandardVersion.ACTIVE if first else StandardVersion.PROPOSED)
        waiting += new and not first
    return waiting


def _no_constant(name):
    raise ValueError(name)


def offer(raw, user):
    """Store an imported profile for review, or ValidationError."""
    if len(raw) > MAX_BYTES:
        raise ValidationError('The file is larger than 1 MB.')
    try:
        data = json.loads(raw.decode('utf-8'), parse_constant=_no_constant)
        load_profile(data)
    except (ValueError, RecursionError, PolicyError) as exc:
        reason = str(exc) if isinstance(exc, PolicyError) else 'it is not a valid JSON file'
        raise ValidationError(f'This policy cannot be used: {reason}.') from exc
    if data['key'] in BUNDLED:
        raise ValidationError('This name belongs to an official policy. Those come only with a Clientst0r release.')
    if data['kind'] not in IMPORT_KINDS:
        raise ValidationError('An imported policy can be an organization, customer, industry, vendor or informational '
                              'policy. It cannot present itself as a government requirement.')
    row, new = _store(data, 'imported', StandardVersion.PROPOSED, user)
    if not new:
        raise ValidationError('This version is already stored.')
    return row


def _rules(profile):
    return {rule['id']: rule for rule in profile.rules} if profile else {}


def changes(old, new):
    """What differs between two profiles, by rule."""
    before, after = _rules(old), _rules(new)
    return {'added': [after[key]['title'] for key in sorted(after.keys() - before.keys())],
            'removed': [before[key]['title'] for key in sorted(before.keys() - after.keys())],
            'changed': [after[key]['title'] for key in sorted(after.keys() & before.keys()) if after[key] != before[key]]}


def _in_use(key):
    try:
        return active(key)
    except ValidationError:
        return None


def impact(row):
    """Counts of what an approval would change, from the records on file."""
    from . import assessment
    old, new, now = _in_use(row.key), load(row), timezone.now()
    moved, customers, assets = Counter(), set(), set()
    switches = ScopeSwitch.objects.filter(site_key=0, enabled=True).select_related('organization').order_by('pk')
    affected = [s.organization_id for s in switches[:IMPACT_CUSTOMERS] if key_for(s.organization) == row.key]
    rows = CryptoRecord.objects.filter(organization__in=affected, retired_at=None).select_related('current').order_by('organization_id', 'pk')
    for record in rows[:IMPACT_RECORDS]:
        before = assessment.judge(record, old, now).outcome if old else 'unknown'
        after = assessment.judge(record, new, now).outcome
        if before != after:
            moved[(before, after)] += 1
            customers.add(record.organization_id)
            assets.add(record.asset_id or f'r{record.pk}')
    labels = dict(assessment.OUTCOMES)
    return {'rules': changes(old, new), 'using': len(affected), 'customers': len(customers), 'assets': len(assets),
            'partial': switches.count() > IMPACT_CUSTOMERS or rows.count() > IMPACT_RECORDS,
            'moved': [(labels[a], labels[b], n) for (a, b), n in moved.most_common()]}


# --- review ------------------------------------------------------------------------

def _activate(row, user, note):
    StandardVersion.objects.filter(key=row.key, status=StandardVersion.ACTIVE).update(status=StandardVersion.SUPERSEDED)
    row.status, row.decided_by, row.decided_at, row.note = StandardVersion.ACTIVE, user, timezone.now(), note[:300]
    row.save()
    # Judge what is on file again; nothing has to be collected for it.
    ScopeSwitch.objects.filter(site_key=0).update(attempted_at=None)


def _locked(row):
    list(StandardVersion.objects.select_for_update().filter(key=row.key))
    return StandardVersion.objects.get(pk=row.pk)


def decide(row, user, approve, note=''):
    with transaction.atomic():
        row = _locked(row)
        if row.status != StandardVersion.PROPOSED:
            raise ValidationError('This version was already reviewed.')
        if CryptoSecuritySettings.get().two_person_approval and row.created_by_id == user.pk:
            raise PermissionDenied('Someone other than the person who imported it has to approve it.')
        if approve:
            _activate(row, user, note)
        else:
            row.status, row.decided_by, row.decided_at = StandardVersion.REJECTED, user, timezone.now()
            row.note = note[:300]
            row.save()
    return row


def roll_back(row, user, note=''):
    with transaction.atomic():
        row = _locked(row)
        if row.status != StandardVersion.SUPERSEDED:
            raise ValidationError('Only a version that was in use before can be brought back.')
        _activate(row, user, note)
    return row


def stale(profile, today=None):
    """Nobody has checked the publications behind this version for half a year."""
    from datetime import date
    reviewed = date.fromisoformat(profile.reviewed)
    return ((today or timezone.localdate()) - reviewed).days > STALE_DAYS
