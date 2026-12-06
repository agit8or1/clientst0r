"""Record verification metadata (Phase 116.1).

Any model can be made verifiable:

    from customer360.verification import register_verifiable
    register_verifiable(MyModel, organization_getter=lambda obj: obj.organization,
                        label='Vendor account', edit_perm='assets_edit',
                        default_frequency_days=180)

and then

    info = verification_for(obj)            # VerificationInfo (never None)
    infos = verifications_for(objs)         # {pk: VerificationInfo}, one query per model
    verify(obj, user, source='manual', confidence='high', note='Checked with the customer')
    mark(obj, 'not_applicable', user)       # or 'pending', 'unknown', 'missing'
    is_stale(obj_or_info)

Verification rows live in ``customer360.RecordVerification`` (generic FK).
Documents are different: ``docs.Document`` already has ``owner``,
``last_reviewed_at`` and ``review_interval_days``; they are read through
DocumentAdapter and verifying a document marks it reviewed
(``Document.mark_reviewed``). Nothing is copied.

Writers (verify / mark) do not check permissions; the view
(customer360.views.verify_record) does, and records an AuditLog entry.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Optional

from django.utils import timezone

DEFAULT_FREQUENCY_DAYS = 365

_UNSET = object()


# -- registry ----------------------------------------------------------------

@dataclass(frozen=True)
class Verifiable:
    model: type
    key: str                         # "app_label.model_name"
    organization_getter: Callable    # obj -> Organization or None
    label: str
    edit_perm: str = 'assets_edit'
    default_frequency_days: int = DEFAULT_FREQUENCY_DAYS
    adapter: object = None           # None = RecordVerification rows
    object_check: Optional[Callable] = None   # (request, obj) -> bool, an extra per-record rule


_REGISTRY: dict[str, Verifiable] = {}


def model_key(model_or_obj) -> str:
    meta = model_or_obj._meta
    return f'{meta.app_label}.{meta.model_name}'


def register_verifiable(model, organization_getter, label, *, edit_perm='assets_edit',
                        default_frequency_days=DEFAULT_FREQUENCY_DAYS, adapter=None, object_check=None):
    """Make `model` verifiable. `organization_getter(obj)` returns the
    customer the record belongs to (None = not verifiable, e.g. a global
    record). `edit_perm` is the role permission needed to verify it;
    `object_check(request, obj)` is an optional further rule for one record
    (e.g. a document's own edit rule).
    Registering the same model again replaces the entry (module reloads)."""
    key = model_key(model)
    entry = Verifiable(model=model, key=key, organization_getter=organization_getter, label=str(label),
                       edit_perm=edit_perm, default_frequency_days=int(default_frequency_days),
                       adapter=adapter, object_check=object_check)
    _REGISTRY[key] = entry
    return entry


def unregister_verifiable(model):
    _REGISTRY.pop(model_key(model), None)


def registration_for(model_or_obj) -> Optional[Verifiable]:
    return _REGISTRY.get(model_key(model_or_obj))


def registration_by_key(key) -> Optional[Verifiable]:
    return _REGISTRY.get(key)


def registered():
    return dict(_REGISTRY)


def _require(obj) -> Verifiable:
    reg = registration_for(obj)
    if reg is None:
        raise LookupError(f'{model_key(obj)} is not registered with customer360.verification.')
    return reg


# -- read model ----------------------------------------------------------------

@dataclass
class VerificationInfo:
    key: str
    pk: int
    label: str
    organization_id: Optional[int]
    status: str
    status_label: str
    source: str = ''
    source_label: str = ''
    confidence: str = ''
    confidence_label: str = ''
    last_verified_at: object = None
    verified_by: object = None
    owner: object = None
    frequency_days: int = 0
    note: str = ''
    record_updated_at: object = None
    adapter: str = 'table'           # 'table' | 'document'
    due_at: object = None
    stale: bool = False
    statuses: list = field(default_factory=list)   # statuses `mark` accepts
    pending_proposals: int = 0       # 116.24 documentation proposals awaiting review

    @property
    def proposals_url(self):
        from django.urls import reverse
        if not self.organization_id:
            return ''
        url = reverse('customer360:doc_proposal_list', args=[self.organization_id])
        return f'{url}?status=pending&target={self.key}&target_id={self.pk}'

    @property
    def is_verified(self):
        return self.status == 'verified'

    @property
    def tone(self):
        if self.stale:
            return 'warn'
        return {'verified': 'done', 'missing': 'danger', 'pending': 'open',
                'not_applicable': 'neutral'}.get(self.status, 'neutral')

    @property
    def verify_url(self):
        from django.urls import reverse
        return reverse('customer360:verify', args=[self.key, self.pk])

    @property
    def status_options(self):
        """(value, label) of the statuses the badge's status form offers."""
        from .models import RecordVerification as RV
        labels = dict(RV.STATUS_CHOICES)
        return [(s, labels[s]) for s in self.statuses if s != RV.STATUS_VERIFIED]


def _status_labels():
    from .models import RecordVerification as RV
    return dict(RV.STATUS_CHOICES), dict(RV.SOURCE_CHOICES), dict(RV.CONFIDENCE_CHOICES)


def _due(last, frequency_days):
    if not last or not frequency_days:
        return None
    return last + timedelta(days=int(frequency_days))


def _info_from_row(reg, obj, row, now=None):
    from .models import RecordVerification as RV
    statuses, sources, confidences = _status_labels()
    if row is None:
        # organization_id when the record has one (no query); the getter otherwise.
        org_id = getattr(obj, 'organization_id', None)
        if org_id is None:
            org_id = getattr(reg.organization_getter(obj), 'pk', None)
        status = RV.STATUS_UNKNOWN
        info = VerificationInfo(key=reg.key, pk=obj.pk, label=reg.label,
                                organization_id=org_id, status=status,
                                status_label=statuses[status],
                                frequency_days=reg.default_frequency_days,
                                record_updated_at=getattr(obj, 'updated_at', None))
    else:
        freq = reg.default_frequency_days if row.frequency_days is None else row.frequency_days
        info = VerificationInfo(
            key=reg.key, pk=obj.pk, label=reg.label, organization_id=row.organization_id,
            status=row.status, status_label=statuses.get(row.status, row.status),
            source=row.source, source_label=sources.get(row.source, row.source),
            confidence=row.confidence, confidence_label=confidences.get(row.confidence, ''),
            last_verified_at=row.last_verified_at, verified_by=row.verified_by, owner=row.owner,
            frequency_days=freq, note=row.note, record_updated_at=getattr(obj, 'updated_at', None))
    if info.status == RV.STATUS_VERIFIED:
        info.due_at = _due(info.last_verified_at, info.frequency_days)
    info.stale = _stale(info, now)
    info.statuses = [k for k, _ in RV.STATUS_CHOICES]
    return info


def _stale(info, now=None):
    if info.status != 'verified' or info.due_at is None:
        return False
    return (now or timezone.now()) >= info.due_at


class DocumentAdapter:
    """docs.Document: reads owner / last_reviewed_at / review_interval_days.
    A document is "verified" when it has been reviewed; there is no separate
    reviewer column, so verified_by stays empty."""
    name = 'document'

    def info(self, reg, obj, now=None):
        from .models import RecordVerification as RV
        statuses, sources, _c = _status_labels()
        reviewed = obj.last_reviewed_at
        status = RV.STATUS_VERIFIED if reviewed else RV.STATUS_PENDING
        freq = int(obj.review_interval_days or 0)
        info = VerificationInfo(
            key=reg.key, pk=obj.pk, label=reg.label, organization_id=obj.organization_id,
            status=status, status_label=statuses[status], source=RV.SOURCE_MANUAL,
            source_label=sources[RV.SOURCE_MANUAL], last_verified_at=reviewed, owner=obj.owner,
            frequency_days=freq, record_updated_at=obj.updated_at, adapter=self.name,
            statuses=[RV.STATUS_VERIFIED])
        if reviewed:
            info.due_at = _due(reviewed, freq)
        info.stale = bool(freq) and bool(obj.is_review_overdue) if reviewed else False
        return info

    def verify(self, reg, obj, user, **_kwargs):
        obj.mark_reviewed(user=user)

    def mark(self, reg, obj, status, user):
        raise ValueError('Documents record reviews only; open the document to change its review settings.')


# -- public API ------------------------------------------------------------------

def _row_for(obj):
    from django.contrib.contenttypes.models import ContentType
    from .models import RecordVerification
    ct = ContentType.objects.get_for_model(type(obj))
    return (RecordVerification.objects.select_related('verified_by', 'owner')
            .filter(content_type=ct, object_id=obj.pk).first())


def _pending_proposals(key, pks):
    """{pk: count} of pending 116.24 documentation proposals for records of
    one kind, in one query."""
    from django.db.models import Count
    from .models import DocumentationProposal
    if not pks:
        return {}
    return dict(DocumentationProposal.objects.filter(
        target_key=key, target_id__in=list(pks), status=DocumentationProposal.STATUS_PENDING)
        .values_list('target_id').annotate(n=Count('pk')).values_list('target_id', 'n'))


def verification_for(obj, now=None) -> VerificationInfo:
    """The verification state of `obj` (a registered record), with its count
    of pending documentation proposals."""
    reg = _require(obj)
    if reg.adapter is not None:
        info = reg.adapter.info(reg, obj, now)
    else:
        info = _info_from_row(reg, obj, _row_for(obj), now)
    info.pending_proposals = _pending_proposals(reg.key, [obj.pk]).get(obj.pk, 0)
    return info


def verifications_for(objs, now=None) -> dict:
    """{pk: VerificationInfo} for records of one registered model, in one
    query (plus none for adapter-backed models), plus one for their pending
    documentation proposals."""
    objs = list(objs)
    if not objs:
        return {}
    reg = _require(objs[0])
    pending = _pending_proposals(reg.key, [o.pk for o in objs])
    if reg.adapter is not None:
        out = {o.pk: reg.adapter.info(reg, o, now) for o in objs}
    else:
        from django.contrib.contenttypes.models import ContentType
        from .models import RecordVerification
        ct = ContentType.objects.get_for_model(type(objs[0]))
        rows = {r.object_id: r for r in RecordVerification.objects.select_related('verified_by', 'owner')
                .filter(content_type=ct, object_id__in=[o.pk for o in objs])}
        out = {o.pk: _info_from_row(reg, o, rows.get(o.pk), now) for o in objs}
    for pk, info in out.items():
        info.pending_proposals = pending.get(pk, 0)
    return out


def _get_or_new_row(reg, obj):
    from django.contrib.contenttypes.models import ContentType
    from .models import RecordVerification
    org = reg.organization_getter(obj)
    if org is None:
        raise ValueError('This record belongs to no customer and cannot be verified.')
    ct = ContentType.objects.get_for_model(type(obj))
    row = RecordVerification.objects.filter(content_type=ct, object_id=obj.pk).first()
    if row is None:
        row = RecordVerification(content_type=ct, object_id=obj.pk)
    row.organization_id = org.pk
    return row


def verify(obj, user, source='manual', confidence='', note='', *, owner=_UNSET, frequency_days=_UNSET,
           when=None) -> VerificationInfo:
    """Record that `user` confirmed `obj` is accurate now."""
    from .models import RecordVerification as RV
    reg = _require(obj)
    if reg.adapter is not None:
        reg.adapter.verify(reg, obj, user, source=source, confidence=confidence, note=note)
        return verification_for(obj)
    if source not in dict(RV.SOURCE_CHOICES):
        raise ValueError(f'Unknown verification source: {source}')
    if confidence and confidence not in dict(RV.CONFIDENCE_CHOICES):
        raise ValueError(f'Unknown confidence: {confidence}')
    now = when or timezone.now()
    row = _get_or_new_row(reg, obj)
    row.status = RV.STATUS_VERIFIED
    row.source = source
    row.confidence = confidence or ''
    row.note = (note or '')[:500]
    row.last_verified_at = now
    row.verified_by = user
    row.status_changed_at = now
    row.status_changed_by = user
    if owner is not _UNSET:
        row.owner = owner
    if frequency_days is not _UNSET:
        row.frequency_days = frequency_days
    row.save()
    return _info_from_row(reg, obj, row)


def mark(obj, status, user, note=None) -> VerificationInfo:
    """Set a status other than a fresh verification: pending, unknown, not
    applicable or missing ('verified' is the same as verify()). Keeps the
    last verification date and person as history of the record."""
    from .models import RecordVerification as RV
    reg = _require(obj)
    if status == RV.STATUS_VERIFIED:
        return verify(obj, user)
    if reg.adapter is not None:
        reg.adapter.mark(reg, obj, status, user)
    if status not in dict(RV.STATUS_CHOICES):
        raise ValueError(f'Unknown verification status: {status}')
    row = _get_or_new_row(reg, obj)
    row.status = status
    row.status_changed_at = timezone.now()
    row.status_changed_by = user
    if note is not None:
        row.note = note[:500]
    row.save()
    return _info_from_row(reg, obj, row)


def configure(obj, *, owner=_UNSET, frequency_days=_UNSET) -> VerificationInfo:
    """Set who keeps `obj` accurate and how often it is re-verified, without
    changing its status."""
    reg = _require(obj)
    if reg.adapter is not None:
        raise ValueError('Documents keep their owner and review interval on the document.')
    row = _get_or_new_row(reg, obj)
    if owner is not _UNSET:
        row.owner = owner
    if frequency_days is not _UNSET:
        row.frequency_days = frequency_days
    row.save()
    return _info_from_row(reg, obj, row)


def is_stale(target, now=None) -> bool:
    """True when a verified record's frequency has lapsed. `target` is a
    VerificationInfo or a registered record."""
    if isinstance(target, VerificationInfo):
        if now is None:
            return target.stale
        return _stale(target, now)
    return verification_for(target, now=now).stale


def stale_rows(organization, now=None):
    """RecordVerification rows of `organization` whose verification lapsed
    (for table-backed models; frequency 0 never lapses)."""
    from .models import RecordVerification as RV
    now = now or timezone.now()
    rows = RV.objects.filter(organization=organization, status=RV.STATUS_VERIFIED,
                             last_verified_at__isnull=False).select_related('content_type')
    return [row for row in rows if row_is_stale(row, now)]


def row_is_stale(row, now=None, key=None) -> bool:
    """True when a verified RecordVerification row's frequency has lapsed
    (frequency 0 never lapses). `key` ("app_label.model") saves resolving the
    row's content type when the caller knows it."""
    if row.status != 'verified' or row.last_verified_at is None:
        return False
    if key is None:
        key = f'{row.content_type.app_label}.{row.content_type.model}'
    reg = _REGISTRY.get(key)
    default = reg.default_frequency_days if reg else DEFAULT_FREQUENCY_DAYS
    freq = default if row.frequency_days is None else row.frequency_days
    due = _due(row.last_verified_at, freq)
    return due is not None and (now or timezone.now()) >= due
