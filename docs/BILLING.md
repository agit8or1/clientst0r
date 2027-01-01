# Billing, prepaid hours and contracts

How time and charges on a ticket become invoices, and how agreements and contracts are signed.
This page describes what the application does as of v3.17.761. Everything here needs the native
service desk (`psa_enabled`) and MSP staff access; customers and portal users never see internal time,
item, cost or billing fields.

Screenshots: [Ready for Billing](images/github/billing-ready-dark.png) ·
[consolidated draft](images/github/invoice-consolidated-light.png) ·
[prepaid-hour ledger](images/github/contract-ledger-dark.png) ·
[Administration → General → Billing](images/github/settings-billing-light.png) ·
[sample contract library](images/github/contract-library-light.png) ·
[contract awaiting signature](images/github/contract-awaiting-signature-light.png).

<!-- guide-figure: guide-billing-ready -->
![Agreement billing review with numbered callouts on the month, tickets for billing, a customer's ready lines, Approve and the consolidated draft button](images/guides/guide-billing-ready.png "Business → Billing → Billing Review.")

1. The billing month. Step back or forward a month.
2. Tickets for billing: tickets whose time and items are waiting to be billed.
3. Ready for billing, per customer: the exact lines an invoice would carry, with amounts ready and on hold.
4. Approve, hold or exclude lines before invoicing.
5. Create draft invoices: one per ticket, or one consolidated draft per customer.
<!-- /guide-figure -->

## The path from work to invoice

1. **Log time and add items on the ticket (Time & Charges).** The timer and manual time ask for a
   classification (billable, covered, non-billable, warranty, goodwill, awaiting classification), a work type
   (standard, remote, onsite, travel) and a role. People with **Manage charges** can choose which agreement a
   time entry uses, from the agreements valid for that customer and date. Each entry shows actual and rounded
   time, covered and charged hours, rate, estimate and status.
2. **Add Item** puts a catalog item (priced for the customer), stock, or a one-off line (parts, hardware,
   licenses, travel, shipping, services) on the ticket. Credits need **Manage charges**; a price below the
   catalog minimum needs discount approval. Cost and margin are visible only with the internal-cost
   permission and are left out of the data, not just hidden. Stock is reserved when added, deducted once when
   marked used, and released when removed.
3. **Read the billing summary.** It shows the agreement, prepaid hours now and after approval, labor, items,
   fees, the unbilled total before tax and anything that blocks clean billing. **Review charges** shows the
   exact invoice lines. **Send to billing** marks the ticket for invoicing; it never creates an invoice.
   Closing a ticket that still has unbilled work flags it **Needs billing review**.
4. **Review in Billing Review → Ready for Billing** (Business → Billing → Billing Review, or one click from
   the dashboard: the **Ready to invoice** figure, which you can add under Customize, or **Ready to invoice** in
   the Billing summary panel), described below.
5. **Create drafts.** **Create draft** on the customer opens a preview of every line and total; **Confirm**
   creates the drafts. Nothing is sent automatically. A sent invoice is changed only by a credit note.

What bills nothing: non-billable, warranty and goodwill time. Left off the invoice with a warning: time
awaiting classification, stock that is reserved but not yet used, and time with no rate anywhere (never billed
at 0). Approved time is corrected only through the existing correction page; time or items already invoiced
cannot be changed from the ticket.

## Ready for Billing

The list shows 25 customers per page and leaves nothing out. With more than one page, the line above the list first
shows the totals of all customers, which load a moment later, and then the totals of the page. **only this customer**
shows one customer in full.

A section of **Billing Review**. Per customer it lists the exact lines each ticket sent to billing would
invoice, plus unbilled account charges, adjustments and completed project milestones.

| Action | What it does | Needs |
|---|---|---|
| Approve | Marks lines reviewed; creates nothing | Manage charges |
| Hold | Keeps lines off every invoice, with a reason and an optional until-date; the hold lapses on its own | Manage charges |
| Exclude | Keeps lines off every invoice until included again, with a reason | Manage charges |
| Add adjustment | A charge or credit with a reason; source records are never edited | Manage charges |
| Create draft (customer header) | Opens the draft preview for that customer (below); creates nothing | Send invoices |
| Create draft invoices for selected | One draft per ticket; nothing is sent | Send invoices |
| Create one consolidated draft for selected | See below | Send invoices |

Each customer's header shows the amount ready, the agreement recurring fees due, what is on hold or excluded,
how many lines are not invoiced yet, how many of them are approved and how many are customer-approved extra work.
Agreement fees due today are listed as their own lines (a customer with only a fee due is listed too); they are
billed once, either by the recurring billing run or by picking the agreement on a consolidated draft. Viewing the queue needs **View invoices**. All permissions are checked for that customer, and every action is
written to the audit log with its reason. Held and excluded work is never billed by any invoicing path.

### Create draft: preview and confirm

**Create draft** on a customer's header opens a preview with everything the drafts will contain: every ticket
with lines ready to bill and the customer's account charges, each line with its quantity, rate, amount and how it
is covered (covered by an agreement, prepaid hours, billable beyond prepaid hours, billable, credit), lines held
or excluded (shown struck through, not on the draft), the time covered and charged per ticket, anything that
keeps work off the draft (time awaiting approval or classification, a running timer), each draft's subtotal and
the total before tax. The lines and amounts are the ones the Ready for Billing list shows and the draft code
writes; the preview computes nothing of its own.

**Confirm** creates one draft per ticket plus one for the account charges (or, under **One consolidated draft
instead**, a single consolidated draft, optionally with an agreement fee). If any line or amount changed after
the preview opened, nothing is drafted and the preview opens again with the current lines. A second click or a
retry finds nothing left and creates nothing more. With one draft, it opens; with several, you return to the
Billing Review with their numbers. The confirmation is written to the audit log with the previewed total.

To draft only some tickets, tick them and use **Create draft invoices for selected** as before.

### Consolidated invoices

Select several tickets for one customer and choose **Create one consolidated draft for selected**. The draft
contains the tickets' lines in ticket order (each labelled with its ticket), then the customer's account
charges, then the project milestones you ticked (completed, priced milestones of milestone-billed projects), then,
if you pick it, the agreement fee for the current period. A milestone billed here is not billed again from the
project page, and the other way round. The picker says why an agreement
cannot be billed now (paused, ending, not due yet, already invoiced, needs e-signature, and so on). Each line
stays linked to the time entry, charge or agreement it bills. Everything runs under a per-customer lock, so a
double click or retry never bills anything twice, and the agreement period is claimed so recurring billing will
not bill it again. The draft opens for review.

Voiding an invoice releases its ticket time and account charges to be billed again.

## Recurring billing

**Billing → Billing Review → Recurring billing** (needs **Send invoices** for every customer):

- **Dry run** lists, for today, every agreement the daily run would bill (period, invoice date, amount) or skip
  and why (not due yet, waiting for a signature, more than one period behind, nothing to bill). Nothing is billed.
- **Automatic billing** is the daily scheduled run. Switching it on needs a dry run from the last 24 hours;
  switching it off never does. Both are audited.
- **Open problems**: an invoice that could not be generated, an agreement behind or waiting for a signature, a
  failed push to accounting or an invoice held for approval. Each is one entry per agreement and period, also
  shown in the system warnings (and their digest e-mail). The run that bills the period resolves it; you can also
  mark one resolved with a note. One agreement failing no longer stops the others from being billed.
- **End of the month**: a contract billed on the 29th, 30th or 31st is billed on the last day of a shorter month and
  on its own day again after that. Changing the next billing date sets a new day.
- **Bill in arrears** (contract option): each period is invoiced after it ends, dated the next period's start.
  An agreement billed in arrears that is set to cancel at the end of its period is billed for that last period
  and then cancelled.

## Extra work and out-of-scope time

- **Out of scope** (time classification) bills the time at the labour rate even under a managed-services,
  retainer or prepaid agreement; it never uses prepaid hours.
- **Extra work approval** (ticket page): describe the work with an estimate and pick the time and item lines that
  wait for it. The customer approves or declines it in the portal (client approvals); someone with **Manage
  charges** can instead record a decision given by phone or e-mail, with a note. Lines waiting for a decision, or
  declined, are not billed; approved lines bill as usual and are marked customer-approved in Ready for Billing.
  Add Item can put a new line on a pending request. Everything is audited; the customer never sees cost.
- **Add Item stock** lists the customer's stock and the MSP's stock (the organization you work in), with a
  storage-location filter.
- **Mobile API**: `GET /api/mobile/v1/tickets/<id>/billing/` returns the ticket's time, items, totals and what
  blocks billing (cost and margin only with the cost permission); `POST` adds an item (needs **Edit tickets**).

## Invoicing an accepted quote

An accepted quote that the customer signed can be billed from its one-off lines: open the quote and choose
**Create invoice…** in the Invoice card (needs *Send invoices* for the customer).

- The review page lists every line. One-off lines are ticked; untick the ones to bill later (for example hardware
  not yet delivered). Lines for a recurring price-book item are never copied: recurring charges are billed through a
  billing contract.
- The invoice is a **draft** at the prices the customer accepted, with each line linked to its quote line and price-book
  item. Approval, tax and sending work as for any other invoice.
- A quote is invoiced once. Opening the page again (or a double click) goes to the invoice already made; voiding that
  invoice lets you create a new one. To bill lines you left out, add them to the draft.
- The quote must still match its signature; a quote changed after signing has to be signed again first.

## Billing contract from an accepted quote

The same Billing card on an accepted, signed quote has **Create billing contract…** (needs *Send invoices* for the
customer). The review page lists the quote's lines:

- Lines for a recurring price-book item billed monthly, quarterly or yearly can be chosen; they must share one
  frequency, because a billing contract bills at one frequency. Their total at the accepted prices becomes the
  contract's per-period amount. One-off lines are invoiced from the quote instead; other frequencies are shown but
  cannot be chosen.
- You set the contract name, start date, term and automatic renewal. The contract notes list the lines it came from.
- The contract is created as a **draft** and linked to the quote. Activating it follows the usual e-signature rule:
  the signed contract document stays separate and is linked to the billing contract.
- A quote creates one billing contract; opening the page again goes to it. Cancelling that contract lets you create
  a new one.
- The quote's **Service plan and contract terms** (included hours, hourly and overage rates, payment terms, SLA,
  inclusions and exclusions, plus the plan) are part of what the customer signs and are copied onto the contract.
  The chosen lines become the contract's bundled services, keeping their price-book links, and are billed line by
  line on each recurring invoice; their total is the per-period amount.

