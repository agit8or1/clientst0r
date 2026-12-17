"""Shared money rounding rules (roadmap 153.30).

Money is Decimal, never float, and rounds to the cent ROUND_HALF_UP: the
rule of the tax calculation (v3.17.561), the line totals (Phase 49) and the
accounting providers. Decimal's default is banker's rounding, which put an
exact half cent (0.25 h x 10.10 = 2.525) a cent below QuickBooks / Xero.

Each helper keeps the exact behaviour of the copies it replaced; they differ
only in how they read their input, so pick the one whose input rule fits:

* line_total(quantity, unit_price): quote / invoice line total. Blank is 0,
  an unreadable value gives Decimal('0.00').
* money(value): Decimal(str(value or '0')); unreadable input raises
  InvalidOperation.
* quantize_cents(value): Decimal(value), so a float is read at its binary
  value; None raises TypeError.

psa/tests/test_financial_characterization.py pins every result.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal('0.01')


def line_total(quantity, unit_price) -> Decimal:
    """quantity x unit_price, rounded to the cent half-up."""
    try:
        q = Decimal(str(quantity or '0'))
        p = Decimal(str(unit_price or '0'))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0.00')
    return (q * p).quantize(CENT, rounding=ROUND_HALF_UP)


def money(value) -> Decimal:
    """Decimal(str(value or '0')) rounded to the cent half-up."""
    return Decimal(str(value or '0')).quantize(CENT, rounding=ROUND_HALF_UP)


def quantize_cents(value) -> Decimal:
    """Decimal(value) rounded to the cent half-up."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def parse_amount(raw):
    """An amount typed into a form, as Decimal rounded to the cent half-up,
    or None when it is blank, not a number, or not finite (NaN, Infinity).
    Replaces float() parsing (FIN-06), which let 'nan' through to a 500 and
    stored sub-cent input as the database rounded it."""
    text = str(raw if raw is not None else '').strip()
    if not text:
        return None
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite():
        return None
    return value.quantize(CENT, rounding=ROUND_HALF_UP)
