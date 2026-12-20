# Financial calculation review (Phase 153, workstream W4)

Roadmap items 153.30 (one shared line-total rule), 153.31 (characterization tests) and 153.32 (the line totals
without rounding). Reviewed 2026-12-17 on branch `dev/opt-finance`, based on v3.17.911.

Money rule of the project: Decimal, never binary floats, rounded to the cent **ROUND_HALF_UP** (abbreviated HU
below) — the rule of the tax calculation (v3.17.561), of quote and invoice lines (Phase 49) and of the accounting
providers. Decimal's own default (and `quantize` without `rounding=`) is banker's rounding (half-even, "BANKER"
below), which differs from HU only on an exact half cent.

The shared helpers are in `core/money.py`:

| Helper | Input rule | Replaces |
|---|---|---|
| `line_total(quantity, unit_price)` | `Decimal(str(v or '0'))`; unreadable → `0.00`; HU | `QuoteLineItem.line_total`, `InvoiceLineItem.line_total` (identical copies); now also `ContractBundleItem`, `PurchaseRequisitionLineItem`, `PurchaseOrderLineItem` (behaviour changes FIN-03, FIN-04) and the integrity expected amount (FIN-05) |
| `money(value)` | `Decimal(str(v or '0'))`; unreadable raises `InvalidOperation`; HU | `tax.services._money`, `integrations.providers.tax.base.money` (identical) |
| `quantize_cents(value)` | `Decimal(v)` (a float at its binary value; `None` raises `TypeError`); HU | `_q2` in `pricing.services`, `psa.billing.queue`, `psa.billing.ticket_charges` (identical) |
| `parse_amount(raw)` | typed text → Decimal HU, or `None` for blank, non-numeric, NaN, Infinity | `float(request.POST['amount'])` in three views (FIN-06) |

The old names stay as aliases, so imports and callers are unchanged. Helpers whose rule differs (for example
`advisor.facts.q2`, which returns `None` for `None`) were left alone.

Tests: `psa/tests/test_financial_characterization.py` (153.31, what every calculation returns; a behaviour change
is an edit there with the old value in the docstring) and `psa/tests/test_financial_fixes.py` (one regression
class per fixed defect).

## Register

Severity: high = wrong amount billed, paid or exported; medium = wrong stored amount or a figure people act on;
low = display, estimate or report only; info = reviewed, no defect.