## Price book, plans and the item picker

**Billing → Price Book & Plans** lists price books (install-wide, or one customer's own) and service plans. People
with *Manage price books* add and edit items (SKU, unit, price, minimum, recurring frequency, distributor SKU);
every price change is kept in the item's price history. Cost and margin are shown only to roles with *See internal
costs*. *Distributor price* copies a distributor's current price into an item's cost.

In the quote, invoice and contract editors the tag button on a line opens the item picker: it searches the price
book items that apply to the customer and fills the description and the customer's price (overrides, tiers and
scheduled changes applied). The line keeps a link to the item and a snapshot of cost and list price taken when it
was picked; later price-book changes never re-price it. The price stays editable; a price below the item minimum
is flagged for discount approval.

A billing contract can reference a plan: **Apply plan** on the contract page copies the plan's hours (per billing
period), SLA and included items, and adds the plan's monthly and per-user / device / server prices as bundled
services (once).

## Billing bundled services

A contract's bundled services are informational unless **Bill bundled services** is on (Edit contract → Renewal
and billing). With it on, every recurring invoice gets one line per bundled service in addition to the recurring
amount: a monthly service on a quarterly contract is billed ×3, a yearly one on the anniversary of the start date,
and both are prorated with the base fee. One-time services are billed once, on the next invoice (voiding that
invoice releases them). The hours × rate fallback is not used when the bundle is billed. Contracts that existed
before this setting keep it off, so a recurring amount that already includes the bundle is never billed twice.
Payment terms set a due date on recurring invoices.

