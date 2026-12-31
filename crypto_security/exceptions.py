"""Time-limited exceptions to a finding (158).

    ask(finding, user, **fields)      a request; nothing changes yet
    decide(row, user, approve, note)  by someone other than the requester
    revoke(row, user, note)
    end_due(today)                    expired ones go back to review

An exception never removes the finding, its class or its records.
"""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .findings import log
from .models import CryptoException, Finding
from .portal import missing_consent


def ask(finding, user, **fields):
    row = CryptoException(organization=finding.organization, finding=finding, requested_by=user,
                          effective_from=timezone.localdate(), **fields)
    row.full_clean()
    if finding.exceptions.filter(status__in=(CryptoException.PENDING, CryptoException.APPROVED)).exists():
        raise ValidationError('This finding already has an exception or a request.')
    row.save()
    log(finding, 'exception', after='requested', note=row.justification, actor=user)
    return row


def _locked(row):
    return CryptoException.objects.select_for_update().select_related('finding').get(pk=row.pk)


def _move(finding, status, note, actor=None):
    log(finding, 'status', finding.status, status, note, actor)
    Finding.objects.filter(pk=finding.pk).update(status=status, updated_at=timezone.now())


def decide(row, user, approve, note=''):
    with transaction.atomic():
        row = _locked(row)
        if row.status != CryptoException.PENDING:
            raise ValidationError('This request was already decided.')
        if row.requested_by_id == user.pk:
            raise PermissionDenied('Someone other than the requester has to decide this.')
        if approve and row.expires_on <= timezone.localdate():
            raise ValidationError('The end date has passed. Ask again with a new date.')
        why = missing_consent(row) if approve else ''
        if why:
            raise ValidationError(f'{why} Withdraw the question to decide without an answer.')
        row.status = CryptoException.APPROVED if approve else CryptoException.REJECTED
        row.decided_by, row.decided_at = user, timezone.now()
        row.save()
        log(row.finding, 'exception', after=row.status, note=note, actor=user)
        if approve:
            _move(row.finding, 'accepted_risk', f'Exception until {row.expires_on}', user)
    return row


def revoke(row, user, note=''):
    with transaction.atomic():
        row = _locked(row)
        if row.status not in (CryptoException.PENDING, CryptoException.APPROVED):
            raise ValidationError('This exception has already ended.')
        _end(row, CryptoException.REVOKED, note, user)
    return row


def _end(row, status, note, actor=None):
    was_approved = row.status == CryptoException.APPROVED
    row.status = status
    row.save()
    log(row.finding, 'exception', after=status, note=note, actor=actor)
    if was_approved and row.finding.status == 'accepted_risk':
        _move(row.finding, 'under_review', 'The exception ended.', actor)


def end_due(today=None):
    today, ended = today or timezone.localdate(), 0
    due = CryptoException.objects.filter(status__in=(CryptoException.PENDING, CryptoException.APPROVED),
                                         expires_on__lte=today).values_list('pk', flat=True)
    for pk in list(due):
        with transaction.atomic():
            row = CryptoException.objects.select_for_update().select_related('finding').get(pk=pk)
            if row.status in (CryptoException.PENDING, CryptoException.APPROVED):
                _end(row, CryptoException.EXPIRED, 'The end date was reached.')
                ended += 1
    return ended
