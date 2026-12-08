"""
Tickets for missing critical documentation (Phase 116.22).

A documentation standard with "open tickets" on, and at least one
requirement marked critical, opens one PSA ticket per customer while any of
its critical requirements is unmet (an accepted exception counts as met).

    run(now=None, orgs=None) -> RunSummary

Rules:
* PSA must be on; customers with an outside PSA keep their tickets there
  and are skipped (psa.feature_flags.client_has_external_psa).
* Never a second ticket for the same customer and standard while the last
  one is still open (status not terminal).
* After that ticket is closed, a new one is opened only once
  REOPEN_AFTER_DAYS have passed and the documentation is still missing.
* Tickets are internal (staff visibility, hidden from the customer portal)
  and list the unmet critical requirements with the readiness page link.

Nothing else is written; scoring stays a pure read (readiness.scoring).
"""
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import DocumentationStandard, MissingDocumentationTicket

logger = logging.getLogger(__name__)

REOPEN_AFTER_DAYS = 7


@dataclass
class RunSummary:
    skipped_reason: str = ''
    standards: int = 0
    customers: int = 0
    opened: list = field(default_factory=list)      # MissingDocumentationTicket rows
    already_open: int = 0
    waiting: int = 0                                  # closed recently, still missing
    errors: int = 0


def ticket_standards():
    """Active standards that open tickets and have a critical requirement."""
    return list(DocumentationStandard.objects
                .filter(is_active=True, open_tickets=True, requirements__is_critical=True)
                .distinct().prefetch_related('requirements').order_by('name'))


def _ticket_defaults():
    from psa.models import Queue, TicketPriority, TicketStatus, TicketType
    queue = Queue.objects.filter(is_active=True).first() or Queue.objects.first()
    status = TicketStatus.objects.filter(slug='new').first() or TicketStatus.objects.first()
    priority = (TicketPriority.objects.filter(code='P3').first()
                or TicketPriority.objects.first())
    ticket_type = TicketType.objects.filter(is_active=True).first() or TicketType.objects.first()
    if not all([queue, status, priority, ticket_type]):
        return None
    return {'queue': queue, 'status': status, 'priority': priority, 'ticket_type': ticket_type}


def _is_open(row):
    return row.ticket_id is not None and row.ticket is not None and not row.ticket.status.is_terminal


def _description(org, sres, missing):
    lines = [
        f'Critical documentation required by the standard "{sres.standard.name}" '
        f'(version {sres.standard.version}) is missing for {org.name}.',
        '',
    ]
    for r in missing:
        lines.append(f'- {r.requirement.title}: {r.explanation}')
        if r.fix is not None:
            lines.append(f'  Fix: {r.fix.label} ({r.fix.url})')
    lines += [
        '',
        'Readiness for this customer: ' + reverse('readiness:org_readiness', args=[org.pk]),
        'This ticket was opened by the scheduled readiness check. Close it once the documentation '
        'is in place, or record an exception on the readiness page.',
    ]
    return '\n'.join(lines)


def _audit(org, row, ticket):
    try:
        from audit.models import AuditLog
        AuditLog.log(
            user=None, action='create', organization=org, object_type='psa.Ticket',
            object_id=ticket.pk, object_repr=str(ticket.ticket_number)[:255],
            description=(f'Opened ticket {ticket.ticket_number} for missing documentation '
                         f'(standard "{row.standard.name}")')[:1000],
            extra_data={'event': 'readiness_missing_doc_ticket', 'standard_id': row.standard_id,
                        'requirement_ids': row.requirement_ids})
    except Exception:  # auditing must never stop the run
        logger.exception('readiness ticket audit failed')


def run(now=None, orgs=None):
    from core.models import Organization
    from psa.feature_flags import client_has_external_psa, is_psa_enabled
    from psa.models import Ticket

    from .scoring import evaluate_many

    summary = RunSummary()
    now = now or timezone.now()
    if not is_psa_enabled():
        summary.skipped_reason = 'PSA is off.'
        return summary
    standards = ticket_standards()
    summary.standards = len(standards)
    if not standards:
        summary.skipped_reason = 'No active standard opens tickets for critical requirements.'
        return summary
    defaults = _ticket_defaults()
    if defaults is None:
        summary.skipped_reason = 'Ticket defaults are missing; seed the PSA reference data first.'
        return summary

    orgs = list(orgs if orgs is not None else Organization.objects.filter(is_active=True))
    orgs = [o for o in orgs if not client_has_external_psa(o)]
    summary.customers = len(orgs)
    results = evaluate_many(orgs, standards=standards, now=now)
    for org in orgs:
        for sres in results[org.pk].standards:
            missing = [r for r in sres.unmet if r.requirement.is_critical]
            if not missing:
                continue
            last = (MissingDocumentationTicket.objects
                    .filter(organization=org, standard=sres.standard)
                    .select_related('ticket__status').first())
            if last is not None:
                if _is_open(last):
                    summary.already_open += 1
                    continue
                if last.created_at > now - timedelta(days=REOPEN_AFTER_DAYS):
                    summary.waiting += 1
                    continue
            try:
                with transaction.atomic():
                    ticket = Ticket.objects.create(
                        organization=org,
                        subject=(f'Missing documentation: {sres.standard.name} '
                                 f'({len(missing)} critical)')[:300],
                        description=_description(org, sres, missing),
                        source='readiness', visibility='staff', client_can_view=False,
                        **defaults)
                    row = MissingDocumentationTicket.objects.create(
                        organization=org, standard=sres.standard, ticket=ticket,
                        requirement_ids=[r.requirement.pk for r in missing])
            except Exception:
                logger.exception('readiness ticket for org %s standard %s failed',
                                 org.pk, sres.standard.pk)
                summary.errors += 1
                continue
            _audit(org, row, ticket)
            summary.opened.append(row)
    return summary