A signed contract document creates its billing contract with the signed lines, hours, rates, payment terms and
start / next billing date. When the signed lines are untaxed and add up exactly, they are billed line by line;
otherwise the signed total stays the recurring amount and the lines are shown for reference.

## Prepaid-hour ledger

Each contract with prepaid or rollover hours keeps a ledger of postings that cannot be edited or deleted:
purchases, use, overage, expiry, reversals and manual adjustments. Open it from the contract page
(**Prepaid-hour ledger**).

- Only **approved** time uses hours. Draft and pending time uses nothing; rejecting or returning approved
  time gives its hours back; approving twice never deducts twice.
- Blocks are used earliest expiry first. Unused hours expire 45 days after a block ends.
- Retainers billed monthly, quarterly or yearly get a fresh allowance each cycle. With a rollover percentage,
  that share of a closed cycle's unused hours moves into a rollover block that starts with the next cycle and
  expires after the contract's rollover expiry days (never, when 0); the rest expires with the cycle. Each cycle
  rolls over once (daily contract lifecycle job). Extra blocks of hours can be recorded at any time.
- A low balance raises a system warning. Contract options: billing priority, allow negative balance, low
  balance warning threshold.
- When two agreements tie for a time entry, nothing is used until someone with billing permission chooses.
- Manual adjustments and extra blocks need **Manage charges** for that customer and a reason, and are audited.
- Remaining hours on the contract list, the ticket banner and the mobile app read the ledger.
- Time-and-materials time worked after the upgrade is priced from rate cards (minimum time, billing
  increments, trip fees once per onsite day, holiday rates). After-hours and weekend rates are not applied
  automatically yet. Existing invoices are never repriced.

