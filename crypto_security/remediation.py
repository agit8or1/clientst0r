"""Tickets, projects and draft quotes from findings and plans (158).

Nothing is sent to a customer: a ticket is staff-only and a quote is a draft.
Closing a ticket never resolves a finding. It moves the finding to "Pending
verification", and current evidence decides.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from threat_exposure.remediation import ActionUnavailable, new_ticket

from . import access, findings, switches
from .engine.planning import LEVEL_ORDER
from .models import (
    CryptoSecuritySettings,
    Finding,
    FindingTicket,
    MigrationPlan,
    ScopeSwitch,
)

MAX_GROUP = 50
WAITING = frozenset({'new', 'under_review', 'confirmed', 'approved', 'scheduled', 'in_progress', 'reopened'})
# (permission of this module, permission of the target page)
RULES = {'ticket': ('crypto_create_tickets', 'tickets_create'), 'project': ('crypto_create_projects', None),
         'quote': ('crypto_create_quotes', 'crm_manage_pipeline')}


def _service_desk(org):
    from psa.feature_flags import is_psa_enabled_for_client
    return bool(is_psa_enabled_for_client(org))


def _target_allows(user, org, flag):
    from accounts.permission_utils import has_perm_for_org
    return flag is None or user.is_superuser or has_perm_for_org(user, org, flag)


def can_create(user, org, kind):
    ours, theirs = RULES[kind]
    if not (switches.feature_enabled('remediation_enabled') and switches.scope_enabled(org.pk) and access.has_perm(user, org, ours)):
        return False
    if kind == 'project':
        from core.feature_gates import feature_on
        if not feature_on('projects_enabled'):
            return False
    return _service_desk(org) and _target_allows(user, org, theirs)


def _require(user, org, kind):
    if not can_create(user, org, kind):
        raise PermissionDenied(f'You can\'t create a {kind} here, or the remediation workflow or service desk is off.')


# --- tickets -----------------------------------------------------------------------

def _line(finding):
    link = reverse('crypto_security:finding_detail', args=[finding.organization_id, finding.number])
    due = f', policy date {finding.deadline:%Y-%m-%d}' if finding.deadline else ''
    return f'- {finding} ({finding.get_level_display()}{due})\n  {finding.explanation.get("action", "")}\n  {link}'


def _body(rows):
    return ('\n'.join(_line(row) for row in rows) + '\n\nClosing this ticket does not resolve a finding. '
            'Collect new evidence, or import it, so the next assessment can confirm the change.')


def open_ticket(finding):
    link = finding.tickets.filter(ticket__status__is_terminal=False).select_related('ticket').first()
    return link.ticket if link else None


def make_ticket(org, rows, user=None):
    """(ticket, how many findings it covers). Findings that have an open ticket
    are left out, so asking twice gives no second ticket. `user` None: a rule."""
    if user is not None:
        _require(user, org, 'ticket')
    if len(rows) > MAX_GROUP:
        raise ValidationError(f'Choose at most {MAX_GROUP} findings.')
    with transaction.atomic():
        ScopeSwitch.objects.select_for_update().filter(organization=org, site_key=0).first()
        todo = [row for row in Finding.objects.filter(organization=org, pk__in=[r.pk for r in rows])
                if row.is_open and open_ticket(row) is None]
        if not todo:
            raise ValidationError('Every chosen finding is closed or already has an open ticket.')
        title = todo[0].title if len(todo) == 1 else f'{len(todo)} findings to work on'
        top = min(todo, key=lambda row: LEVEL_ORDER.index(row.level))
        ticket = new_ticket(org, subject=f'[Cryptography] {title}', description=_body(todo), severity=top.level,
                            user=user, automated=user is None)
        for row in todo:
            FindingTicket.objects.create(finding=row, ticket=ticket, created_by=user)
            findings.log(row, 'ticket', after=ticket.ticket_number, actor=user)
    return ticket, len(todo)


def follow_tickets(organization):
    """Findings whose tickets are all closed wait for evidence from now on."""
    moved = 0
    for row in Finding.objects.filter(organization=organization, status__in=WAITING, tickets__isnull=False).distinct():
        newest = row.tickets.select_related('ticket__status').first()
        if open_ticket(row) is None and not row.events.filter(kind='status', before__in=WAITING,
                                                              after='pending_verification',
                                                              at__gte=newest.created_at).exists():
            findings.log(row, 'status', row.status, 'pending_verification', 'The ticket was closed')
            row.status = 'pending_verification'
            row.save(update_fields=['status', 'updated_at'])
            moved += 1
    return moved


def automatic_ticket(organization):
    """One ticket for every new finding at or above the level the rule names, or None.
    Several findings share it, so a bad import can't fill the service desk."""
    level = CryptoSecuritySettings.get().auto_ticket_level
    if not level or not switches.feature_enabled('remediation_enabled') or not _service_desk(organization):
        return None
    levels = LEVEL_ORDER[:LEVEL_ORDER.index(level) + 1]
    rows = Finding.objects.filter(organization=organization, level__in=levels, status__in=('new', 'reopened'))
    todo = [row for row in rows[:MAX_GROUP] if open_ticket(row) is None]
    return make_ticket(organization, todo)[0] if todo else None


