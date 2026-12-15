"""Spreadsheet (XLSX) exports that a spreadsheet cannot run as formulas.

The XLSX counterpart of core.csv_safe (gap G12 of docs/threat_intel/AUDIT.md).
openpyxl stores any text starting with ``=`` as a formula; text other people
typed (customer names, notes, product strings) must never become one. Every
text cell is written as an explicit string cell, so ``=HYPERLINK(...)`` or
``@SUM(...)`` is shown as typed and never evaluated. Characters XML cannot
hold are removed (openpyxl would refuse the whole file), and cells are capped
at the Excel limit of 32 767 characters. Numbers, dates and booleans keep
their type.

    workbook_bytes([(sheet title, header, rows), ...]) -> bytes
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal

from core.csv_safe import FORMULA_PREFIXES  # noqa: F401  (the prefixes this writer neutralizes)

CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MAX_CELL = 32767
_ILLEGAL = re.compile(r'[\000-\010]|[\013-\014]|[\016-\037]')
_SHEET_BAD = re.compile(r'[\[\]\*\?/\\:]')


def _sheet_title(title, used):
    base = (_SHEET_BAD.sub(' ', str(title or 'Sheet')).strip() or 'Sheet')[:31]
    name, n = base, 2
    while name.lower() in used:
        suffix = f' ({n})'
        name = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(name.lower())
    return name


def _cell(ws, value):
    from openpyxl.cell import WriteOnlyCell
    if value is None:
        return WriteOnlyCell(ws, value=None)
    if isinstance(value, bool) or isinstance(value, (int, float, Decimal)):
        return WriteOnlyCell(ws, value=value)
    if isinstance(value, datetime):
        return WriteOnlyCell(ws, value=value.replace(tzinfo=None) if value.tzinfo else value)
    if isinstance(value, date):
        return WriteOnlyCell(ws, value=value)
    text = _ILLEGAL.sub('', str(value))[:MAX_CELL]
    cell = WriteOnlyCell(ws, value=text)
    # Never a formula: openpyxl marks "=..." text as one; every text cell is forced to the string type
    # (FORMULA_PREFIXES are the prefixes a spreadsheet would otherwise run).
    cell.data_type = 's'
    return cell


def workbook_bytes(sheets):
    """An .xlsx file with one sheet per (title, header, rows)."""
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    used = set()
    for title, header, rows in sheets:
        ws = wb.create_sheet(_sheet_title(title, used))
        if header:
            ws.append([_cell(ws, h) for h in header])
        for row in rows:
            ws.append([_cell(ws, v) for v in row])
    if not used:
        wb.create_sheet('Sheet')
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