Before relying on it, run `manage.py billing_preview` to compare old and new ticket invoices per customer;
`manage.py prepaid_ledger_reconcile --dry-run` compares each block with the old counter.

## Administration → General → Billing

**Administration → General → Billing** (superusers and staff who can approve invoices). One page for: invoice
approval threshold, agreement-usage approval percentage, late fee percentage and days overdue, automatic
accounting push for recurring invoices, quote approval threshold, default tax rate and default currency, and
whether month-to-month contracts are exempt from the e-signature rule (exempt by default).

Approval thresholds and late-fee terms can be overridden per customer and per contract; the page shows each
value and the level it comes from. Every change is validated and audit-logged. The invoice approval threshold
applies to draft invoices only; a sent invoice is never put back on hold. A late fee is added as a separate
account charge and never edits the invoice.

### Invoice layout and branding

The same page sets the **invoice layout** and the **invoice footer text**. The layout changes how an invoice's
lines are presented, never the lines, tax or totals:

| Layout | What the customer sees |
|---|---|
| Itemized (default) | Every line, as before. |
| Grouped by ticket | Lines under a heading per ticket (number, subject, subtotal); lines without a ticket under *Other charges*. |
| Monthly summary | One row per category (labour, items and expenses, fees, agreement fee, account charges, other) with totals. *PDF with detail* adds the itemized lines as an appendix. |
| Summary + service report | The monthly summary plus the tickets worked: number, subject, dates, hours, technicians and resolution summary. |

The layout can be overridden per customer and per contract, and chosen on a draft invoice; the invoice's own
choice wins, then the contract, then the customer, then Settings → Billing. When an invoice leaves draft, the
layout it would render with is stored on it, so a sent invoice always looks the same, even if the defaults change
later. The staff view, the customer portal and the PDF use the same layout.

