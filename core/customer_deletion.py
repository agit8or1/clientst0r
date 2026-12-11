"""Customer deletion keeps finalized financial records (roadmap 117.75).

Most of a customer's data is tied to the customer with ON DELETE CASCADE, so
deleting the customer removes it in one step. For invoices that have left
draft, payments, gateway payments, prepaid-hours ledger postings, credits and
invoiced charges that would destroy the business's financial history, so a
customer that holds any of them cannot be deleted; it is deactivated instead
(Edit customer -> Active), which keeps every record.

`finalized_financial_records(org)` lists what would be lost. Every deletion
path checks it: the customer Delete page, customer merge, the Django admin,
the integration clean-ups, import rollback and `cleanup_imported_orgs`. A
`pre_delete` receiver on Organization is the backstop for anything else that
deletes a customer (a shell, a future code path): it raises
`CustomerHasFinancialRecords` (a ProtectedError), inside the deletion's
transaction, before any row is removed.

Draft invoices, uninvoiced charges and failed or cancelled payment attempts are
working data, not records, and still go with the customer.
"""
from __future__ import annotations

from django.db.models import ProtectedError, Q
from django.db.models.signals import pre_delete

DEACTIVATE_HINT = ('Deactivate the customer instead (Edit customer, clear Active): '
                   'that keeps its billing history and audit trail.')


class CustomerHasFinancialRecords(ProtectedError):
    """The customer holds finalized financial records; it was not deleted."""

    def __init__(self, organization, records):
        self.organization = organization
        self.records = records
        super().__init__(refusal_message(organization, records), set())


def _counts(org_id):
    from payments.models import PaymentAttempt
    from psa.models import Charge, Invoice, Payment, PrepaidPosting

    both = Q(organization_id=org_id) | Q(client_org_id=org_id)
    return [
        ('sent, paid or void invoices',
         Invoice.objects.filter(both).exclude(status='draft').count()),
        ('payments',
         Payment.objects.filter(Q(invoice__organization_id=org_id) | Q(invoice__client_org_id=org_id)).count()),
        ('online payment attempts',
         PaymentAttempt.objects.filter(client_org_id=org_id).exclude(status__in=('failed', 'canceled')).count()),
        ('prepaid-hours ledger entries',
         PrepaidPosting.objects.filter(both | Q(contract__organization_id=org_id)).count()),
        ('credits and invoiced charges',
         Charge.objects.filter(both).filter(Q(is_credit=True) | Q(invoiced=True)).count()),
    ]


def finalized_financial_records(org):
    """[(label, count), ...] of the finalized financial records the customer
    holds; empty when it holds none."""
    org_id = getattr(org, 'pk', org)
    if org_id is None:
        return []
    return [(label, n) for label, n in _counts(org_id) if n]


def describe(records):
    return ', '.join(f'{n} {label}' for label, n in records)


def refusal_message(org, records):
    name = getattr(org, 'name', None) or f'#{getattr(org, "pk", org)}'
    return (f"Customer '{name}' has finalized billing records ({describe(records)}) and cannot be deleted. "
            + DEACTIVATE_HINT)


def check_can_delete(org):
    """Raise CustomerHasFinancialRecords when the customer must be kept."""
    records = finalized_financial_records(org)
    if records:
        raise CustomerHasFinancialRecords(org, records)


def _refuse_delete(sender, instance, **kwargs):
    check_can_delete(instance)


def connect():
    from core.models import Organization
    pre_delete.connect(_refuse_delete, sender=Organization, dispatch_uid='core.customer_deletion.keep_financials')
