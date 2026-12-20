"""
Phase 15 v7 (v3.17.294): late fee automation.

Daily cron. For every Invoice that's been past due_date by at least
`SystemSetting.late_fee_min_days_overdue` and isn't paid/void, apply
a Charge equal to `late_fee_pct` * outstanding_balance. Idempotent —
skips invoices that already have a "Late fee for INV-..." charge.

Phase 102.8: the percent and the days are each invoice's effective values
(contract override > customer override > Settings → Billing; see
psa.billing.config). A late fee is a new account charge; the invoice itself
is never changed.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.management.base import BaseCommand
from django.db.models import F, Q

from core.models import SystemSetting
from psa.models import Charge, Invoice
from django.utils import timezone


class Command(BaseCommand):
    help = 'Apply late fees to overdue invoices per SystemSetting thresholds.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_apply_late_fees'):
            return
        dry = options['dry_run']
        ss = SystemSetting.get_settings()
        from psa.billing.config import OVERRIDABLE, for_invoice
        from psa.models import BillingSettingOverride
        any_override = BillingSettingOverride.objects.filter(late_fee_pct__gt=0).exists()
        g_pct = Decimal(str(ss.late_fee_pct or 0))
        g_days = int(ss.late_fee_min_days_overdue or 0)
        if not any_override and (g_pct <= 0 or g_days <= 0):
            self.stdout.write(self.style.WARNING(
                'Late fees disabled (pct or min-days is 0).'))
            return

        invs = (Invoice.objects
                .filter(due_date__lt=timezone.localdate(), is_credit_memo=False)
                .filter(~Q(status__in=['paid', 'void'])
                        & Q(amount_paid__lt=F('total')))
                .select_related('client_org', 'source_contract')
                .prefetch_related('credit_memos'))
        keys = tuple(k for k in OVERRIDABLE if k.startswith('late_fee'))

        applied = 0
        for inv in invs:
            terms = for_invoice(inv, keys, ss=ss)
            pct = Decimal(str(terms['late_fee_pct'] or 0))
            min_days = int(terms['late_fee_min_days_overdue'] or 0)
            if pct <= 0 or min_days <= 0:
                continue
            if inv.due_date > timezone.localdate() - timedelta(days=min_days):
                continue
            tag = f'Late fee for {inv.invoice_number}'
            # The tag followed by its separator (or alone): a bare prefix
            # match let INV-1's check find INV-10's fee and skip INV-1 (153.81).
            if Charge.objects.filter(
                Q(description=tag) | Q(description__startswith=tag + ' '),
                client_org=inv.client_org,
            ).exists():
                continue
            # Net off any credit memos first. Issuing one does not touch the
            # invoice's `amount_paid` or `status`, so a fully-credited invoice
            # still read as the full amount overdue and was charged a late fee
            # on money the customer no longer owed.
            balance = inv.net_balance_due
            if balance <= 0:
                continue
            # Half-up, as invoice tax and line totals are; Decimal's default
            # banker's rounding charged 5% of 1000.50 as 50.02.
            fee = (balance * pct / Decimal('100')).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP)
            if fee <= 0:
                continue
            if dry:
                self.stdout.write(
                    f'[dry] would charge ${fee} on {inv.invoice_number} '
                    f'(balance ${balance}, {pct}%)'
                )
            else:
                Charge.objects.create(
                    organization=inv.organization,
                    client_org=inv.client_org,
                    description=f'{tag} (overdue ${balance}, '
                                f'{pct}% applied)',
                    amount=fee,
                    currency=inv.currency or 'USD',
                    charge_date=timezone.localdate(),
                    is_credit=False,
                    recurrence='once',
                    notes=f'Auto-applied by psa_apply_late_fees on '
                          f'{timezone.localdate()}; source invoice '
                          f'{inv.invoice_number}',
                )
                applied += 1
                self.stdout.write(self.style.SUCCESS(
                    f'Charged ${fee} late fee on {inv.invoice_number}'
                ))

        self.stdout.write(self.style.SUCCESS(
            f'{"[dry] " if dry else ""}{applied} late fee(s) applied.'
        ))
