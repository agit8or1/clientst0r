# Tickets, dispatch and projects

How technicians find, create and work tickets, plan who does what on the Dispatch Board, and run projects.
Everything here is in **Service Desk** in the sidebar and needs the native service desk (`psa_enabled`).
The numbers in each screenshot match the list under it. Every screenshot is a capture of the application
against a demo database; the customers and people in it are invented.

For a first look at a ticket, read [Working a ticket](GETTING_STARTED.md#working-a-ticket) in Getting
started. This guide goes further.

## The ticket list

**Tickets → All Tickets** (`/psa/`). Every ticket you may see, newest first. The list
ignores the customer switcher: it always covers every customer you can reach. Pick a customer in the
*Client* filter to narrow it.

<!-- guide-figure: guide-ticket-list -->
![The ticket list with numbered callouts on the view tabs, the filter bar, a ticket subject, the Next column and the New ticket button](images/guides/guide-ticket-list.png "Tickets → All Tickets.")

1. Views of the same list, under Tickets in the sidebar: All Tickets, Overview, My Queue, Unassigned, SLA, Escalated and Approvals (and AI Inbox when AI is on), then Recurring Tickets, Canned Replies, Email Ingestion and the workflow rules.
2. Filters: search, customer, status, priority, category, queue, assignee, request type, age, SLA and sort. They are in the address, so a filtered list can be bookmarked.
3. The subject opens the ticket; the ticket number sits under it.
4. Next: whose move it is. Reply when the customer spoke last, waiting when you did.
5. New ticket.
<!-- /guide-figure -->

- **Filters** are part of the page address, so a filtered list can be bookmarked or shared. *Queue*
  also offers four work queues: Open, Waiting on us, Waiting on customer and Customer replied (the same
  lists My Queue counts). *Age* finds tickets opened more than 1, 3, 7 or 30 days ago; *SLA* picks one SLA
  state; *Sort* orders by SLA deadline, age or newest.
- **Views** (the bar above the title) keeps filter sets you save, with one you can make open by default.
- **Next** says whose move it is: *Needs reply* when the customer spoke last (or nobody has answered yet),
  *Waiting on customer* when you did, *Follow up* once that wait passes 3 days, *Waiting on vendor*, or
  *Closed*. *Last activity* shows what happened last and who did it.
- The list shows at most 200 tickets; the count reads "(first 200)" when it is cut off. Narrow the
  filters to reach the rest.

**Who sees it.** MSP staff see the tickets of every customer their role allows (`tickets_view`). A
customer's own users who reach this page see only tickets shared with them, as in the portal, and only
the All Tickets list.

### The other views: Overview, Unassigned, SLA, Escalated, Approvals

The tabs next to All Tickets are the same list with a filter applied (`?view=` in the address). They are
for MSP technicians only; anyone else gets the plain list.

| Tab | What it shows |
|---|---|
| Overview | Counts of open tickets: open, assigned to me, unassigned, SLA at risk, SLA breached, pending approvals and escalated, plus open tickets by SLA state. Each count opens its list. |
| Unassigned | Open tickets nobody has, soonest SLA deadline first, with an assignment control on each row. |
| SLA | Open tickets with their SLA state, time left (or how long overdue) and deadline. Chips above the list filter to Breached, At risk, On track, Paused or No SLA, with counts. |
| Escalated | Open tickets a customer escalated from the portal, most recent first, with who escalated, when and why. |
| Approvals | Pending approvals tied to tickets, and change-board (CAB) votes waiting for you. **All approvals** opens the full approvals list. |
| AI Inbox | OPTIONAL AI, see below. |

*At risk* means the deadline is within the next 2 hours of working time on the ticket's SLA calendar (see
[SLA calendars](#sla-calendars)): on a weekdays-only calendar a deadline at 10:00 on Monday is at risk late on Friday. A ticket whose status pauses the SLA (for
example waiting on the customer) is *Paused*; a ticket with no deadline is *No SLA*, never given one.

<!-- guide-figure: guide-ticket-unassigned -->
![The Unassigned view with numbered callouts on the SLA column, the assignment picker and the Dispatch Board link](images/guides/guide-ticket-unassigned.png "Tickets → Unassigned.")

1. SLA state and time left (or overdue by). The list reads soonest deadline first.
2. Assign the ticket from the list. Shown only where you may assign it.
3. Open the Dispatch Board to plan the week instead.
<!-- /guide-figure -->

The assignment control appears only where the assignment would be accepted. **Assign to…** (any MSP
technician) needs the *assign tickets* permission for that customer, and the ticket must belong to the
customer in the customer switcher unless you are in Global View. Without that, **Assign to me** (or *Take*)
assigns it to you if you may edit the customer's tickets.

On the Approvals tab, **Approve** and **Deny** appear only where you may decide. Otherwise the row says
why: the customer decides in the portal, it waits on an earlier stage, you requested it yourself, your
access is read-only, or an AI action needs the AI action approval permission. A CAB vote opens the change
record, where you vote.

### My Queue

**My Work → My Queue** (`/psa/my-work/`), also a tab on the ticket list. Everything waiting on you: running
timers, your open tickets, tickets where the customer replied, the Waiting on us / Waiting on customer
tabs, reminders, appointments and pending approvals, with monitoring panels for MSP staff. It is described,
with a screenshot, in [My Work](MY_WORK.md).

### AI Inbox (OPTIONAL AI)

**Tickets → AI Inbox** (`/psa/ai/inbox/`). Shown only when AI is switched on
(`psa_ai_enabled`) and only to MSP technicians; otherwise the page does not exist. It lists AI
suggestions that still need a person: *Pending review* (awaiting senior approval, the default), *Drafts*
(drafted by AI, awaiting a technician) or *All open*. Each row shows the ticket, customer, kind (reply,
action or triage guidance), risk and a preview. **Open** goes to the suggestion on the ticket, where it is
approved, edited or rejected. You see only suggestions you are allowed to see, at most 200. Nothing in the
inbox acts on its own.

The demo database has no AI suggestions, so there is no screenshot.

## Creating a ticket

**New ticket** on the ticket list or My Work (`/psa/new/`).

- **Client** is required. Only customers without an active connection to an external PSA are offered; a
  customer whose tickets live in another PSA cannot get native tickets. With no eligible customer the page
  says so and stops.
- **Subject** is required. Description, queue, status, priority and type are set on the form.
- **Asset** (optional) must belong to the chosen client.
- **Assign to** (optional) appears for people allowed to assign; only MSP technicians can be chosen.
- **Attach a workflow** (optional) starts a published workflow checklist on the new ticket.
- You need the *create tickets* permission for the chosen customer, and write access.
- **Dictate** (under Subject and Description) fills the field from speech where the browser supports speech
  recognition (Chrome and Edge, Safari); the browser asks for the microphone first. The text can be edited before
  saving, and a dictated description is noted in the ticket's audit entry. Where dictation is not available the
  button is hidden and the fields are typed as usual.

The SLA deadlines (first response and resolution) are set when the ticket is created, separately for each:
the customer's own SLA override for that priority first (set in the onboarding wizard's SLA step, inherited from
a parent customer), then the customer's active contract SLA times, then the priority's targets. This applies to
every new ticket with a priority, whatever created it (this form, the portal, e-mail, recurring schedules, the
mobile app, alerts); a deadline the creator already set is kept. Changing the priority works the deadlines out
again; otherwise stored deadlines are not recalculated. Deadlines count working time on the ticket's
[SLA calendar](#sla-calendars) from when the ticket was opened, or clock time when no calendar applies.

When the customer's [support policy](CUSTOMER_360.md#support-policy) has critical technician instructions, or
allows only authorized requestors, the form shows them as soon as the customer is chosen.

A request from the service catalog opens the same form with the request's own fields, and builds the
subject and description from the answers. A ticket can also be opened from an RMM alert or an asset, which
fills in the customer, asset and subject.

## Working a ticket

Open a ticket from any list (`/psa/t/<ticket number>/`). [Working a ticket](GETTING_STARTED.md#working-a-ticket)
covers the conversation and the reply composer. The header and side column hold the rest.

<!-- guide-figure: guide-ticket-work -->
![A ticket's header and side column with numbered callouts on the priority, status, queue and assignee badges, the SLA badge, Watch, Actions, the closeout checklist and the Details card](images/guides/guide-ticket-work.png "A ticket: header and side column.")

1. Priority, then status, queue and assignee.
2. SLA state: on track, warning, breached (response or resolution) or paused.
3. Watch: get emails about new activity.
4. Actions: assign to me or a technician, change status, close with a resolution.
5. Closeout checklist: steps marked required must be ticked before the ticket can close; sign-off.
6. Details: type, source, impact, urgency, contact, site and asset.
<!-- /guide-figure -->

- **SLA badge.** *On track*, *warning* (less than a quarter of the resolution time left), *SLA breached*
  (response or resolution), *Paused* or *Resolved*. While a ticket sits in a status that pauses the SLA,
  the time is not counted: leaving that status moves both deadlines out by the working time spent waiting. A
  resolved ticket's clock is stopped too, so reopening it resumes the clock without charging the time it was resolved.
- **SLA clock.** The card in the side column names the calendar the deadlines run on, its hours and time zone, where
  it came from (contract coverage for the priority, contract, customer, parent customer or install default), each
  deadline and the working time left.
- **Actions.** *Assign to me*; *Assign to tech* and *Unassign* for people with the assign permission;
  *Change status*; *Close with resolution…* (key `x`). A closed ticket offers *Reopen ticket* instead.
- **Watch** emails you about new activity on the ticket.
- **Others on the ticket.** A yellow banner says when another technician has the same ticket open, and
  whether they are replying. If new entries arrive while you write, your post is held and the new entries
  are highlighted, so you can read them before posting again. Unsent replies are kept as a draft.
- **Side column** (MSP staff): your private reminders, Cc addresses, the active contract and its hours,
  related problem records, similar tickets for the customer, the closeout checklist, details, the asset and
  site, kit to take on site, vault entries for the customer (titles only; open one to see it), workflows,
  and AI Assist when AI is on.
- **Critical instructions** (MSP staff). When the customer's support policy flags its technician instructions
  as critical, a red alert at the top of the ticket shows them; **Acknowledge** records that you read them
  (once per ticket and policy version, audited; it never blocks work or closing). The alert also says when the
  requester is not one of the customer's authorized requestors. See
  [Customer 360](CUSTOMER_360.md#critical-instructions-on-tickets).

### On site: dictation and the completion signature

- **Dictate** under the reply box turns speech into text in the reply or internal note (where the browser
  supports speech recognition; the microphone is asked for first). Check the text before posting: a dictated
  entry is stored like any other, marked *via voice* in the conversation with the recognizer's confidence and
  language kept alongside.
- **Completion signature** (MSP staff, side column) lets the person on site sign the work off with a finger on
  the phone. Enter their name (and optionally their title), have them sign in the box, and **Save signature**;
  tick *Record where it was signed* to store the phone's location with it. The image is checked on the server
  (a blank or unreadable drawing is refused), an internal note records who signed, and the capture is audited.
  A ticket holds one signature; **Remove signature** (with an optional reason, confirmed and audited) clears it
  so it can be signed again. You need the *edit tickets* permission for the customer.

### Closing a ticket

*Close with resolution…*, or choosing a resolved or closed status in Actions, opens the close-out form:
status, **closure category** and **resolution summary** are required, and the summary is visible to the
customer. The ticket cannot close while:

- a closeout checklist step marked *required* is still open;
- no time is logged and the service desk settings require time before closing;
- the chosen status needs a sign-off and nobody has signed off (**Sign off** in the closeout checklist).

Closure requirements set under Service Intelligence add further checks (root cause, customer confirmation,
supervisor approval and others); see [Service Intelligence](SERVICE_INTELLIGENCE.md#quality-intelligence-closure-requirements).
A customer's support policy can attach a checklist template to new tickets of a given type or queue; its
required steps block closing like any other required step (see
[Customer 360](CUSTOMER_360.md#support-policy)).

Closing a ticket with unbilled time or items keeps them and flags the ticket for billing review; nothing is
invoiced automatically.

### Time on a ticket

<!-- guide-figure: guide-ticket-time -->
![The Time and Charges card on a ticket with numbered callouts on the totals, the running timer, the time entry form and the logged entries](images/guides/guide-ticket-time.png "Time & Charges on a ticket.")

1. Total and billable minutes on this ticket.
2. A running timer: add a note, then Stop & log.
3. Log time by hand, or Start timer: minutes, classification, work type, role and notes.
4. Logged entries, with classification and agreement.
<!-- /guide-figure -->

MSP staff also get a compact **timer** at the top of the ticket, above the conversation, so it is visible
without scrolling. **Start timer** and **Stop & log** work without reloading the page: the button shows the
running state and the elapsed time, and a screen reader is told when the timer starts or stops. The server
decides: it applies the same permission and ownership rules as before, and stopping logs the same time entry.
If you have the ticket open in two tabs, the timer refreshes when you switch back to a tab. Without
JavaScript the same buttons still work as an ordinary form that reloads the ticket.

**Workspace layout.** In **My Profile** (and the account menu: L1, L2, L3) you can choose how much of the
ticket page and My Work starts open: *Essentials* folds secondary panels (follow-up, reminders, Cc, close-out
checklist, site, Time & Charges) behind a **More** button, *Standard* is the default layout, and *Advanced*
also opens the optional sections. The layout only changes what is shown first; it never changes what you are
allowed to do, and everything folded away is one click on **More**.

**Time & Charges** is shown to MSP staff only. **Start timer** runs a timer on the ticket (it also appears
under Running timers in My Queue); **Stop & log** saves it as a time entry. Or enter minutes by hand with a
classification (billable, covered, non-billable, warranty, goodwill, awaiting classification), work type,
role and notes. Items, the billing summary and **Send to billing** are further down the same card; what
happens to billable time is described in [Billing, prepaid hours and contracts](BILLING.md).

### What customers see

A customer user who opens a ticket sees the shared conversation and their own attachments. Internal notes,
time, items, contract hours, the side column's technician panels and similar tickets are not sent to them
at all.

Internal notes and internal attachments are shown to MSP staff whose role includes *See internal ticket notes*
(`tickets_view_internal`) for the ticket's customer. Every built-in technician, manager and auditor role has it;
the Sales roles do not.

### SLA calendars

**Administration → General → Service Desk → SLA calendars** (administrators) decides when SLA clocks run.

![The SLA calendars list with the install default, a weekdays calendar and an around-the-clock calendar](images/sla-calendars/calendars-default-1280.png "Service Desk settings → SLA calendars.")

- A **calendar** has working hours per weekday (a second range per day for a split day; 24:00 ends a day), an IANA
  time zone (daylight-saving changes are followed: a working day stays the same length on the day the clocks
  change), and holidays. *Around the clock* counts every minute and ignores holidays.
- **Holidays.** Install-wide holidays and a customer's own holidays (Resourcing → Holidays) apply to every calendar
  that observes shared holidays; a calendar can also have holidays of its own, which are not days off for capacity
  planning.
- **Which calendar applies**, most specific first: the active contract's coverage for the ticket's priority, the
  contract's calendar (both on the contract form, MSP staff), the customer's calendar (the customer's SLA page;
  child customers inherit their parent's), the install default. With none, the clock runs around the clock.
- **Coverage per priority** on a contract, for example weekdays 8 to 5 for normal work and around the clock for
  priority 1. A priority change moves the ticket onto the matching coverage, with paused time counted on it.
- A ticket created outside working hours starts its clock when work starts. Routing's business hours read the same
  calendar.
- **Existing tickets keep their deadlines** when calendars change. *Recompute due dates* previews, per customer or for
  every open ticket, what would change; tick the tickets and the confirmation to apply. Targets already met or missed
  keep their deadline, and each change is in the audit log.

![A ticket's SLA clock card naming the calendar and where it came from](images/sla-calendars/ticket-default-1280.png "A ticket's SLA clock.")

### Ticket settings

The **Configure** menu on the Tickets tabs holds Recurring Tickets, Canned Replies, Email Ingestion, and
(MSP staff) Workflow Rules and the Workflow Flow Map.

#### Workflow rule limits and charges

- **Firing limits.** A rule runs at most 300 times an hour on all tickets together and 20 times an hour on one
  ticket, unless the rule sets its own *Most runs per hour* / *Most runs per ticket per hour* (1–500; install-wide
  defaults: `PSA_WORKFLOW_MAX_FIRES_PER_HOUR`, `PSA_WORKFLOW_MAX_FIRES_PER_TICKET_PER_HOUR`). A firing over a limit
  is not run; the rule's run log shows *Cut off by the firing limit*, with later cut-offs within 10 minutes counted
  on the same entry, and the rule list shows the reason. Inside one ticket event the loop guard and the 50-action
  budget still apply.
- **Charges need approval above a limit.** An *Add a charge* step creates the charge at once only when the amount
  is within the rule's *Automatic charge limit*. Larger amounts — and every charge when the limit is blank, the
  default — wait under **Workflow Rules → Charges awaiting approval** (also linked from Billing review) until someone
  with *Add charges* (`billing_manage_charges`) for the ticket's customer approves or rejects them. Nothing is
  billed before that; each decision is audited; a rule still bills a ticket at most once. Setting or changing the
  limit needs the same permission for the rule's customer (every customer for an MSP-wide rule).
- **E-mails to technicians.** *E-mail a technician* stores the message together with the step and sends it right
  after; the rule goes on with its next step without waiting for the mail server. The run log says *handed to the
  delivery outbox*, which means stored, not yet delivered. If the mail server does not answer, the message is tried
  again for about two days; after that, or when the server refuses it for good, it is given up and shown as a system
  warning (details for superusers in Django admin → Delivery outbox). Just before sending, the recipient is checked
  again: no message goes out when the person is inactive, has no e-mail address or may no longer see the ticket, or
  when the ticket was deleted or moved to another customer. The server under **Settings → Email** is used when it is
  set up. In rare cases a message can arrive twice: when Clientst0r stops between the mail server taking the message
  and recording that. Both copies have the same Message-ID.

## Dispatch Board

**Tickets → Dispatch Board** (`/psa/dispatch/`). Technicians against a date range: who is working,
what is booked, what is due and what is still waiting. It shows the customers in the customer switcher, or
every customer you hold *view tickets* for in Global View. MSP staff only; scheduling needs the *assign
tickets* permission for the ticket's customer.

<!-- guide-figure: guide-dispatch-board -->
![The dispatch console in Week view with numbered callouts on the view buttons, the summary strip, a technician row, an appointment, a due-date marker, the queue tabs and a queue card](images/guides/guide-dispatch-board.png "Tickets → Dispatch Board, Week view.")

1. Day, Work week, Week, Two weeks, Month and Agenda. Previous, Today and Next step by the view; Go to jumps to a week, a date or a custom range.
2. Unassigned, not scheduled, scheduled today, overdue, SLA at risk, available and overbooked technicians, and scheduled capacity. Click one to open that part of the queue.
3. One row per technician: availability now, team, scheduled and remaining hours, open tickets and utilization.
4. An appointment: a scheduled time with the technician. Drag it to another technician or day, or open it with Enter.
5. A due date (the deadline), shown as a flag. It is not a booking until the ticket is scheduled.
6. The queue: unassigned, assigned but not scheduled, overdue, due today, upcoming, SLA at risk and scheduled outside these dates.
7. Drag a ticket onto a technician's day to schedule it, or press Enter on it for the quick view.
<!-- /guide-figure -->

### Due dates and appointments

A ticket's **due date** is its deadline (the resolution deadline, or the first-response deadline when there is
none). It shows as a dashed flag on the assigned technician's day and in the queue. An **appointment** is a
time booked with a technician: start, end, remote or onsite, the site, and notes for the technician. It shows
as a block. A ticket can have several appointments (a return visit). Scheduling a ticket also assigns it to
that technician; changing a due date never moves an appointment.

### Views and navigation

- **Day** puts the hours on a line, **Work week** shows Monday to Friday, **Week** and **Two weeks** start on a
  Monday, **Month** is a calendar of all appointments and **Agenda** lists two weeks day by day.
- **Previous**, **Today** and **Next** step by the view (Alt+← and Alt+→ do the same). **Go to** jumps to the
  previous, this or next week, to a date, or shows a custom range of up to 62 days. Click a day's heading to
  open it in Day view.
- **Refresh** (or R) reloads the board. It also refreshes by itself, within about 30 seconds, when another
  dispatcher changes an appointment or a ticket in view, but not while you have a dialog open. Only the
  technician rows, days and queue entries that changed are redrawn: your scroll position, the queue search and
  the card you are on stay as they are. The changed cards are outlined for a few seconds, and a message names
  the ticket (or says how many changed).
- **Full screen** (or F) folds the navigation away.
- The board remembers your view, filters, density, card fields and queue width for your account. **Reset all**
  under Filters goes back to the defaults.

<!-- guide-figure: guide-dispatch-day -->
![The dispatch console in Day view: technicians against an hour axis, with working hours, a lunch break, a technician in another time zone, appointments and a resize handle](images/guides/guide-dispatch-day.png "Tickets → Dispatch Board, Day view.")

1. Hours of the day. White is the technician's working time; hatched is outside it, on leave or a holiday.
2. A break: a gap of up to three hours between two working windows (here a lunch hour). It is left out of capacity, and an appointment across it is listed as a conflict.
3. This technician works in another time zone (set in their profile). Their working hours are read in that zone and drawn in the board's.
4. Drag an appointment along the line to move it; drag its right edge to change how long it takes.
5. Full screen folds the navigation away. Refresh reloads the board; it also reloads by itself when another dispatcher changes something.
<!-- /guide-figure -->

### Technician rows

Each row shows availability now (green dot), team, scheduled and remaining hours for the range, open tickets
assigned and a utilization bar. Hours come from the technician's shifts (**Shifts & Locations → Shift
Schedule**); without shifts, from their working hours; without either, 08:00–17:00 on weekdays is assumed.
Working hours and shifts are clock times in the technician's own time zone (their **Profile → Time zone**), the
same zone the scheduling checks use; the board shows everything in the installation's time zone. A row whose zone
differs shows it under the name (a globe and, for example, *UTC*): if that zone is wrong, the technician sets the
right one in their profile and the hours move to where they belong.
Approved leave and holidays take the day out. A break is a gap of up to three hours between two working
windows on the same day: enter split working hours (for example 08:00–12:00 and 12:45–17:00) or two shifts, and
the board shows the break hatched on the Day timeline and as a cup with the times in the other views. It isn't
counted as available time, and scheduling an appointment across it is listed with the other conflicts. Longer
gaps are a split day and show as plain time off. A hatched cell is time off; a red outline is a day booked beyond
the hours available; a red mark on an appointment means it overlaps another. Rows can be collapsed or hidden
(only in your browser), grouped by team and filtered by technician or team. There is no record of breaks, so
lunch is not shown.

People who are not technicians (or are deactivated) keep a marked row when tickets are still assigned to them,
and cannot receive work.

### The queue

The queue on the right replaces the old *Other* column. Its tabs: **Unassigned**, **Assigned, not scheduled**
(no upcoming appointment), **Overdue**, **Due today**, **Upcoming** (due within 7 days), **SLA at risk** (due
within 2 hours) and **Scheduled outside this range**, each with a count. Search filters the cards as you type;
the list can be sorted by priority and due date, due date, age or customer. Drag the separator to widen it, or
fold it away with the arrow. The counts on the tabs and in the summary strip include every open ticket that
matches the board's filters. A tab lists its first 400 tickets in the chosen sort order and says when it holds
more; the queue search looks only through the listed cards, so use the board search or filters to reach the
rest.

### Scheduling

- **Drag** a queue card or a due flag onto a technician's day (on the Day view, onto the hour). The scheduling
  dialog opens with the technician, date, start (the first free time on that day), duration, remote or
  onsite, site and notes. **Schedule** saves it; **Assign only** assigns without booking a time.
- **Move** an appointment by dragging it to another technician or day; the dialog opens with the new values.
  **Resize** on the Day view by dragging its right edge. **Return to queue**: drop it on the queue, or use the
  button in the dialog or the quick view.
- **Without a mouse**: every card can be reached with Tab; Enter opens the **quick view** with the ticket's
  details, suggested technicians and the same actions (Schedule, Change appointment, Return to queue).
- **Status and priority** can be changed in the quick view. A new priority moves the ticket's SLA deadlines
  (from when it was opened, with the customer's contract targets). To resolve or close a ticket, open it: the
  close-out (resolution summary, checklist) is on the ticket page.
- **Conflicts** — another appointment at that time, approved leave, a holiday, or a time outside the
  technician's shifts or working hours — are listed in the dialog; saving again schedules it anyway, and the
  audit log records that they were accepted. The same appointment twice is refused.
- If someone else changed the appointment since your board was drawn, nothing is overwritten: the board says so
  and reloads.
- **Undo** in the confirmation puts the previous state back, through the same checks.
- Every change is checked on the server (permission, the ticket's customer, an MSP technician, a site of that
  customer) and written to the audit log.

### Cards, filters and suggestions

- **Density**: compact, comfortable or detailed. **Filters → Card fields** chooses what a card shows. Hover a
  card for its full text.
- **Filters**: search, technicians, teams, customers, priorities, statuses, remote or onsite, SLA (at risk,
  breached or overdue, no due date), group by team, hide technicians without work, weekends and completed
  appointments.
- **Suggested technicians** (the bulb on a queue card, the dialog and the quick view) ranks technicians by
  skills, availability and workload, the customer's technician preferences, and the ticket's SLA: when it is
  overdue or due within 2 hours, technicians working now rank higher and busy or off-shift ones lower. The
  reasons are listed with each name. With travel estimates on, a technician who shares their position also gets
  points for being close to the ticket's site (full points at the site, none at 60 minutes' estimated travel,
  straight-line), and the nearest technician is shown too. Suggestions never assign or reschedule anything.
- **Suggestion weights.** Service Desk Settings → *Technician suggestions* sets the points for each factor:
  skills, customer membership, working now, leave, the open-ticket count that counts as busy, the customer's
  preferences, SLA urgency and travel time. Set a factor to 0 to leave it out; *Restore the defaults* puts back
  the original points. Only superusers change them, and every change is in the audit log.
- **Customer technician preferences.** With the customer selected, open Service Desk Settings →
  *Per-customer Service Desk settings*; the *Technician preferences* card lists preferred technicians and
  technicians to avoid. A preferred technician is suggested higher; one to avoid is suggested last, with the
  reason shown. Only superusers change them, and every change is in the audit log.
- **Travel estimates.** When technicians share their location (each one opts in under Shifts & Locations →
  Location Sharing), technician rows show how old their position is.

<!-- guide-figure: guide-dispatch-weights -->
![Service Desk Settings, Technician suggestions: the points for each factor behind the suggested technicians, with their defaults](images/guides/guide-dispatch-weights.png "Administration → General → Service Desk → Technician suggestions.")

1. Points added for each skill keyword found in the ticket's subject or description.
2. How many open tickets count as busy; busy technicians lose the points set beside it.
3. Travel time: full points at the ticket's site, none at the minutes set beside it. Counts only while dispatch locations are on.
4. Restore the defaults puts back the original points.
<!-- /guide-figure -->

<!-- guide-figure: guide-dispatch-twoweeks -->
![The dispatch console in Two weeks view, compact density, dark theme](images/guides/guide-dispatch-twoweeks.png "Tickets → Dispatch Board, Two weeks view, dark theme.")

1. Compact, comfortable or detailed cards; the fields on a card are chosen under Filters.
2. Drag to widen or narrow the queue; the arrow in the queue's header folds it away.
<!-- /guide-figure -->

### Routing Triage

**Tickets → Dispatch Board → Routing Triage** (`/psa/routing/triage/`). Open, unassigned tickets where
ticket routing either fell back (nobody qualified, or the customer could not be verified) or left a
suggestion for a dispatcher. Filter by routing result, priority, customer or text; each row shows the
routing reason. Open the ticket to **Accept** or **Dismiss** a suggestion there. Accepting assigns the
ticket, so it needs the *assign tickets* permission for that customer.

The list covers every customer whose tickets you may view, whatever the customer switcher says, up to 500
tickets. MSP staff only. It stays empty while routing is Off. Rules, modes and fallbacks are explained in
[Ticket Routing](TICKET_ROUTING.md); the demo database has no routing decisions, so there is no screenshot.

### Load Heatmap

**Tickets → Dispatch Board → Load Heatmap** (`/psa/dispatch/heatmap/`). One row per technician and one
column per day, from 7 days ago to 7 days ahead (today has a blue border). Each cell counts the tickets
assigned to that technician that are due that day, and the shade darkens as the count rises towards the
busiest cell in the window. Use it to spot a technician with far more due on one day than the others, then
rebalance on the Dispatch Board.

It uses the same scope as the Dispatch Board (the selected customer, or everyone in Global View), reads the
2,000 most recent tickets, and counts only open, assigned tickets with a deadline; closed and resolved tickets are left out. MSP staff
only.

## Projects

**Projects** (`/psa/projects/`). Projects of the customer in the customer switcher; MSP staff
in Global View see every project. Filter by status (Planning, Active, On Hold, Completed, Cancelled). The list
shows the client, status, owner, due date and number of tickets, up to 200 projects.

**New project** asks for a name and a client, then status, start and due dates, estimated hours, billable,
budget (hours and amount, with a warning level), billing type (time and materials, fixed fee, or milestone)
and, for a fixed fee, the amount. The owner defaults to you; people allowed to assign can pick another
technician. Reusable task lists are kept under **Configure → Project Templates**.

<!-- guide-figure: guide-project -->
![A project with numbered callouts on the project facts, Ready to bill, Profitability, Budget, the task tools, a task's Ticket button and the project's tickets](images/guides/guide-project.png "Projects → a project.")

1. Customer, owner, dates, estimated hours, billable. Edit changes them.
2. Ready to bill: what is waiting, and Create draft invoice (nothing is sent).
3. Profitability: revenue, labour cost and margin. Only staff allowed to see profitability.
4. Budget: hours and amount used against the budget.
5. Timeline, and Apply template: copy a template's tasks onto the project.
6. → Ticket: make a task a ticket so time can be logged on it. Set assignee and status per task.
7. Tickets in this project.
<!-- /guide-figure -->

- **Ready to bill** shows what is waiting: unbilled hours for time and materials, the fee for a fixed-fee
  project (once), or completed milestones. **Create draft invoice** needs the *send invoices* permission and
  creates a draft only; nothing is sent. For time and materials, if the customer's active contract has no hourly
  rate, the time cannot be priced and the button is not offered.
- **Profitability** (revenue, labour cost, margin and hours) appears only to MSP staff allowed to see
  profitability for the customer. It is an operational estimate, not accounting. Without technician cost
  rates it is marked *Incomplete*.
- **Budget** compares hours and amount used with the budget. With no contract rate the amount is left blank
  rather than shown as zero.
- **Tasks & milestones.** Add a task with an assignee, due date and milestone flag; change its assignee and
  status (To Do, In Progress, Blocked, Done, Cancelled) in place. **Apply template** copies a template's
  tasks onto the project and keeps the existing ones. **Timeline** shows the tasks as a schedule, where they
  can be moved.
- **→ Ticket** turns a task into a ticket so time can be logged against it (needs the *create tickets*
  permission). A task gets one ticket only; after that the button shows the ticket number.
- **Tickets in this project** lists the project's tickets.

## Related guides

- [Getting started](GETTING_STARTED.md): the dashboard, navigation and a first look at a ticket.
- [My Work](MY_WORK.md): My Queue, timesheets and your schedule.
- [Ticket Routing](TICKET_ROUTING.md): routing rules, on-call and triage.
- [Service Intelligence](SERVICE_INTELLIGENCE.md): reply rules, checklists and process flows, visit sheets and closure requirements.
- [Customer 360](CUSTOMER_360.md): support policies, critical instructions and policy checklists.
- [Billing, prepaid hours and contracts](BILLING.md): how ticket time and project work become invoices.
- [Support workflows](SUPPORT_WORKFLOWS.md): tickets raised from monitoring alerts.
- [Roles and access](ROLES_AND_ACCESS.md): the permissions named on this page.