| ID | Component | File | Description | Severity | Impact | Solution | Status | Test evidence | Commit | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|
| FIN-01 | Quote / invoice line total | `psa/models.py` | Two identical copies of the line-total rule | info | maintainability | `core.money.line_total`, both models call it | fixed (153.30) | `test_financial_characterization.py::LineTotalTests`, `::StoredLineTotalTests` unchanged | 081f03109 | — |
| FIN-02 | Rounding helpers | `pricing/services.py`, `psa/billing/queue.py`, `psa/billing/ticket_charges.py`, `tax/services.py`, `integrations/providers/tax/base.py` | Five copies of two cent-rounding rules | info | maintainability | aliases of `core.money.quantize_cents` / `money` | fixed (153.30) | `::RoundingHelperTests` unchanged | 926a40a8f | — |
| FIN-03 | Contract bundle items | `psa/models.py` `ContractBundleItem.line_total`, `Contract.bundled_subtotal` | Unrounded product (4 places, int `0` when blank); the page subtotal summed those, while bundle billing rounds every line HU: lines shown 0.03 + 0.03 under a subtotal of 0.05 while each period billed 0.06; profitability revenue carried sub-cent amounts | low | contract page and profitability estimate (`reports.queries` "bundled" column); nothing stored or exported | both use `core.money.line_total`; subtotal = sum of rounded lines. **Behaviour change** | fixed (153.32) | `::ContractBundleTests` | 1612cd189 | the contract form's JavaScript preview still sums floats (FIN-15) |
| FIN-04 | Purchase orders, requisitions | `psa/models.py` `PurchaseOrder/PurchaseRequisition.recompute_totals`, line `line_total` | Subtotal and tax computed unrounded (tax up to 8 places) and saved to `DecimalField(12,2)`: SQLite stores the text as REAL and Django reads it back through a float quantized BANKER (tax 2.525 → 2.52); MariaDB `DECIMAL` rounds HU on insert (2.53). The PO page right after saving showed the unrounded value; the PDF the stored one | medium | amount on the PO sent to a vendor depended on the database backend | lines `core.money.line_total`, subtotal = sum of rounded lines, tax `core.money.money`. **Behaviour change** for fractional quantities and half-cent tax | fixed | `test_financial_fixes.py::ProcurementRoundingTests`, `::ProcurementTotalsTests` | 222e7fc74 | existing POs and requisitions keep their stored totals until recomputed (no data migration); `po_form.html` preview (FIN-15) |
| FIN-05 | Billing → Before posting reconciliation | `psa/billing/integrity.py` `_fixed_expected` | Expected amount = unrounded sum of quantity × price rounded once BANKER; the invoice rounds each line HU → correct invoices reported as "differs" by a cent | low | false reconciliation warnings | sum `core.money.line_total` per line | fixed | `test_financial_fixes.py::ReconciliationHalfCentTests` (fails on the old code), `::IntegrityExpectedTests` | c395bf483 | — |
| FIN-06 | Payment, charge, ticket expense forms | `psa/views.py` `payment_add`, `charge_add`, `ticket_expense_add` | Amount parsed with `float()`: `nan`/`inf` passed the positivity check and the DecimalField raised an unhandled ValidationError (HTTP 500); a 0.005 payment was stored as 0.00 (float, then the database's half-even) | medium | float money reaching stored payments and invoice lines; server error on bad input | `core.money.parse_amount` (Decimal, finite, HU) | fixed | `test_financial_fixes.py::MoneyFormInputTests` (errors on the old code), `::MoneyFormInputTests` (characterization) | b1c85e961 | an unreadable expense amount is still saved as 0 (unchanged behaviour; the form has no positivity rule) |
| FIN-07 | Ticket coverage | `psa/billing/coverage.py` lines 309, 317, 340, 354 | `chargeable_amount` quantized BANKER while invoices round HU | low | the field is not read outside tests today | add `rounding=ROUND_HALF_UP` when a caller appears | open | — | — | no caller to test against |
| FIN-08 | Refunds and disputes | `payments/services.py` `request_refund`, `apply_refund`, `record_dispute` | Amount quantized BANKER; `request_refund` lets `InvalidOperation` escape on non-numeric input | low | differs from HU only for typed amounts with 3+ decimals; provider amounts are whole minor units | `core.money.parse_amount` / `money` with a refusal message | open (pinned) | `::RefundDisputeAmountTests` (pins 40.005 → 40.00, InvalidOperation on 'abc', lost dispute takes the first recorded amount) | — | characterized 2026-12-20 with the payments fake provider HTTP; the fix needs an owner decision (half-up for refunds, as invoices) |
| FIN-09 | Contract documents | `contracts/content.py` `totals` vs `line_total` | Lines rounded HU each; document subtotal, discount and tax computed on unrounded figures and rounded once, so the lines can sum to more than the document total (three lines of 1 × 0.03 at 50% off: lines 0.02 each = 0.06, document total 0.05) | low | contract document display | Owner decision 2026-12-19: per line, like invoices and quotes — subtotal is the rounded gross per line, discount the difference to the rounded line totals, tax rounded once on the taxable line totals; the example now totals 0.06 | fixed | `::RoundingHelperTests.test_report_and_import_helpers` (updated: lines add up to the total) | — | Issued and signed versions are unaffected: their totals are frozen in the version content, rendered HTML and PDF (hash-checked); drafts and new versions use the new rule. contract tax_rate is a percent, psa tax_rate a fraction (info) |
| FIN-10 | Price resolution | `pricing/services.py` `resolve_price`, `apply_price_to_line` | Tiered / markup unit prices resolve to 4 places but the line keeps 2: a graduated 3-unit line resolves to 2.00 and bills 3 × 0.67 = 2.01 | medium | a tiered item can bill a cent per line more or less than its tiers | Owner decision 2026-12-19: a line bills quantity × the unit price it shows; `PriceResult.line_total` is that amount and a warning names both figures when the bands differ ("The tiers total 2.00; at the unit price 0.67 the line bills 3 x 0.67 = 2.01."), shown in the item picker and the ticket charge form. No money column changed | fixed (rule decided) | `::PricingResolveTests` (updated) | — | Billing unchanged; the difference is now shown where the price is chosen |
| FIN-11 | Accounting and tax provider payloads | `integrations/providers/accounting/quickbooks_online.py`, `xero.py`; tax providers `avalara.py`, `taxjar.py` | Amounts sent as `float(Decimal)` | info | JSON has no decimal type; every value has ≤ 12 significant digits (max_digits), which a float carries to the cent exactly | none needed | accepted | `::AccountingAmountTests` | — | revisit if max_digits grows past 15 |
| FIN-12 | Distributor prices | `integrations/providers/distributors/*.py`, `pricing/distributor_prices.py` `_price` | Feed prices parsed with `float()`, then `Decimal(str(float))` quantized BANKER and stored as `PriceBookItem.cost` | low | a 3-place vendor cost (12.345) stored 12.34 instead of 12.35 | parse with Decimal, HU | open (pinned) | `::DistributorPriceParsingTests` (pins the float answers of Pax8, TD Synnex and Ingram, `_price` 12.345 → 12.34, the stored cost) | — | characterized 2026-12-20 with stubbed provider HTTP |
| FIN-13 | Reports | `reports/financials.py`, `reports/views.py` (MRR, ARR, overage), `reports/queries.py`, `Contract.profitability_snapshot` | Report figures converted to float and Python `round()`; several `quantize` BANKER | low | report display only | Decimal through to the template | open (pinned) | `::ReportFigureHelperTests`, `::ReportRevenueFigureTests`, `::ReportPageFigureTests` (margin 1.25 → 1.2, cost of time 0.025 → 0.02, ARR = 12 × the rounded MRR: 1700.04, agreement overage, profitability estimate) | — | report-only; no stored or billed amount. Characterized 2026-12-20 |
| FIN-14 | Project time & materials | `psa/models.py` `Project.actual_amount`, `billable_summary` | Total hours × rate quantized BANKER; the invoice bills per entry, each rounded HU | low | project summary can differ from the invoice by cents | sum the per-entry lines | open | — | — | estimate |
| FIN-15 | Form previews | `templates/psa/po_form.html`, `requisition_form.html`, `contract_form.html` | JavaScript previews multiply floats and `toFixed(2)` without the HU helper that `quote_form.html` uses | low | preview can show a cent different from the saved total | reuse the quote form's `r2()` | open | — | — | client-side only; the server recomputes on save |
| FIN-16 | Minutes → hours | `psa/models.py` (`actual_hours`), `psa/billing/legacy.py`, `psa/billing/reconciliation.py` | BANKER where `invoicing._hours2` uses HU | info | none: minutes are integers and minutes/60 is never an exact half hundredth (100m/60 = k + 0.5 has no integer solution) | none needed | accepted | `::RoundingHelperTests.test_ticket_charge_and_invoicing_line_totals` (`_hours2`) | — | holds while durations are whole minutes |
| FIN-17 | Invoice balance | `psa/models.py` `Invoice.balance` | `quantize` BANKER | info | none: difference of two 2-place values is exact | none needed | accepted | `::InvoiceTotalsTests` | — | — |
| FIN-18 | Late fees | `psa/management/commands/psa_apply_late_fees.py`, `psa_audit_late_fees.py` | Same formula (balance × pct / 100, HU), but credits are netted differently (`net_balance_due` vs credit memos dated on or before the charge) | low | the audit can report a fee the apply command computed differently | share one balance rule | open | `psa/tests/test_billing_arithmetic.py::HalfUpRoundingTests` | — | needs the late-fee owner's review of which netting is intended |
| FIN-19 | Line total on unsaved NaN / Infinity | `core/money.py` `line_total` | `'NaN'` quantity returns `Decimal('NaN')`; `'Infinity'` raises `InvalidOperation` (the try covers parsing only) | info | unsaved objects only: DecimalField refuses non-finite values on save | kept byte-identical for 153.30 | accepted | `::LineTotalTests.test_non_finite_and_float_inputs` | — | — |
| FIN-20 | Ticket page expense total | `psa/views.py` `ticket_detail` (`total_expense_billable`) | `sum(float(e.amount))` | info | context value not used by any template | Decimal sum, or remove | open | — | — | — |

## Calculations reviewed

HU = cent ROUND_HALF_UP; BANKER = quantize without `rounding=`; "none" = not rounded. "Char." = covered in
`test_financial_characterization.py`.

| Calculation | Location | Rule (after this review) | Where the result goes | Char. |
|---|---|---|---|---|
| Quote / invoice line total | `psa/models.py` → `core.money.line_total` | HU per line, `Decimal(str())`, invalid → 0.00 | document subtotal, PDFs, accounting push, tax lines | yes |
| Quote / invoice subtotal, tax, total | `Quote/Invoice.recompute_totals` | sum of HU lines; tax = taxable sum × rate, HU once; a tax calculation from the tax app wins | stored | yes |
| Invoice payments and status | `Invoice.recompute_totals` | Decimal sum of payments | stored | yes |
| Balance, credited amount, net balance | `Invoice.balance`, `credited_amount`, `net_balance_due` | exact Decimal, BANKER quantize (no effect) | display, late fees, payments | yes |
| Credit memo | `Invoice.create_credit_memo` | copies lines negated; amount HU | stored invoice | yes |
| Contract bundle line and subtotal | `ContractBundleItem.line_total`, `Contract.bundled_subtotal` | HU per line (was none) | contract page, profitability estimate | yes |
| Bundle period amount and lines | `Contract.bundle_period_total`, `bundle_period_lines` | HU per line; prorated line HU | invoice lines | yes |
| Retainer amount | `Contract.base_recurring_amount` | hours × rate HU; explicit amount as given | invoice lines | yes |
| Prorated period | `Contract.recurring_period_lines` | HU | invoice lines | via `test_billing_arithmetic` |
| Requisition / PO line and totals | `psa/models.py` | HU per line, tax HU (was none) | stored, PO PDF | yes |
| Ticket charges line | `psa/billing/ticket_charges._line_total` | HU | ticket estimate, stored expense | yes |
| Invoice preview total | `psa/billing/invoicing.lines_total` | HU per line | preview | yes |
| Time quantity | `invoicing._hours2` | HU (minutes / 60) | invoice line quantity | yes |
| Coverage chargeable amount | `psa/billing/coverage.py` | BANKER (FIN-07) | not read | no |
| Reconciliation expected | `psa/billing/integrity._fixed_expected` | HU per line (was BANKER once) | report | yes |
| Billing queue adjustments | `psa/billing/queue` `_q2` | HU | stored charge | helper yes |
| Late fee | `psa_apply_late_fees` | balance × pct / 100 HU | stored charge | `test_billing_arithmetic` |
| Sales tax | `tax/services.py` (`_money`) | HU (flat: on the sum; manual: per line) | stored tax calculation, invoice tax | helper yes; `tax` tests |
| Tax provider amounts | `integrations/providers/tax/base.money` | HU | provider request | helper yes |
| Price resolution | `pricing/services.resolve_price` | unit 4 places HU, total HU; line unit 2 places HU (FIN-10) | line unit price | yes |
| Stripe / GoCardless minor units | `integrations/providers/payment/stripe.to_minor/from_minor` | HU to minor units; zero-decimal currencies | provider request, stored payment | yes |
| Refund / dispute amount | `payments/services.py` | BANKER (FIN-08) | stored, provider request | yes |
| Accounting push | QuickBooks Online `_sales_lines`, Xero `_line_items` | `float()` of HU Decimal (FIN-11) | provider request | yes |
| Distributor cost | `pricing/distributor_prices._price` | float parse, BANKER (FIN-12) | stored cost | yes |
| Contract document totals | `contracts/content.totals`, `line_total` | HU per line; totals are sums of the rounded lines, tax HU once (FIN-09) | contract document | yes |
| Payment / charge / expense input | `psa/views.py` → `core.money.parse_amount` | HU, finite only (was float) | stored | yes |
| ITFlow import | `imports/migration/itflow.money` | BANKER, invalid → 0.00 | imported amounts (historical data, kept as imported) | yes |
| Executive license value | `executive/providers._money` | BANKER | display | yes |
| Advisor figures | `advisor/facts.q2` | HU, `None` stays `None` | display | yes |
| Reports (MRR, ARR, margins, profitability) | `reports/*`, `Contract.profitability_snapshot` | float / `round()` (FIN-13) | display | yes |

Not found: currency conversion. Amounts carry a currency code but nothing converts between currencies.

## Stored data

No migration changes a stored amount and no historical migration was edited. FIN-03 and FIN-05 change display and
reports only. FIN-04 changes the totals of a purchase order or requisition the next time they are recomputed (a
line edited, a requisition converted); existing rows keep their stored values. FIN-06 changes only amounts typed
from now on.