# --- project and quote -------------------------------------------------------------

def _locked(plan):
    row = MigrationPlan.objects.select_for_update().select_related('organization').get(pk=plan.pk)
    if row.status != MigrationPlan.APPROVED:
        raise ValidationError('Approve the plan first.')
    return row


def _decimal(text):
    return None if text is None else Decimal(text)


def make_project(plan, user):
    """(project, created): a milestone per phase and a task per finding."""
    from psa.models import Project, ProjectTask
    _require(user, plan.organization, 'project')
    with transaction.atomic():
        row = _locked(plan)
        if row.project_id:
            return row.project, False
        phases = row.approved_plan['phases']
        # The project page shows its budget to everyone who can open it.
        shown = switches.feature_enabled('costs_enabled') and access.has_perm(user, row.organization, 'crypto_view_costs')
        project = Project.objects.create(
            organization=row.organization, client_org=row.organization, name=row.name, status='planning', owner=user,
            description=f'From the migration plan "{row.name}": {row.approved_plan["scenario"]}.',
            due_date=max(date.fromisoformat(i['on']) for p in phases for i in p['work']), budget_amount=row.budget if shown else None)
        for phase in phases:
            last = max(i['on'] for i in phase['work'])
            parent = ProjectTask.objects.create(project=project, title=phase['label'], is_milestone=True, due_date=last)
            ProjectTask.objects.bulk_create([ProjectTask(
                project=project, parent=parent, title=i['title'][:300], due_date=i['on'],
                estimated_hours=_decimal(i['hours']),
                description='Done when a new assessment shows it, not when this task is closed.') for i in phase['work']])
        row.project = project
        row.save(update_fields=['project'])
    return project, True


def _lines(plan):
    """[(phase, title, price)] with a price, and the titles without one."""
    priced, open_ = [], []
    for phase in plan.approved_plan['phases']:
        for item in phase['work']:
            if item['price'] is None:
                open_.append(item['title'])
            elif Decimal(item['price']):
                priced.append((phase['label'], item['title'], Decimal(item['price'])))
    return priced, open_


def make_quote(plan, user):
    """(draft quote, created). Work without a known price is named in the text, never priced at zero."""
    from psa.models import Quote, QuoteLineItem
    from tax.document_hooks import default_tax_rate
    _require(user, plan.organization, 'quote')
    if not access.has_perm(user, plan.organization, 'crypto_view_costs'):
        raise PermissionDenied('A quote needs the permission to see costs.')
    with transaction.atomic():
        row = _locked(plan)
        if row.quote_id:
            return row.quote, False
        priced, unpriced = _lines(row)
        if not priced:
            raise ActionUnavailable('No work in this plan has a price yet.')
        text = f'From the migration plan "{row.name}".'
        if unpriced:
            text += '\n\nNot included, because the price is not known yet:\n' + '\n'.join(f'- {t}' for t in unpriced)
        quote = Quote.objects.create(
            organization=row.organization, client_org=row.organization, title=row.name, description=text,
            status='draft', created_by=user, tax_rate=default_tax_rate(row.organization),
            valid_until=timezone.localdate() + timedelta(days=30))
        QuoteLineItem.objects.bulk_create([QuoteLineItem(
            quote=quote, sort_order=n, description=f'{phase}: {title}'[:300], quantity=1, unit_price=amount)
            for n, (phase, title, amount) in enumerate(priced)])
        quote.recompute_totals()
        row.quote = quote
        row.save(update_fields=['quote'])
    return quote, True