The service report is written for the customer: it never shows ticket comments, time-entry notes or anything
marked internal, and a ticket the customer may not see is listed by number and hours only.

Invoices carry your letterhead: the name, address, phone, e-mail and logo of your organization, falling back to
the company name and logo under Administration → General (Whitelabeling / Branding), and the footer text (payment instructions, thanks,
registration numbers) at the foot of each invoice. Footer text is plain text.

## Contracts: samples, terms and e-signature

- **Sample library** (Business → Contracts → Templates). Twelve starter agreements: managed services
  (month-to-month, 12-month, 36-month), prepaid block hours, a project statement of work, break-fix / time and
  materials, and a master services agreement with a service schedule. **Use this sample** makes your own
  editable copy. Samples are starting points, **not legal advice**, and contain review notes that block sending
  until you replace them. Updates never overwrite a sample you edited.
- **Terms.** Contracts and billing contracts carry a term (month-to-month, annual, multi-year or a custom fixed
  term) and a notice period. Existing contracts were given the term their dates imply and bill as before.
- **E-signature before it takes effect.** Every quote, and every contract that is not month-to-month, needs the
  customer's e-signature before it can be accepted, converted, activated or billed. Staff cannot mark it
  accepted for the customer. Changing the signed terms needs a new signature.
- **Amendments to a billed agreement.** A signed contract document can create a draft billing contract, or be linked
  to an existing draft or active billing contract of the same customer (*Link to an existing billing contract* on
  the signed document's page). The billing contract of the agreement an amendment or renewal came from is offered
  first. Linking changes neither record: the billing contract counts the new signature only while its terms match
  what was signed, and the page says when they differ. A document links to one billing contract, and the link is
  recorded in the document's history.
- **Viewed tracking.** Quote, invoice and contract links record first view, last view and view count. Quote and
  invoice pages show Sent → Viewed → Signed / Accepted / Paid, and lists show a Viewed badge. The first view
  writes an audit entry, fires a `quote.viewed`, `invoice.viewed` or `contract.viewed` webhook and tells the
  person who created the document. For quotes and invoices that is a notification in the top-bar bell
  (**Quotes and invoices opened by customers**, which opens the *Opened documents* list at
  `/psa/opened-documents/`) until they mark it read, and an email when their profile has email notifications on
  (part of their digest if they chose one). Staff previews, email security scanners and bots are not counted. Invoice
  emails include a link to view the invoice in the customer portal.
- **No-sign-in invoice links.** For a recipient without a portal account (a lead, for example), tick *Include a
  link that opens the invoice without signing in* on the e-mail form. That recipient gets a link of their own that
  shows the invoice, its lines and totals and a PDF, and nothing else: no payment, receipts or other invoices.
  The link works for 60 days, and stops when the invoice is voided. Views are recorded as *Link sent to …*. Only a
  keyed hash of the link is stored. A link is cancelled again when the e-mail fails. The option is off unless you
  tick it, so normal invoice e-mails still point to the portal sign-in.

## Accounting sync (QuickBooks Online and Xero)

Administration → Integrations → Accounting. After an invoice is pushed, later
changes reach the accounting system through the **sync queue**
(`/integrations/accounting/queue/`, button *Sync queue*):

- **Invoice updates and voids.** Saving a pushed invoice queues an update (its
  current lines, dates and tax); voiding it queues a void (Xero deletes a
  draft instead). An invoice voided in the accounting system is never revived.
- **Credit memos** are pushed as a QBO credit memo / Xero credit note with
  positive amounts and applied to the invoice they credit while it has a
  balance; otherwise the credit stays on the customer account there. A memo is
  queued when it is issued against a pushed invoice, or by *Push to
  accounting* on the memo.
- **Payments and refunds** from the payment gateways (see `docs/PAYMENTS.md`).
- **Tax** is sent with the mapped codes once sales tax is configured
  (`docs/TAX.md`).
- **Webhooks** (optional): enter the webhook URL shown on the connection in
  the provider's developer portal and paste its verifier token (QBO) or
  webhooks key (Xero) on the connection. Every delivery must carry a valid
  HMAC-SHA256 signature; invoices voided or paid in the accounting system are
  then picked up within minutes instead of at the hourly sync.

Every queued job has a stable billing-event id (the same event cannot be
queued twice) and a request id the provider uses to replay a retried request.
Temporary failures retry with increasing delays (1 min up to 6 h, at most six
attempts); a job that cannot succeed by retrying (refused by the provider,
missing mapping or account) stops as **Needs review**, where it can be retried,
cancelled or marked resolved with a note. The page also shows the
**billing-event integrity** report: invoice pushes with an unknown outcome,
local invoices sharing one provider invoice, an invoice pushed as several
provider invoices, payments that look recorded twice, and how many duplicate
events were refused.

All provider calls are tested against mocked HTTP; verification against real
QuickBooks Online and Xero sandbox companies is roadmap item 71.11.

## Financial definitions

Every report, Business Overview card, dashboard widget and CSV export that shows revenue, cost, profit or
margin uses one set of definitions, computed in one place (`reports/financials.py`). The same customer and period
give the same figure everywhere. Report pages that show these figures have a **Definitions** panel; nothing here
changes an invoice or a stored amount.

| Figure | Definition |
|---|---|
| **Billed revenue** | Issued invoices (sent, partially paid, paid, overdue — not drafts, not void) dated in the period by **invoice date**, **excluding tax**, **net of credit notes**. An issued credit note reduces billed revenue on its own date and counts under the contract, project and service line of the invoice it credits. |
| **Collected revenue** | Payments received in the period by **payment date**, **net of refunds** (a refund or lost dispute is a negative payment). The tax share of each payment is removed in proportion to its invoice: amount × (total − tax) ÷ total. Payments on a void invoice, or on an invoice with tax but a zero total, still count and mark the figure **partial**. |
| **Recognized revenue** | Billed revenue spread over its service period. Contract-period invoices (billing period start plus the contract's monthly, quarterly or yearly frequency) are spread pro rata by day; every other invoice is recognized on its invoice date, because invoice lines carry no service period. A straight-line approximation, not accounting-system revenue recognition. |
| **Direct cost** | By the date of the work (a ticket's costs count under the contract covering that customer on that date): labour (every time entry, billable or not, at the technician's cost rate on that day — never an assumed rate), ticket items at unit cost × quantity, ticket expenses at their amount, and lines on issued invoices that carry a unit cost (lines billing time or a ticket item are not counted twice). Credits to the customer are not costs. Purchase orders, licences and overheads are not included. |
| **Gross profit** | Billed revenue − direct cost for the same customer and period. |
| **Margin** | Gross profit ÷ billed revenue; none when billed revenue is zero. |

**Partial figures.** An hour without a cost rate or an item without a unit cost makes direct cost **partial**: the
cost shown is the known part, gross profit and margin show as unknown, and the page says why — for example
"Partial — 2 technicians have no cost rate (6.5 h)". Set technician cost rates on the Tech Cost Rates page (`/resourcing/cost-rates/`) and
unit costs on items to complete them.

**Figures that are deliberately something else**, and named so:

- **Contracted MRR / ARR** — contracts' recurring amounts normalized to a month; a commitment, not revenue.
- **Attributed labour revenue** (profitability by technician, margin analytics, effective rate by technician) —
  billable hours × the entry's bill rate; a measure of labour value, not what was invoiced.
- **Contract-terms estimate** (contract page) — revenue from the contract's terms over its window, shown next to
  the billed revenue from the contract's invoices.
- **Receivables** (aging, balances, billing reconciliation) — what customers owe, including tax. Billing
  reconciliation counts issued invoices only.
- **Ticket billing estimate** (ticket Charges tab) — what the ticket's unbilled work would bill at.

Amounts are summed as stored; an install that invoices in several currencies sees them added together.
