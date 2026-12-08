"""Phase 36.3: recurring over- and under-servicing patterns on agreements.

The agreement reconciliation page shows how much of each agreement's
allowance has been used so far (one period). This module looks across
months: an agreement whose usage stayed under UNDER_PCT of its monthly
included hours for every one of the last PATTERN_MONTHS complete months is
**under-serviced** (an upsell / right-sizing signal); one over OVER_PCT for
every one of those months is **over-serviced** (a re-quote signal).

Monthly included hours
    * a retainer billed per cycle (monthly / quarterly / yearly, the prepaid
      ledger's 'cycle' mode): its hours per cycle ÷ months per cycle;
    * any other agreement with an allowance and a fixed term (end date, or
      `term_months`): the allowance spread evenly over the term's months;
    * no allowance (unlimited / flat fee) or an open-ended block: none —
      a monthly percentage would mean nothing, so no pattern is looked for.

Monthly used hours
    Approved time from the prepaid-hour ledger (consumption + overage
    postings dated in the month, reversals netted — the same figures as the
    billing review); an agreement without a ledger counts its qualifying
    time entries started in the month (`Contract.qualifying_time_entries`).

Only full months inside the agreement's dates count: an agreement must have
started on or before the first day of the window and not ended before its
last day. All arithmetic is Decimal.

Alerts (`raise_alerts`, run by `manage.py agreement_usage_alerts` and the
scheduler's `agreement_usage_alerts` task) are idempotent: one
AgreementUsageAlert per agreement, pattern and month (unique constraint),
and one AgreementUsageNotice per person told. The account manager on the
customer's Customer 360 profile is told when they may see the
reconciliation report for that customer; otherwise everyone who holds
`reports_view_financial` across customers and reaches the customer is.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from dateutil.relativedelta import relativedelta
from django.conf import settings as django_settings
from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger('reports')

ZERO = Decimal('0')
HUNDRED = Decimal('100')
CENT = Decimal('0.01')
TENTH = Decimal('0.1')
CYCLE_MONTHS = {'monthly': 1, 'quarterly': 3, 'yearly': 12}

#: Thresholds. Overridable from Django settings (no admin screen: these are
#: install-wide constants, documented in docs/REPORTS.md).
UNDER_PCT = Decimal(str(getattr(django_settings, 'AGREEMENT_UNDER_SERVICED_PCT', 30)))
OVER_PCT = Decimal(str(getattr(django_settings, 'AGREEMENT_OVER_SERVICED_PCT', 130)))
PATTERN_MONTHS = int(getattr(django_settings, 'AGREEMENT_PATTERN_MONTHS', 3))

PERMISSION = 'reports_view_financial'

UNDER = 'under_serviced'
OVER = 'over_serviced'
LABELS = {UNDER: 'Under-serviced (upsell)', OVER: 'Over-serviced (re-quote)'}


def _q2(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


# --- months -------------------------------------------------------------------

def month_start(d):
    return d.replace(day=1)


def next_month(d):
    return month_start(d) + relativedelta(months=1)


def complete_months(as_of, n):
    """First days of the last `n` complete months before `as_of`'s month,
    oldest first."""
    first = month_start(as_of)
    return [first - relativedelta(months=k) for k in range(n, 0, -1)]


def months_between(first, last):
    """First days of every month from `first`'s month to `last`'s, inclusive."""
    out, m = [], month_start(first)
    while m <= last:
        out.append(m)
        m = next_month(m)
    return out


# --- included and used hours ----------------------------------------------------

def term_months(contract):
    """Whole months in the agreement's term (part months round up), or None
    for an open-ended agreement without `term_months`."""
    if contract.start_date and contract.end_date:
        rd = relativedelta(contract.end_date + timedelta(days=1), contract.start_date)
        return max(1, rd.years * 12 + rd.months + (1 if rd.days else 0))
    return contract.term_months or None


def monthly_included_hours(contract):
    """Decimal included hours per month (see module docstring), or None."""
    total = Decimal(contract.total_hours or 0)
    if total <= 0:
        return None
    step = CYCLE_MONTHS.get(contract.billing_frequency)
    if contract.contract_type == 'retainer' and step:
        return total / step
    months = term_months(contract)
    if not months:
        return None
    return total / months


def covers_month(contract, first):
    """True when the agreement runs the whole month starting `first`."""
    last = next_month(first) - timedelta(days=1)
    return (contract.start_date is not None and contract.start_date <= first
            and (contract.end_date is None or contract.end_date >= last))


def used_hours(contracts, start, end):
    """{contract pk: Decimal hours used in [start, end)} — ledger postings
    (approved consumption + overage) when the agreement has a ledger, else
    its qualifying time entries started in the range."""
    from psa.billing import ledger
    contracts = list(contracts)
    out = {}
    if not contracts:
        return out
    totals = ledger.totals_many(contracts, start=start, end=end)
    for c in contracts:
        t = totals.get(c.pk)
        if t is not None:
            out[c.pk] = t['consumed'] + t['overage']
            continue
        minutes = 0
        for m in (c.qualifying_time_entries()
                  .filter(started_at__date__gte=start, started_at__date__lt=end)
                  .values_list('duration_minutes', flat=True)):
            minutes += int(m or 0)
        out[c.pk] = Decimal(minutes) / Decimal(60)
    return out


# --- patterns -----------------------------------------------------------------

@dataclass
class MonthUsage:
    month: date
    used_hours: Decimal
    included_hours: Decimal
    pct: Decimal

    def as_json(self):
        return {'month': self.month.isoformat(), 'used_hours': str(_q2(self.used_hours)),
                'included_hours': str(_q2(self.included_hours)), 'pct': str(self.pct)}


@dataclass
class UsagePattern:
    contract: object
    kind: str | None
    months: list = field(default_factory=list)

    @property
    def label(self):
        return LABELS.get(self.kind, '')

    @property
    def month(self):
        return self.months[-1].month if self.months else None


def classify(pcts, under=None, over=None):
    """UNDER when every percentage is under `under`, OVER when every one is
    over `over`, else None."""
    under = UNDER_PCT if under is None else Decimal(str(under))
    over = OVER_PCT if over is None else Decimal(str(over))
    if not pcts:
        return None
    if all(p < under for p in pcts):
        return UNDER
    if all(p > over for p in pcts):
        return OVER
    return None


def usage_patterns(contracts, as_of=None, months=None, under=None, over=None):
    """UsagePattern for every agreement in `contracts` that has monthly
    included hours and ran the whole window of the last `months` complete
    months before `as_of` (kind None when its usage shows no pattern)."""
    as_of = as_of or timezone.localdate()
    n = PATTERN_MONTHS if months is None else int(months)
    window = complete_months(as_of, n)
    eligible = []
    for c in contracts:
        included = monthly_included_hours(c)
        if included is None or included <= 0:
            continue
        if not all(covers_month(c, m) for m in window):
            continue
        eligible.append((c, included))
    if not eligible:
        return []
    per_month = {m: used_hours([c for c, _ in eligible], m, next_month(m)) for m in window}
    out = []
    for c, included in eligible:
        series = []
        for m in window:
            used = per_month[m].get(c.pk, ZERO)
            pct = (used / included * HUNDRED).quantize(TENTH, rounding=ROUND_HALF_UP)
            series.append(MonthUsage(month=m, used_hours=used, included_hours=included, pct=pct))
        out.append(UsagePattern(contract=c, kind=classify([s.pct for s in series], under, over),
                                months=series))
    return out


# --- who is told ----------------------------------------------------------------

def may_see(user, client_id):
    """True when `user` may open the reconciliation report for this customer."""
    from .access import has_msp_wide_perm, viewer_client_scope
    if user is None or not user.is_active:
        return False
    profile = getattr(user, 'profile', None)
    if profile is not None and getattr(profile, 'is_locked', False):
        return False
    if not has_msp_wide_perm(user, PERMISSION, legacy='staff'):
        return False
    scope = viewer_client_scope(user)
    return scope is None or client_id in scope


def account_manager(client_org_id):
    try:
        from customer360.models import CustomerProfile
    except Exception:  # noqa: BLE001 — Customer 360 not installed
        return None
    p = (CustomerProfile.objects.filter(organization_id=client_org_id)
         .select_related('account_manager').first())
    return p.account_manager if p is not None else None


def recipients(contract):
    """The customer's account manager when they may see the report, else
    every active MSP user holding `reports_view_financial` across customers
    who reaches this customer."""
    from django.contrib.auth.models import User

    from psa.visibility import msp_staff_q

    from .access import has_msp_wide_perm
    cid = contract.client_org_id
    am = account_manager(cid)
    if am is not None and may_see(am, cid):
        return [am]
    out = []
    for u in User.objects.filter(is_active=True).filter(msp_staff_q()).distinct().order_by('pk'):
        # Strict form of the permission (no "any staff" legacy fallback):
        # a broadcast goes only to people whose role names the permission.
        if has_msp_wide_perm(u, PERMISSION, legacy='membership') and may_see(u, cid):
            out.append(u)
    return out


def _wants_email(user):
    profile = getattr(user, 'profile', None)
    try:
        return bool(user.email) and (profile is None or profile.email_notifications)
    except Exception:  # noqa: BLE001
        return bool(user.email)


def _message(alert, contract):
    rows = [f"  {d['month'][:7]}: {d['used_hours']} h used of {d['included_hours']} h included ({d['pct']}%)"
            for d in alert.details]
    if alert.pattern == UNDER:
        head = (f'{contract.client_org.name} used less than {UNDER_PCT}% of the included hours on '
                f'"{contract.name}" in each of the last {alert.window_months} months.')
        tail = 'Consider an upsell conversation or right-sizing the agreement.'
    else:
        head = (f'{contract.client_org.name} used more than {OVER_PCT}% of the included hours on '
                f'"{contract.name}" in each of the last {alert.window_months} months.')
        tail = 'Consider re-quoting the agreement.'
    return head, '\n'.join([head, '', *rows, '', tail])


def _send_emails(notices, alert, contract):
    from core.mailer import brand_name, default_from_email, get_smtp_connection, send_to_recipients, site_url
    from core.models import SystemSetting
    from django.urls import reverse
    todo = [n for n in notices if n.emailed_at is None and _wants_email(n.user)]
    if not todo:
        return 0
    settings = SystemSetting.get_settings()
    connection = get_smtp_connection(settings)
    if connection is None:
        return 0
    head, body = _message(alert, contract)
    link = site_url(settings) + reverse('reports:agreement_reconciliation')
    body = f'{body}\n\nAgreement reconciliation: {link}\n'
    subject = f'[{brand_name(settings)}] {LABELS[alert.pattern]}: {contract.client_org.name} - {contract.name}'
    sent = 0
    for n in todo:
        if send_to_recipients(connection, default_from_email(settings), [n.user.email], subject[:200], body):
            n.emailed_at = timezone.now()
            n.save(update_fields=['emailed_at'])
            sent += 1
    return sent


def raise_alerts(as_of=None, *, email=True):
    """Find patterns on active agreements and alert once per agreement,
    pattern and month. Returns {'checked', 'patterns', 'created', 'notified',
    'emailed'}."""
    from psa.models import Contract

    from .models import AgreementUsageAlert, AgreementUsageNotice
    contracts = (Contract.objects.filter(status='active', total_hours__gt=0)
                 .select_related('client_org').order_by('pk'))
    found = [p for p in usage_patterns(contracts, as_of=as_of) if p.kind]
    stats = {'checked': contracts.count(), 'patterns': len(found), 'created': 0, 'notified': 0, 'emailed': 0}
    for p in found:
        c = p.contract
        try:
            with transaction.atomic():
                alert = AgreementUsageAlert.objects.create(
                    contract=c, client_org_id=c.client_org_id, pattern=p.kind, month=p.month,
                    window_months=len(p.months), details=[m.as_json() for m in p.months])
        except IntegrityError:
            continue   # already raised this month (by this or another run)
        stats['created'] += 1
        notices = []
        for u in recipients(c):
            n, created = AgreementUsageNotice.objects.get_or_create(alert=alert, user=u)
            if created:
                stats['notified'] += 1
            notices.append(n)
        if email:
            try:
                stats['emailed'] += _send_emails(notices, alert, c)
            except Exception:  # noqa: BLE001 — mail trouble never undoes the alert
                logger.warning('agreement usage alert e-mail failed', exc_info=True)
    return stats


def unread_count(user):
    """Unread notices for the bell, limited to customers the user still reaches."""
    from .models import AgreementUsageNotice
    qs = AgreementUsageNotice.objects.filter(user=user, read_at__isnull=True)
    if not qs.exists():
        return 0
    from .access import has_msp_wide_perm, viewer_client_scope
    if not has_msp_wide_perm(user, PERMISSION, legacy='staff'):
        return 0
    scope = viewer_client_scope(user)
    if scope is not None:
        qs = qs.filter(alert__client_org_id__in=scope)
    return qs.count()


def mark_read(user, contract_ids):
    """Mark the user's unread notices on these agreements read (they have
    just been shown on the reconciliation page)."""
    from .models import AgreementUsageNotice
    return (AgreementUsageNotice.objects
            .filter(user=user, read_at__isnull=True, alert__contract_id__in=list(contract_ids))
            .update(read_at=timezone.now()))
