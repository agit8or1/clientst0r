"""
Phase 15 v1 (v3.17.291): cron-driven generator for recurring invoices.

For each active Contract whose `billing_frequency != 'none'` and whose
`next_billing_date <= today`, creates a draft Invoice for the period
and advances `next_billing_date` by one cycle. Idempotent — already-
billed periods don't get re-billed because the cron advances the date.

Scheduling (v3.17.599): run daily by the in-app scheduler (task type
`psa_generate_recurring_invoices`, Settings > Scheduler) with `--no-catch-up`.

Catch-up, and why the scheduler turns it off
--------------------------------------------
By default a contract whose `next_billing_date` is several periods in the past
is billed for every missed period in one run, oldest first, up to
`--max-per-contract` (12) invoices — the loop below invoices a period, advances
the cursor one cycle, and goes round again while the cursor is still <= today.

That is what an operator running this by hand after an outage wants. It is not
what a scheduler should do on its own: this job was never scheduled on most
installs until v3.17.599, so a contract can be a year behind, and switching the
schedule on would have raised a year of invoices overnight with nobody asking.

`--no-catch-up` (what the scheduler passes) bills only a contract that is in
its current period — `next_billing_date <= today` but one cycle later is in
the future — and bills it once. A contract more than one period behind is not
invoiced at all. It is logged, and the run ends with a CommandError naming
every such contract, so the scheduled task shows `failed` with the list in its
last error until someone decides: move the contract's next billing date to
the current period (skip the missed periods), or run this command by hand
without the flag to bill them.

Contracts flagged cancel-at-period-end are never billed, with or without the
flag (v3.17.600; before that only the scheduled path skipped them): their next
billing date is the end of the period the client has paid for, and
`psa_advance_subscription_lifecycle` cancels them on that date.
"""
from __future__ import annotations

import logging

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction, models

from psa.models import Contract
from django.utils import timezone

logger = logging.getLogger(__name__)

# How many skipped contracts to name in the CommandError (and so in the
# scheduled task's last_error); the command reports each skip on stdout.
_REPORT_LIMIT = 20

# Provider responses and tracebacks can contain credentials and customer data.
# Use the local billing issue to identify the agreement and period.
_PUSH_FAILURE = 'Accounting push unconfirmed. Check reconciliation before retrying.'


def _contract_reference(contract):
    """Allow only numeric database IDs in skip warnings, never model or provider text."""
    pk, org = contract.pk, contract.organization_id
    if type(pk) is int and type(org) is int:
        return f'contract {pk:d} (org {org:d})'
    return 'contract'


class _NothingToBill(Exception):
    """Internal: unwinds the transaction when there is nothing to bill."""


