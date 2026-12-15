"""
Per-customer AI spend, enforced atomically, per day and per calendar month.

`reserve()` takes the worst-case cost with a single conditional UPDATE —
reserved + spent + amount must stay within the ceiling — so any number of
concurrent runs (several workers, retries, a double-click) can never push a
customer past its budget. It does this for the day (the ceiling passed in,
from AIBusinessPolicy.daily_budget_cents) and then for the month
(AIBusinessPolicy.monthly_budget_cents, read here; blank = no monthly
ceiling, but the month is still tracked), and finally for the whole
installation's month (AIInstallationSettings.monthly_budget_cents, a
superuser setting; blank = no installation-wide cap, still tracked). If a
later ceiling refuses, the earlier reservations are given back. `settle()` swaps the reservation for the actual
cost once the provider has answered; `release()` gives it back on failure.

Every AI path that reserves here — ticket analysis, Rem0te jobs and AI
Troubleshoot — counts against the same day and month.

Amounts are in 1/100 cent; the policy ceilings are in cents.
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Case, F, PositiveBigIntegerField, Value, When
from django.db.models.lookups import LessThanOrEqual
from django.utils import timezone


def _day_row(organization):
    from psa_ai.models import AIBudgetDay
    day = timezone.localdate()
    try:
        with transaction.atomic():
            AIBudgetDay.objects.get_or_create(organization=organization, day=day)
    except IntegrityError:
        pass  # created by a concurrent request
    return AIBudgetDay.objects.filter(organization=organization, day=day)


# Kept for callers that used the old name.
_row = _day_row


def month_start(day=None):
    day = day or timezone.localdate()
    return day.replace(day=1)


def _month_row(organization):
    from psa_ai.models import AIBudgetMonth
    month = month_start()
    try:
        with transaction.atomic():
            AIBudgetMonth.objects.get_or_create(organization=organization, month=month)
    except IntegrityError:
        pass
    return AIBudgetMonth.objects.filter(organization=organization, month=month)


def monthly_ceiling(organization):
    """This month's ceiling in 1/100 cent, or None for no monthly ceiling."""
    from psa_ai.models import AIBusinessPolicy
    cents = (AIBusinessPolicy.objects.filter(organization=organization)
             .values_list('monthly_budget_cents', flat=True).first())
    return None if cents is None else cents * 100


def _install_row():
    from psa_ai.models import AIBudgetInstallMonth
    month = month_start()
    try:
        with transaction.atomic():
            AIBudgetInstallMonth.objects.get_or_create(month=month)
    except IntegrityError:
        pass
    return AIBudgetInstallMonth.objects.filter(month=month)


def installation_ceiling():
    """The installation-wide monthly cap in 1/100 cent, or None for no cap."""
    from psa_ai.models import AIInstallationSettings
    cents = AIInstallationSettings.objects.filter(pk=1).values_list('monthly_budget_cents', flat=True).first()
    return None if cents is None else cents * 100


def installation_usage():
    """(used, ceiling) this month for the whole installation, in 1/100 cent;
    ceiling is None without a cap."""
    from psa_ai.models import AIBudgetInstallMonth
    row = AIBudgetInstallMonth.objects.filter(month=month_start()).first()
    return ((row.reserved + row.spent) if row else 0), installation_ceiling()


def installation_remaining():
    """This month's remaining installation-wide spend in 1/100 cent, or None without a cap."""
    used, cap = installation_usage()
    return None if cap is None else max(0, cap - used)


INSTALLATION_MESSAGE = ("This installation's monthly AI budget cap (all customers together) is reached, so no "
                        "AI request can run until next month or until a superuser raises the cap.")


def installation_refusal(need: int = 0):
    """INSTALLATION_MESSAGE when the installation-wide cap can't cover `need`
    (1/100 cent), else ''. For explaining a refused reserve()."""
    left = installation_remaining()
    if left is not None and (left <= 0 or left < need):
        return INSTALLATION_MESSAGE
    return ''


# The counters are unsigned (PositiveBigIntegerField). MariaDB/MySQL raise
# "BIGINT UNSIGNED value is out of range" for any expression whose
# intermediate result goes below zero (`-50 - spent`, `reserved - 80`), so
# nothing here subtracts from a column: the limit is compared against the
# column sum, and a reservation is given back with a CASE that never takes
# the subtraction branch when it would go negative.
def _fits(limit: int):
    """reserved + spent <= limit (limit computed in Python, may be negative)."""
    return LessThanOrEqual(F('reserved') + F('spent'), Value(limit))


def _less_reserved(amount: int):
    """max(reserved - amount, 0) without an unsigned underflow."""
    return Case(When(reserved__gt=amount, then=F('reserved') - Value(amount)), default=Value(0),
                output_field=PositiveBigIntegerField())


def reserve(organization, amount: int, ceiling: int) -> bool:
    """True if `amount` was reserved under the daily `ceiling`, the
    customer's monthly ceiling and the installation-wide monthly cap (all
    1/100 cent)."""
    if amount < 0 or ceiling <= 0:
        return False
    rows = _day_row(organization).filter(_fits(ceiling - amount)).update(reserved=F('reserved') + amount)
    if rows != 1:
        return False
    month = _month_row(organization)
    monthly = monthly_ceiling(organization)
    if monthly is not None:
        month = month.filter(_fits(monthly - amount))
    if month.update(reserved=F('reserved') + amount) != 1:
        _day_row(organization).update(reserved=_less_reserved(amount))
        return False
    install = _install_row()
    cap = installation_ceiling()
    if cap is not None:
        install = install.filter(_fits(cap - amount))
    if install.update(reserved=F('reserved') + amount) != 1:
        for rows in (_day_row(organization), _month_row(organization)):
            rows.update(reserved=_less_reserved(amount))
        return False
    return True


def settle(organization, reserved: int, actual: int):
    """Replace a reservation with what the run actually cost. Never more than
    was reserved: the reservation is the worst case by construction."""
    actual = min(actual, reserved)
    for rows in (_day_row(organization), _month_row(organization), _install_row()):
        rows.update(reserved=_less_reserved(reserved), spent=F('spent') + actual)


def release(organization, reserved: int):
    if reserved:
        for rows in (_day_row(organization), _month_row(organization), _install_row()):
            rows.update(reserved=_less_reserved(reserved))


def month_remaining(organization):
    """This month's remaining spend in 1/100 cent, or None without a monthly ceiling."""
    from psa_ai.models import AIBudgetMonth
    monthly = monthly_ceiling(organization)
    if monthly is None:
        return None
    row = AIBudgetMonth.objects.filter(organization=organization, month=month_start()).first()
    used = (row.reserved + row.spent) if row else 0
    return max(0, monthly - used)
