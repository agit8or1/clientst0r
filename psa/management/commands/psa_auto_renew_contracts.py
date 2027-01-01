"""
Auto-renew expired contracts that have auto_renew=True and have just passed
their end_date. Run nightly via cron. Idempotent — guards against duplicate
renewals via parent_contract linkage.

v3.17.600 — the renewal now carries the billing schedule. It used to be
created without `billing_frequency` / `recurring_amount` /
`next_billing_date`, i.e. with recurring billing switched off, while the old
contract was marked expired, so recurring invoicing silently stopped at the
first renewal. Meters are copied too, and contracts flagged
cancel-at-period-end are no longer renewed.
"""
from decimal import ROUND_DOWN, Decimal
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone


class Command(BaseCommand):
    help = 'Auto-renew expired contracts that have auto_renew=True. Applies rollover.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='List what would happen, do nothing')

    def handle(self, *args, **opts):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_auto_renew_contracts'):
            return
        from psa.models import Contract, ContractMeter
        from dateutil.relativedelta import relativedelta

        today = timezone.localdate()
        # Candidates: status active, auto_renew, end_date passed, no child renewal yet
        candidates = Contract.objects.filter(
            status='active',
            auto_renew=True,
            end_date__lt=today,
            end_date__isnull=False,
            renewals__isnull=True,  # no renewal child created yet
        ).exclude(
            # The client asked to stop at the end of the period: renewing
            # would bill them for a term they declined.
            # `psa_advance_subscription_lifecycle` cancels these.
            cancel_at_period_end=True,
        ).distinct()

        renewed = 0
        for c in candidates:
            # Compute rollover. Phase 101.4: the unused allowance comes from
            # the prepaid-hour ledger (approved time only): the balance of
            # the contract's own allowance block(s) valid on the last day
            # (for a retainer billed per cycle, the last cycle). Contracts
            # without a ledger fall back to the old counter.
            rolled_minutes = 0
            if c.rollover_percent and c.total_hours:
                from psa.billing import ledger as _ledger
                balances = _ledger.block_balances(c)
                blocks = [b for b in c.prepaid_blocks.filter(kind__in=['allowance', 'cycle'])
                          if b.covers(c.end_date)]
                if blocks:
                    unused = max(0, sum(_ledger.minutes_of(balances.get(b.pk, 0)) for b in blocks))
                else:
                    base_minutes = int(Decimal(str(c.total_hours)) * 60)
                    unused = max(0, base_minutes - (c.hours_used_minutes or 0))
                # Phase 1.3: exact Decimal (rounded down to whole minutes).
                pct = min(Decimal(str(c.rollover_percent)), Decimal('100'))
                rolled_minutes = int((Decimal(unused) * pct / 100).to_integral_value(rounding=ROUND_DOWN))

            new_start = c.end_date + timedelta(days=1)
            new_end = new_start + relativedelta(months=c.auto_renew_period_months or 12) - timedelta(days=1)
            rollover_expires_at = None
            if rolled_minutes and c.rollover_expiry_days:
                rollover_expires_at = new_start + timedelta(days=c.rollover_expiry_days)
            next_billing = self._continue_cadence(c, new_start)

            self.stdout.write(
                f'Renewing {c.id} {c.name}: {new_start} -> {new_end}, '
                f'rollover_minutes={rolled_minutes}, '
                f'next_billing_date={next_billing}'
            )
            if opts['dry_run']:
                continue
            esign = c.esign_status()
            if not esign['satisfied']:
                # The renewal would start without the customer's acceptance of
                # these terms; leave the contract for a person to resolve.
                self.stdout.write(self.style.WARNING(f'Not renewing {c.id} {c.name}: {esign["message"]}'))
                continue

            with transaction.atomic():
                # Old contract: mark expired
                c.status = 'expired'
                c.save(update_fields=['status', 'updated_at'])

                # New contract: copy every field that defines the commercial
                # terms (allowance, rates, billing schedule, role gates, SLA,
                # renewal policy), bump dates, reset usage, apply rollover.
                #
                # Deliberately NOT copied:
                #   hours_used_minutes   — new period; recomputed below from
                #                          entries already in the new window
                #   rolled_over_minutes / rollover_expires_at — computed above
                #   status               — always 'active'
                #   cancel_at_period_end — such contracts are not renewed
                #                          (candidate filter above)
                #   created_by / created_at / updated_at — new row, made by
                #                          the cron (created_by stays empty)
                #   parent_contract      — set to the old contract
                new_c = Contract.objects.create(
                    organization=c.organization,
                    client_org=c.client_org,
                    name=c.name,
                    contract_type=c.contract_type,
                    # Created as a draft and activated once its bundle is
                    # copied: activation compares the billed bundle with the
                    # parent's (70.4, esign_status basis "renewal").
                    status='draft',
                    start_date=new_start,
                    end_date=new_end,
                    total_hours=c.total_hours,
                    hours_used_minutes=0,
                    hourly_rate=c.hourly_rate,
                    overage_rate=c.overage_rate,
                    rollover_percent=c.rollover_percent,
                    rollover_expiry_days=c.rollover_expiry_days,
                    rolled_over_minutes=rolled_minutes,
                    rollover_expires_at=rollover_expires_at,
                    auto_renew=c.auto_renew,
                    auto_renew_period_months=c.auto_renew_period_months,
                    # Same term on renewal; the renewal is accepted through its
                    # parent's e-signature while the terms stay the same
                    # (psa.Contract.esign_status, basis "renewal").
                    term_type=c.term_type,
                    term_months=c.term_months,
                    notice_period_days=c.notice_period_days,
                    billing_frequency=c.billing_frequency,
                    next_billing_date=next_billing,
                    billing_day=c.billing_day,
                    recurring_amount=c.recurring_amount,
                    # Carried so the renewal's first invoice is not treated
                    # as a brand-new subscription by `_proration_factor`.
                    last_billed_at=c.last_billed_at,
                    # A paused subscription stays paused across renewal.
                    paused_at=c.paused_at,
                    paused_until=c.paused_until,
                    proration_enabled=c.proration_enabled,
                    billable_role_codes=list(c.billable_role_codes or []),
                    excluded_role_codes=list(c.excluded_role_codes or []),
                    parent_contract=c,
                    sla_matrix=dict(c.sla_matrix or {}),
                    notes=c.notes,
                    # Roadmap 68.2 / 70.1 / 70.4: plan, payment terms, scope
                    # and bundle billing carry over unchanged.
                    service_plan_id=c.service_plan_id,
                    payment_terms_days=c.payment_terms_days,
                    inclusions=c.inclusions,
                    exclusions=c.exclusions,
                    bill_bundle_items=c.bill_bundle_items,
                )
                # Copy bundle items. A one-time item was billed in the first
                # term; copying it to a billed renewal would bill it again.
                for b in c.bundle_items.all():
                    if c.bill_bundle_items and b.recurring_period == 'one_time':
                        continue
                    b.pk = None
                    b.id = None
                    b._state.adding = True
                    b.contract = new_c
                    b.save()
                new_c.status = 'active'
                new_c.save(update_fields=['status', 'updated_at'])

                # Copy usage meters. Unbilled usage moves with the meter: the
                # old contract is expired and will not be invoiced again, so
                # leaving it there would drop it.
                for m in c.meters.all():
                    ContractMeter.objects.create(
                        contract=new_c,
                        name=m.name,
                        unit=m.unit,
                        unit_price=m.unit_price,
                        current_quantity=m.current_quantity or 0,
                        is_active=m.is_active,
                        last_billed_at=m.last_billed_at,
                        notes=m.notes,
                    )
                    if m.current_quantity:
                        m.current_quantity = 0
                        m.save(update_fields=['current_quantity', 'updated_at'])

                # Time already logged in the new window (the renewal cron ran
                # late) counts against the new allowance.
                new_c.recompute_hours_used()

                renewed += 1

        self.stdout.write(self.style.SUCCESS(
            f'{"Would renew" if opts["dry_run"] else "Renewed"} {renewed} '
            f'contract{"s" if renewed != 1 else ""}'
        ))

    @staticmethod
    def _continue_cadence(old, new_start):
        """The renewal's first billing date: the period right after the old
        contract's last billed one, so the cadence carries on unbroken.

        `old.next_billing_date` is normally exactly that — the recurring
        generator advances it in the same transaction as each invoice. It is
        still checked against the old contract's invoices, because the
        per-period uniqueness constraint is per contract and so cannot stop
        the renewal re-billing a period the old contract already invoiced
        (e.g. after someone moved the old cursor back by hand).

        A billed contract with no cursor continues after its last invoice;
        one never billed and without a cursor starts on the renewal's start
        date. Billing disabled ('none') keeps whatever was there.
        """
        from psa.models import Invoice
        if old.billing_frequency == 'none':
            return old.next_billing_date
        last_billed = (Invoice.objects
                       .filter(source_contract=old, is_credit_memo=False,
                               billing_period_start__isnull=False)
                       .order_by('-billing_period_start')
                       .values_list('billing_period_start', flat=True)
                       .first())
        nxt = old.next_billing_date
        if nxt is None:
            if last_billed is None:
                return new_start
            nxt = last_billed
        guard = 0
        while (last_billed is not None and nxt is not None
               and nxt <= last_billed and guard < 1000):
            nxt = old.next_period_start(nxt)
            guard += 1
        return nxt
