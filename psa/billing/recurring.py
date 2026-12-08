"""Phase 102.6: recurring billing gaps - billing in arrears, failed-billing
alerts and an in-app dry run.

* Billing in arrears (`Contract.bill_in_arrears`): the period starting
  `next_billing_date` is invoiced when the next period starts
  (`Contract.billing_due_on`), dated that day, under the same unique
  (agreement, period) key as billing in advance - so each period is billed
  once whichever way. An agreement billed in arrears that is set to cancel at
  the end of its period is billed for that last period and then cancelled.
* Failed-billing alerts: every scheduled or manual run of
  `psa_generate_recurring_invoices` records what went wrong as
  psa.RecurringBillingIssue rows (behind, waiting on a signature, invoice not
  generated, push to accounting failed, held for approval), one open row per
  agreement, kind and period. Open issues are system warnings
  (core.system_warnings), so the warnings digest e-mails them, and they are
  listed on Billing -> Recurring billing. Billing the period resolves them.
* Dry run: `plan()` is what the scheduled run (no catch-up) would do today,
  agreement by agreement, with the amount of each invoice - read-only;
  `dry_run()` stores it as a psa.RecurringBillingRun. Switching automatic
  billing on (the scheduled task) requires a dry run from the last
  DRY_RUN_MAX_AGE_HOURS; switching it off never does.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, models, transaction
from django.utils import timezone

ZERO = Decimal('0')
TASK_TYPE = 'psa_generate_recurring_invoices'
DRY_RUN_MAX_AGE_HOURS = 24
MANAGE_PERMISSION = 'billing_send_invoices'


@dataclass
class PlanRow:
    contract_id: int
    contract: str
    customer: str
    customer_id: int | None
    action: str                 # bill | skip
    period: str = ''
    invoice_date: str = ''
    amount: str = '0.00'
    lines: int = 0
    kind: str = ''              # skip reason code (RecurringBillingIssue kinds + nothing / not_due)
    reason: str = ''
    arrears: bool = False
    line_detail: list = field(default_factory=list)


def candidates(today):
    """The agreements the generator looks at (same filter), plus agreements
    billed in arrears that end at their period end (their last period is
    still billed)."""
    from psa.models import Contract
    qs = (Contract.objects.filter(status='active', next_billing_date__lte=today, paused_at__isnull=True)
          .filter(models.Q(end_date__isnull=True) | models.Q(end_date__gte=today))
          .exclude(billing_frequency='none')
          .exclude(cancel_at_period_end=True, bill_in_arrears=False))
    return qs.select_related('client_org').order_by('client_org__name', 'name', 'pk')


def _row(c, **kw):
    return PlanRow(contract_id=c.pk, contract=c.name, customer=getattr(c.client_org, 'name', ''),
                   customer_id=c.client_org_id, arrears=bool(c.bill_in_arrears), **kw)


def plan(today=None):
    """[PlanRow]: what the scheduled run (--no-catch-up) would do today.
    Read-only: nothing is created, no cursor moves."""
    from psa.models import Invoice

    from .invoicing import lines_total
    today = today or timezone.localdate()
    rows = []
    for c in candidates(today):
        period = c.next_billing_date
        on = c.billing_due_on(period)
        if on is None or on > today:
            rows.append(_row(c, action='skip', kind='not_due', period=period.isoformat(),
                             invoice_date=on.isoformat() if on else '',
                             reason=f'Billed in arrears: the period from {period} is invoiced on {on}.'))
            continue
        esign = c.esign_status(for_billing=True)
        if not esign['satisfied']:
            rows.append(_row(c, action='skip', kind='unsigned', period=period.isoformat(), reason=esign['message']))
            continue
        due = c.billing_periods_due(today)
        if due > 1:
            rows.append(_row(c, action='skip', kind='behind', period=period.isoformat(),
                             reason=f'{due} periods due ({due - 1} missed); not back-billed. Set the next billing '
                                    'date to the current period, or bill the missed periods by hand.'))
            continue
        if Invoice.objects.filter(source_contract=c, billing_period_start=period, is_credit_memo=False).exists():
            rows.append(_row(c, action='skip', kind='nothing', period=period.isoformat(),
                             reason='Already invoiced; the run moves the billing date on.'))
            continue
        try:
            lines = c.recurring_period_lines(period)
        except Exception as exc:  # noqa: BLE001 - reported, never raised from a dry run
            rows.append(_row(c, action='skip', kind='failed', period=period.isoformat(),
                             reason=f'Could not price the period: {exc}'[:300]))
            continue
        if not lines:
            rows.append(_row(c, action='skip', kind='nothing', period=period.isoformat(),
                             reason='Nothing to bill for this period (no amount and no usage).'))
            continue
        rows.append(_row(c, action='bill', period=period.isoformat(), invoice_date=on.isoformat(),
                         amount=str(lines_total(lines)), lines=len(lines),
                         line_detail=[{'description': ln['description'], 'quantity': str(ln['quantity']),
                                       'unit_price': str(ln['unit_price'])} for ln in lines]))
    return rows


def fingerprint(rows):
    raw = json.dumps([[r.contract_id, r.action, r.period, r.amount, r.kind] for r in rows], separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def _counts(rows):
    billed = [r for r in rows if r.action == 'bill']
    total = sum((Decimal(r.amount) for r in billed), ZERO)
    failed = [r for r in rows if r.kind in ('failed', 'push_failed')]
    return len(billed), len(rows) - len(billed), len(failed), total


def can_manage(user):
    """Recurring billing covers every customer, so this page and its
    switch need `billing_send_invoices` for every customer (orgs_with_perm
    None), as MSP staff."""
    from accounts.permission_utils import orgs_with_perm
    from psa.visibility import is_msp_staff
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser:
        return True
    return bool(is_msp_staff(user) and orgs_with_perm(user, MANAGE_PERMISSION) is None)


def dry_run(actor, today=None):
    """Store and return a dry run (RecurringBillingRun kind dry_run)."""
    from psa.models import RecurringBillingRun
    if not can_manage(actor):
        raise PermissionDenied(f"A recurring billing dry run needs '{MANAGE_PERMISSION}'.")
    today = today or timezone.localdate()
    rows = plan(today)
    billed, skipped, failed, total = _counts(rows)
    run = RecurringBillingRun.objects.create(
        kind='dry_run', as_of=today, actor=actor, plan=[asdict(r) for r in rows], billed_count=billed,
        skipped_count=skipped, failed_count=failed, total=total, fingerprint=fingerprint(rows),
        finished_at=timezone.now())
    _audit(actor, f'Recurring billing dry run for {today}: {billed} invoice(s) totalling {total}, '
                  f'{skipped} agreement(s) skipped.', {'run': run.pk, 'fingerprint': run.fingerprint})
    return run


def record_live_run(rows, today, actor=None):
    from psa.models import RecurringBillingRun
    billed, skipped, failed, total = _counts(rows)
    return RecurringBillingRun.objects.create(
        kind='live', as_of=today, actor=actor if getattr(actor, 'pk', None) else None,
        plan=[asdict(r) for r in rows], billed_count=billed, skipped_count=skipped, failed_count=failed,
        total=total, fingerprint=fingerprint(rows), finished_at=timezone.now())


# --- issues ------------------------------------------------------------------------

def issue_key(contract, kind, period):
    return f'{kind}:{contract.pk}:{period.isoformat() if period else "-"}'


def raise_issue(contract, kind, period, message):
    """Open (or refresh) the issue for (agreement, kind, period). Idempotent:
    a run repeated the same day updates the row, never adds one."""
    from psa.models import RecurringBillingIssue
    key = issue_key(contract, kind, period)
    now = timezone.now()
    issue = RecurringBillingIssue.objects.filter(key=key).first()
    if issue is None:
        try:
            with transaction.atomic():
                return RecurringBillingIssue.objects.create(
                    key=key, contract=contract, client_org_id=contract.client_org_id, kind=kind, period=period,
                    message=(message or '')[:5000], first_seen=now, last_seen=now)
        except IntegrityError:
            issue = RecurringBillingIssue.objects.get(key=key)
    RecurringBillingIssue.objects.filter(pk=issue.pk).update(
        message=(message or '')[:5000], last_seen=now, occurrences=models.F('occurrences') + 1,
        resolved_at=None, resolved_by=None, resolution='')
    issue.refresh_from_db()
    return issue


def resolve_for_period(contract, period, resolution='The period was invoiced.'):
    """A period billed resolves its behind / unsigned / failed issues."""
    from psa.models import RecurringBillingIssue
    return RecurringBillingIssue.objects.filter(
        contract=contract, resolved_at__isnull=True, kind__in=('behind', 'unsigned', 'failed')).filter(
        models.Q(period=period) | models.Q(period__lt=period)).update(
        resolved_at=timezone.now(), resolution=resolution[:300])


def resolve_issue(issue, actor, note=''):
    from psa.models import RecurringBillingIssue
    if not can_manage(actor):
        raise PermissionDenied(f"Resolving a recurring billing issue needs '{MANAGE_PERMISSION}'.")
    n = RecurringBillingIssue.objects.filter(pk=issue.pk, resolved_at__isnull=True).update(
        resolved_at=timezone.now(), resolved_by=actor, resolution=(note or 'Marked resolved.')[:300])
    if n:
        _audit(actor, f'Resolved recurring billing issue ({issue.get_kind_display()}) for {issue.contract.name}'
                      + (f': {note}' if note else ''), {'issue': issue.pk, 'key': issue.key})
    return bool(n)


def open_issues():
    from psa.models import RecurringBillingIssue
    return (RecurringBillingIssue.objects.filter(resolved_at__isnull=True)
            .select_related('contract', 'client_org').order_by('-last_seen'))


SEVERITY = {'failed': 'high', 'push_failed': 'medium', 'behind': 'medium', 'unsigned': 'low', 'held': 'low'}


def system_warnings():
    """core.system_warnings entries for open recurring billing issues."""
    from django.urls import reverse
    try:
        url = reverse('psa:recurring_billing')
    except Exception:  # pragma: no cover
        url = ''
    out = []
    for i in open_issues()[:200]:
        out.append({
            'id': f'recurring_billing:{i.key}',
            'severity': SEVERITY.get(i.kind, 'medium'),
            'category': 'recurring_billing',
            'title': f'Recurring billing: {i.get_kind_display().lower()} - '
                     f'{getattr(i.client_org, "name", "")} - {i.contract.name}'[:200],
            'detail': (i.message or '')[:300],
            'action_url': url,
            'action_label': 'Open recurring billing',
            'source_date': i.last_seen,
        })
    return out


# --- automatic billing switch -----------------------------------------------------

def task():
    from core.models import ScheduledTask
    return ScheduledTask.objects.filter(task_type=TASK_TYPE).first()


def latest_dry_run(max_age_hours=DRY_RUN_MAX_AGE_HOURS):
    from psa.models import RecurringBillingRun
    since = timezone.now() - timedelta(hours=max_age_hours)
    return RecurringBillingRun.objects.filter(kind='dry_run', started_at__gte=since).order_by('-started_at').first()


def set_automatic(actor, enabled, *, dry_run_id=None):
    """Switch the scheduled recurring billing on or off. On needs a dry run
    from the last DRY_RUN_MAX_AGE_HOURS (the one the person reviewed)."""
    from core.models import ScheduledTask
    if not can_manage(actor):
        raise PermissionDenied(f"Switching automatic billing needs '{MANAGE_PERMISSION}'.")
    t = task()
    if enabled:
        run = latest_dry_run()
        if run is None or (dry_run_id is not None and str(run.pk) != str(dry_run_id)):
            raise ValueError('Run (and review) a dry run first; automatic billing is switched on only after a '
                             f'dry run from the last {DRY_RUN_MAX_AGE_HOURS} hours.')
        if t is None:
            ScheduledTask.get_or_create_defaults()
            t = task()
        if t is None:
            raise ValueError('The recurring billing task is missing; open Settings -> Scheduler once to create it.')
    if t is None:
        return False
    if t.enabled == bool(enabled):
        return False
    ScheduledTask.objects.filter(pk=t.pk).update(enabled=bool(enabled))
    _audit(actor, f'Automatic recurring billing switched {"on" if enabled else "off"}',
           {'task': t.pk, 'enabled': bool(enabled), 'dry_run': dry_run_id})
    return True


def _audit(actor, description, extra):
    from audit.models import AuditLog
    AuditLog.log(user=actor if getattr(actor, 'pk', None) else None, action='update', organization=None,
                 object_type='psa.RecurringBillingRun', object_id=0, object_repr='Recurring billing',
                 description=description[:500], extra_data=dict({'event': 'recurring_billing'}, **extra))