class Command(BaseCommand):
    help = 'Spawn draft Invoices from Contracts on their billing cadence.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--max-per-contract', type=int, default=12,
                            help='Cap catch-up cycles per contract (default 12).')
        parser.add_argument(
            '--no-catch-up', action='store_true',
            help='Bill only contracts in their current billing period, once. '
                 'A contract more than one period behind is skipped, never '
                 'back-billed, and reported: the command exits with an error '
                 'naming each one. The in-app scheduler always passes this.')

    def handle(self, *args, **options):
        from psa.feature_flags import skip_job_while_psa_off
        if skip_job_while_psa_off(self, 'psa_generate_recurring_invoices'):
            return
        dry = options['dry_run']
        cap = options['max_per_contract']
        no_catch_up = options['no_catch_up']
        if no_catch_up:
            cap = 1
        today = timezone.localdate()

        # Phase 15 v11 (v3.17.299): respect SystemSetting auto-push flag.
        try:
            from core.models import SystemSetting as _SS
            ss = _SS.get_settings()
            auto_push = bool(getattr(ss, 'psa_auto_push_recurring_invoices', False))
        except Exception:
            auto_push = False

        # Phase 15 v13: skip paused contracts (paused_at non-null)
        #
        # v3.17.581 — and skip contracts whose end_date has passed. This used
        # to filter on `status` alone, and nothing set a contract to expired:
        # `psa_auto_renew_contracts` only handles auto_renew=True, and
        # `psa_advance_subscription_lifecycle` only cancels contracts flagged
        # cancel_at_period_end. So a client who simply did not renew went on
        # being invoiced every month, indefinitely, while `Contract.for_ticket`
        # — which has always respected end_date — had already stopped treating
        # them as covered.
        #
        # `psa_advance_subscription_lifecycle` now expires them properly, but
        # this filter is the safety net: it holds even on an install where
        # that cron has never run.
        qs = Contract.objects.filter(
            status='active',
            next_billing_date__lte=today,
            paused_at__isnull=True,
        ).filter(
            models.Q(end_date__isnull=True) | models.Q(end_date__gte=today)
        ).exclude(billing_frequency='none')
        # The next billing date of a cancel-at-period-end contract is the end
        # of its paid-up period: bill nothing, let the lifecycle job cancel
        # it. v3.17.600 — on every path. This used to apply only under
        # --no-catch-up, so a manual run billed the next period anyway and
        # advanced the cursor, and because the lifecycle job keys off that
        # cursor the contract was never cancelled.
        #
        # Phase 102.6: billed in arrears, the period starting the next
        # billing date is the one the customer is in; it is still billed
        # when it ends, and the agreement is cancelled then (below).
        qs = qs.exclude(cancel_at_period_end=True, bill_in_arrears=False)
        from psa.billing import recurring as rb
        rows = []  # Phase 102.6: what this run did, per agreement
        failed = []  # (contract, error) invoices that could not be generated

        spawned = 0
        behind = []  # (contract, periods due) skipped under --no-catch-up
        held = []  # invoices not auto-pushed because approval is pending
        unsigned = []  # (contract, reason) waiting on the customer's e-signature
        for contract in qs:
            # A contract whose term needs the customer's e-signature is not
            # billed until it has one (psa.contract_terms). generate_invoice
            # refuses too; checking here reports it instead of failing the run.
            # Phase 102.6: billed in arrears, a period is invoiced once it has ended.
            due_on = contract.billing_due_on(contract.next_billing_date)
            if due_on is None or due_on > today:
                continue
            esign = contract.esign_status(for_billing=True)
            if not esign['satisfied']:
                unsigned.append((contract, esign['message']))
                if not dry:
                    rb.raise_issue(contract, 'unsigned', contract.next_billing_date, esign['message'])
                    rows.append(rb._row(contract, action='skip', kind='unsigned',
                                        period=contract.next_billing_date.isoformat(), reason=esign['message']))
                logger.warning('Recurring invoices: %s not billed pending customer signature.',
                               _contract_reference(contract))
                self.stdout.write(self.style.WARNING(
                    f'Skipped {contract.name}: needs the customer\'s e-signature — {esign["message"]}'))
                continue
            if no_catch_up:
                due = self._periods_due(contract, today)
                if due > 1:
                    behind.append((contract, due))
                    if not dry:
                        msg = (f'Next billing date {contract.next_billing_date} leaves {due} periods due '
                               f'({due - 1} missed); not back-billed.')
                        rb.raise_issue(contract, 'behind', contract.next_billing_date, msg)
                        rows.append(rb._row(contract, action='skip', kind='behind',
                                            period=contract.next_billing_date.isoformat(), reason=msg))
                    logger.warning('Recurring invoices: skipped %s due to missed billing periods.',
                                   _contract_reference(contract))
                    self.stdout.write(self.style.WARNING(
                        f'Skipped {contract.name}: next billing date '
                        f'{contract.next_billing_date} leaves {due} periods due '
                        f'({due - 1} missed; --no-catch-up); not back-billed.'))
                    continue
            cycles = 0
            while (contract.next_billing_date
                   and (contract.billing_due_on(contract.next_billing_date) or today) <= today
                   and contract.status == 'active'
                   and cycles < cap):
                if dry:
                    self.stdout.write(
                        f'[dry] would invoice {contract.name} for '
                        f'period {contract.next_billing_date}'
                    )
                    nxt = Contract._advance_billing(contract.next_billing_date,
                                                     contract.billing_frequency)
                    contract.next_billing_date = nxt
                else:
                    period = contract.next_billing_date
                    # v3.17.564 — the invoice and the cursor advance commit
                    # together or not at all. They used to be separate writes,
                    # and anything that interrupted the run between them left
                    # the invoice committed with the cursor unmoved, so the
                    # next daily run billed the same period again.
                    try:
                        with transaction.atomic():
                            inv = contract.generate_invoice(on_date=period)
                            if inv is None:
                                # Disabled or zero-amount; bail out of this
                                # contract. Raise so the transaction unwinds
                                # cleanly rather than committing a half-step.
                                raise _NothingToBill()
                            nxt = Contract._advance_billing(
                                period, contract.billing_frequency)
                            contract.last_billed_at = today
                            contract.next_billing_date = nxt
                            fields = ['last_billed_at', 'next_billing_date', 'updated_at']
                            if contract.bill_in_arrears and contract.cancel_at_period_end:
                                # Phase 102.6: the last period is billed; the
                                # agreement ends here.
                                contract.status = 'cancelled'
                                contract.cancel_at_period_end = False
                                fields += ['status', 'cancel_at_period_end']
                            contract.save(update_fields=fields)
                            rb.resolve_for_period(contract, period)
                    except _NothingToBill:
                        break
                    except IntegrityError:
                        # The uniqueness constraint caught a period already
                        # billed — a concurrent run, or a retry after one.
                        # Move the cursor past it rather than looping forever.
                        self.stdout.write(self.style.WARNING(
                            f'{contract.name}: period {period} is already '
                            f'invoiced; advancing without re-billing.'))
                        contract.next_billing_date = Contract._advance_billing(
                            period, contract.billing_frequency)
                        contract.save(update_fields=['next_billing_date',
                                                     'updated_at'])
                        cycles += 1
                        continue
                    except Exception:  # noqa: BLE001 - recorded and alerted, the run goes on
                        # Phase 102.6: one agreement failing never stops the
                        # others; it is an open issue (system warning) until
                        # a later run bills the period.
                        logger.error('Recurring invoice generation failed. Review recurring billing issues.')
                        msg = 'Invoice generation failed. Review the agreement and billing settings.'
                        failed.append((contract, msg))
                        rb.raise_issue(contract, 'failed', period, msg)
                        rows.append(rb._row(contract, action='skip', kind='failed', period=period.isoformat(),
                                            reason=msg))
                        self.stdout.write(self.style.ERROR(
                            f'Agreement #{contract.pk}: period {period} not invoiced: {msg}'))
                        break

                    spawned += 1
                    rows.append(rb._row(contract, action='bill', period=period.isoformat(),
                                        invoice_date=str(inv.invoice_date), amount=str(inv.total or 0),
                                        lines=inv.line_items.count()))
                    self.stdout.write(self.style.SUCCESS(
                        f'Generated {inv.invoice_number} for '
                        f'{contract.name} (period {period})'
                    ))
                    # Phase 15 v11: optional auto-push to accounting.
                    # Deliberately outside the transaction: pushing to an
                    # external accounting system is not something a rollback
                    # can undo, so it must not be able to roll back the
                    # invoice either.
                    if auto_push:
                        # The approval gate applies here exactly as it does
                        # to the manual push button: an invoice the
                        # thresholds flagged stays local until approved.
                        # Re-read: the flag is written by a post_save signal.
                        inv.refresh_from_db()
                        if inv.requires_approval:
                            held.append(inv)
                            rb.raise_issue(contract, 'held', period,
                                           f'{inv.invoice_number} was not pushed to accounting: approval required '
                                           f'({inv.approval_reason or "no reason given"}).')
                            logger.warning('Recurring invoice held for approval before accounting push.')
                            self.stdout.write(self.style.WARNING(
                                f'  {inv.invoice_number} requires approval '
                                f'({inv.approval_reason or "no reason given"}); '
                                f'not pushed to accounting.'))
                        else:
                            try:
                                self._auto_push(inv)
                            except Exception:
                                rb.raise_issue(contract, 'push_failed', period,
                                               f'{inv.invoice_number}: {_PUSH_FAILURE}')
                                self.stdout.write(self.style.WARNING(
                                    f'{inv.invoice_number}: {_PUSH_FAILURE}'))
                cycles += 1

        self.stdout.write(self.style.SUCCESS(
            f'{"[dry] " if dry else ""}Processed {qs.count()} contract(s); '
            f'{spawned} invoice(s) generated.'
        ))
        if held:
            self.stdout.write(self.style.WARNING(
                f'{len(held)} invoice(s) held for approval and not pushed to '
                f'accounting: ' + ', '.join(i.invoice_number for i in held)
                + '. Approve each, then push it from the invoice page.'))

        if not dry:
            rb.record_live_run(rows, today)
        failed_msg = ''
        if failed:
            failed_msg = (f'{len(failed)} invoice(s) not generated: '
                          + '; '.join(f'Agreement #{c.pk}: {m[:120]}' for c, m in failed[:_REPORT_LIMIT]) + '.')

        unsigned_msg = ''
        if unsigned:
            unsigned_msg = (f'{len(unsigned)} contract(s) not billed until the customer signs: '
                            + '; '.join(f'{c.name} (#{c.pk})' for c, _r in unsigned[:_REPORT_LIMIT])
                            + (f'; and {len(unsigned) - _REPORT_LIMIT} more' if len(unsigned) > _REPORT_LIMIT
                               else '') + '.')
        if unsigned and dry:
            self.stdout.write(self.style.WARNING('[dry] ' + unsigned_msg))
        if failed_msg and not behind and not unsigned:
            raise CommandError(failed_msg)
        if failed_msg:
            unsigned_msg = (unsigned_msg + ' ' + failed_msg).strip()
        if behind and dry:
            self.stdout.write(self.style.WARNING(
                '[dry] ' + self._behind_message(behind, spawned)))
        elif behind:
            if unsigned_msg:
                raise CommandError(self._behind_message(behind, spawned) + ' ' + unsigned_msg)
            # Raised after every up-to-date contract has been billed (each in
            # its own transaction above), so the current period still goes
            # out. The error is what makes the skip visible: the scheduler
            # records it as the task's last_error.
            raise CommandError(self._behind_message(behind, spawned))
        elif (unsigned or failed) and not dry:
            # Raised after everything billable was billed, so the scheduled
            # task shows the contracts waiting on a signature.
            raise CommandError(unsigned_msg)

    @staticmethod
    def _periods_due(contract, today, limit=1000):
        """Billing periods due by today: 1 for a contract in its current
        period, more when whole periods have been missed (Phase 102.6: a
        period billed in arrears is due when it has ended)."""
        return contract.billing_periods_due(today, limit)

    @staticmethod
    def _behind_message(behind, spawned):
        names = '; '.join(
            f'{c.name} (#{c.pk}, next billing {c.next_billing_date}, '
            f'{due} periods due, {due - 1} missed)'
            for c, due in behind[:_REPORT_LIMIT])
        more = (f'; and {len(behind) - _REPORT_LIMIT} more (see log)'
                if len(behind) > _REPORT_LIMIT else '')
        return (
            f'{len(behind)} contract(s) skipped, more than one billing period '
            f'behind — not back-billed: {names}{more}. '
            f'{spawned} current-period invoice(s) were generated. '
            f'For each, set the next billing date to the current period to '
            f'skip the missed periods, or run '
            f'`manage.py psa_generate_recurring_invoices` by hand to bill them.')

    def _auto_push(self, invoice):
        """Phase 15 v11 (v3.17.299): push a freshly-generated invoice
        to the org's configured sync-enabled AccountingConnection.
        Failures are logged but don't fail the cron — review the
        accounting reconciliation report for stragglers.
        """
        from integrations.providers.accounting import get_accounting_provider
        # Pinned connection wins, else first sync-enabled on the org
        conn = invoice.target_connection
        if conn is None or not (conn.is_active and conn.sync_enabled):
            from integrations.ownership import accounting_connection_for
            conn = accounting_connection_for(invoice.organization)
        if conn is None:
            self.stdout.write(self.style.WARNING(
                f'  no sync-enabled connection for {invoice.organization.name}; '
                f'invoice {invoice.invoice_number} stays draft'))
            return
        provider = get_accounting_provider(conn)
        if provider is None:
            return
        from integrations.services.invoice_push import push_invoice_safely
        result = push_invoice_safely(invoice, conn, provider)
        if not result.get('success') and invoice.source_contract_id:
            # Phase 102.6: a failed push is an open issue until resolved.
            from psa.billing import recurring as rb
            rb.raise_issue(invoice.source_contract, 'push_failed', invoice.billing_period_start,
                           f'{invoice.invoice_number}: {_PUSH_FAILURE}')
        if result.get('success'):
            self.stdout.write(self.style.SUCCESS(
                f'  pushed {invoice.invoice_number} → {conn.provider_type} '
                f'({result.get("invoice_id")})'))
        else:
            self.stdout.write(self.style.WARNING(
                f'  {invoice.invoice_number}: {_PUSH_FAILURE}'))
            # 71.8: a push that did not complete is retried by the accounting
            # queue (it reconciles before creating, so it cannot duplicate)
            # instead of waiting for somebody to notice. A refusal (missing
            # mapping, approval) also lands there, for review.
            if result.get('outcome') not in ('already_pushed', 'exists'):
                from integrations.services.accounting_queue import enqueue_invoice_push
                enqueue_invoice_push(invoice, conn)
