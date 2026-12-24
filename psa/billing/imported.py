"""Roadmap 95.8: imported invoice history (owner decision 2026-12-24).

Invoices brought over from another PSA by the migration importer are kept
as read-only history on the same ``psa.Invoice`` model, marked
``origin='imported'`` with ``status='imported'`` and the source system, the
source's id and number and when they were imported. They are never sent,
reminded, dunned, pushed to accounting, paid, credited, voided or edited
here, and they never count as revenue or receivables.

How that is enforced, in layers:

* ``Invoice.objects`` (the default manager, so also every reverse relation
  such as ``customer.psa_client_invoices``) returns only invoices created
  in Clientst0r (``origin='native'``). Every send, reminder, late-fee,
  accounting, report and dashboard query already goes through it, so none
  of them can see an imported invoice. ``Invoice.history`` returns only the
  imported ones, for the screens that show them as history;
  ``Invoice.all_objects`` returns both (rollback, integrity checks).
* A database check constraint: an imported invoice always has the
  ``imported`` status, no accounting id, no push or send time and is never a
  credit memo, and only an imported invoice can have that status.
* Guards that raise ``ImportedInvoiceError`` on any write: ``Invoice.save``
  / ``delete`` / ``recompute_totals`` / ``approve`` / ``create_credit_memo``,
  line items, payments, view links, e-mail, accounting enqueue and push.
  Only the importer and its rollback write them, inside ``history_writes()``.
* The importer writes them with a bulk insert, so no signal or hook runs.

Imported lines and payments are kept on the invoice (``import_detail``) as
the source reported them, not as InvoiceLineItem / Payment rows, so nothing
that reads lines or payments (billed-work checks, bank reconciliation,
revenue by item) can count them.
"""
from __future__ import annotations

import contextlib
import contextvars

ORIGIN_NATIVE = 'native'
ORIGIN_IMPORTED = 'imported'
IMPORTED_STATUS = 'imported'
IMPORTED_LABEL = 'Imported history'
NUMBER_PREFIX = 'IMP-'

_writes_allowed = contextvars.ContextVar('psa_imported_invoice_writes', default=False)


class ImportedInvoiceError(ValueError):
    """A write to an imported (read-only history) invoice was refused.

    A ValueError, so the views that already show ValueError messages from
    invoice actions (credit memos, approvals) show this one too."""


@contextlib.contextmanager
def history_writes():
    """Allow writing imported invoices: the migration importer and its
    rollback only."""
    token = _writes_allowed.set(True)
    try:
        yield
    finally:
        _writes_allowed.reset(token)


def writes_allowed() -> bool:
    return _writes_allowed.get()


def is_imported(invoice) -> bool:
    return getattr(invoice, 'origin', ORIGIN_NATIVE) == ORIGIN_IMPORTED


def refuse_if_imported(invoice, action: str):
    """Raise ImportedInvoiceError when ``invoice`` is imported history."""
    if invoice is not None and is_imported(invoice):
        number = getattr(invoice, 'import_source_number', '') or getattr(invoice, 'invoice_number', '')
        raise ImportedInvoiceError(
            f'Invoice {number} is imported history from {invoice.import_source or "another system"}: '
            f'it cannot be {action} in Clientst0r.')


def import_key(client_org_id, system, source_id) -> str:
    """The one value that identifies an imported invoice: customer, source
    system and source id. Unique in the database, so a replay can never
    create the same invoice twice."""
    return f'{client_org_id}:{system}:{source_id}'[:190]


def number_for(key: str) -> str:
    """A Clientst0r number for an imported invoice. Its own prefix, so it
    never collides with (or advances) the INV- / CN- sequences; the
    source's number is kept separately in ``import_source_number``."""
    import hashlib
    return NUMBER_PREFIX + hashlib.sha256(key.encode('utf-8')).hexdigest()[:20].upper()
