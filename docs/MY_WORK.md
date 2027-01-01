# My Work, shifts and scheduling

The pages a technician uses to run their own day: the work queue, scheduled tasks, the weekly timesheet,
leave, skills and working hours, the shift schedule, location sharing for dispatch, the timeclock and the
task calendar. The numbers in each screenshot match the list under it. Every screenshot is a capture of the
application against a demo database; the customers and people in it are invented.

Most of these pages need the native service desk (`psa_enabled`); Scheduling needs `scheduling_enabled`.
Both are switched on by an administrator ([Administrator guide](ADMIN_GUIDE.md)). You see only the tabs
your role allows ([Roles and access](ROLES_AND_ACCESS.md)).

## My Queue

**My Work → My Queue** (`/psa/my-work/`) is everything waiting on you, in one page.

<!-- guide-figure: guide-my-queue -->
![My Work → My Queue with numbered callouts on the My Work tabs, the Mine / All customers switch, running timers, tickets near SLA breach, my open tickets and unacknowledged alerts](images/guides/guide-my-queue.png "My Work → My Queue.")

1. My Work in the sidebar: your queue, tasks, timesheet, schedule, leave and more. You see only the pages your role allows.
2. Mine shows the customers you work for; All customers widens the waiting queues, devices and alerts to every customer you can reach.
3. Timers you left running, with Stop.
4. Tickets due within two hours or already breached. Work it opens the ticket.
5. Your open tickets, soonest SLA first. View all opens the same list in Tickets.
6. Unacknowledged RMM and security alerts at your customers, each with Review or Open device.
<!-- /guide-figure -->

- **Ticket queues.** *My open tickets* and *Customer replied* list tickets assigned to you. *Waiting on us*
  and *Waiting on customer* are tabs on one card. Only public replies count: an internal note never moves a
  ticket between queues. Each count matches the ticket list its *View all* link opens.
  - *Customer replied*: the customer wrote after the last staff reply.
  - *Waiting on customer*: the status pauses the SLA and is not a vendor wait (for example Waiting on Client).
  - *Waiting on us*: the status is active and the customer spoke last, or nobody on staff has replied yet.
    A ticket where staff replied last sits in neither waiting queue.
- **Running timers** shows any timer you left running on a ticket, with **Stop**. You can start and stop the
  same timer from the top of the ticket without a page reload (see [Tickets](TICKETS.md)).
- **Workspace layout.** Under *Essentials* (My Profile or the account menu) the lower panels (Waiting on us /
  customer, Recent devices, Scheduled maintenance, remote sessions, AI suggestions) are folded behind
  **More**; *Standard* is today's layout and *Advanced* opens every optional section. Layout only; it never
  changes what you can do.
- **Panels for MSP staff.** Near SLA breach, Unacknowledged alerts, Devices needing attention (needs an RMM
  connection), Needs your review, Scheduled maintenance, Recent devices, active remote sessions, Reminders,
  Appointments (scheduled tasks assigned to you: overdue, today and the next 7 days) and Pending approvals
  (ticket approvals, timesheets, change votes, invoices on hold and RMM approvals you can act on).
  *AI suggestions to review* is **OPTIONAL AI** and appears only when `psa_ai_enabled` is on.
- **Mine / All customers.** Mine covers the customers you work for (your tickets, technician access,
  memberships and the selected client). All customers widens the waiting queues, devices and alerts to every
  customer you can reach. MSP staff only.
- **Customer users** who open this page see only their own ticket queues, built from tickets they are
  allowed to view; none of the staff panels appear.

How to log time and what happens to it afterwards is in [Getting started](GETTING_STARTED.md#working-a-ticket)
and [Billing](BILLING.md).

## My Timesheet

**My Work → My Timesheet** (`/psa/timesheet/`) lists the time you logged on tickets this week, Monday to
Sunday: start time, ticket, notes, minutes, billable, and whether the entry is already in a submission.
Each entry has a **History** link with its approval trail. Another week opens at
`/psa/timesheet/<year>/<ISO week>/`.

- **Submit week** sends every entry not yet in a submission for approval, with an optional comment.
  Nothing can be submitted twice while a week is pending.
- **Rejected:** the whole week comes back with the approver's note. Fix the entries on the tickets and submit
  again.
- **Sent back:** an approver can return single entries with a reason while approving the rest. Fix them on
  the ticket and resubmit; they go up as a new revision and the approved part stays approved and locked.
- Needs the service desk switched on. Every signed-in user sees only their own entries.

## Timesheet Approvals

**My Work → Timesheet Approvals** (`/psa/timesheet-approvals/`) is the queue of submitted weeks. It is
shown to superusers and to MSP staff whose role lets them approve leave for every customer (the leave
approval permission stands in for timesheet approval).

<!-- guide-figure: guide-timesheet-approvals -->
![Timesheet Approvals with numbered callouts on the filters, bulk approve and reject, a pending week, the payroll CSV link and recent decisions](images/guides/guide-timesheet-approvals.png "My Work → Timesheet Approvals.")

1. Filter by technician, and the recent decisions by approved or rejected.
2. Tick weeks, add an optional note, then Approve selected or Reject selected.
3. A submitted week: the technician, the week, entry and minute totals and their comment. Open it to send single entries back.
4. Payroll CSV: approved weeks for the last 30 days, one row per technician and week.
5. The last 50 decisions, with who decided and their notes.
<!-- /guide-figure -->

- **One week at a time.** Open *View entries* on a week, tick **Send back** with a reason on any entry that
  needs fixing, then **Approve, sending back the ticked entries**. If every entry is sent back, the week is
  rejected.
- **Several at once.** Tick weeks and choose **Approve selected** or **Reject selected**.
- Approving locks the entries against further edits. Rejecting detaches them so the technician can fix and
  resubmit.
- You cannot decide your own timesheet; only a superuser can.
- **Payroll CSV** exports approved weeks (by default the last 30 days): technician, week, total and billable
  minutes. It needs permission to view the whole team's resourcing data.
- Saved views (*All timesheets*, *Rejected*) keep the filters you use most.

## My Schedule and Shift Schedule

**My Work → My Schedule** and **Schedule → Shifts & Locations → Shift Schedule** open the same page
(`/resourcing/shifts/`): a week grid of who works when. Dispatch, on-call and ticket routing read it;
a technician with no shift falls back to their working hours (see [My Resources](#my-resources)). More on
routing is in [Ticket routing](TICKET_ROUTING.md).

<!-- guide-figure: guide-shift-schedule -->
![Shift Schedule with numbered callouts on the week navigation, the team filter, the week grid and pending leave, and the form for adding a weekly shift](images/guides/guide-shift-schedule.png "Schedule → Shifts & Locations → Shift Schedule.")

1. My Schedule in the sidebar opens this page. Managers also find it under Schedule → Shifts & Locations, next to Location Sharing and Timeclock; Configure holds shift templates and dispatch locations.
2. Step a week back or forward, or return to this week.
3. People who can see the team choose all technicians or one team.
4. One row per technician: shifts, approved and pending leave, and holidays. A shift that clashes with leave is marked in red.
5. Shift managers add a shift template to a technician or team on chosen weekdays. Until a template exists, it asks you to create one first.
<!-- /guide-figure -->

- **Who sees what.** MSP staff only, with the service desk on. A technician sees their own row. People
  who can view the team (the team-view permission) or manage shifts see every technician and can filter by
  team. Customer users never reach this page.
- **The grid** shows each day's shifts (on-call shifts carry a badge), approved and pending leave and
  holidays. A shift on a day of approved or pending leave, or on a holiday, is marked in red, and the
  number of clashes is shown above the grid.
- **Managing shifts.** Superusers and MSP technicians who can approve leave or manage routing rules create
  shift templates (Configure → Shift Templates: name, start and end, on-call, colour) and add them to a
  technician or a team on chosen weekdays, from a start date and optionally until an end date. Saving warns
  straight away about clashes with leave over the next four weeks. A template already in use is switched off
  rather than deleted.

## Location Sharing

**Shifts & Locations → Location Sharing** (`/field-ops/dispatch-sharing/`) is your own choice to share your
position with dispatch. MSP staff only.

- When you share, the mobile app's on-shift location pings keep **one** last known position for you.
  Dispatchers (MSP staff) see how old it is and how far you are from a ticket's site, and routing rules can
  offer a ticket to the nearest eligible technician.
- Customers never see your position, distances or travel times. Only a recent position is used (30 minutes
  by default) and it is deleted after the retention period (8 hours by default). Pings outside your shifts
  or working hours are dropped. At a customer site in geofence-only mode, only the site's centre point is
  kept.
- **What dispatch has now** shows your stored position, if any. Turning sharing off deletes it at once.
- If geo-aware dispatch is switched off, the page says so and nothing about your location is used, whatever
  you choose. Superusers switch it on under Configure → Dispatch Locations.

## Timeclock

**Shifts & Locations → Timeclock** (`/field-ops/timeclock/`) shows clock-ins made from the mobile app. It is
for accounts with the Django staff flag and superusers.

- **Currently clocked in:** technician, customer, ticket, start and duration. Entries open longer than
  8 hours are flagged *missing clock-out*, longer than 12 hours *long shift*.
- **Pay-period totals:** hours per technician from closed entries in the last 7 days.
- **Payroll export (CSV)** covers the last four weeks: technician, week start, hours, overtime hours (above
  40 in that row) and customer.

## My Leave

**My Work → My Leave** (`/resourcing/leave/`) is where you request and track time off. Any signed-in user
can use it for their own requests.

<!-- guide-figure: guide-my-leave -->
![My Leave with numbered callouts on Request Leave, the pending requests with Cancel, upcoming approved leave and past requests](images/guides/guide-my-leave.png "My Work → My Leave.")

1. Request Leave: type, dates, half day and a note for the approver.
2. Requests waiting for a decision. Cancel withdraws one.
3. Approved leave that has not ended yet.
4. Everything else: past, denied and cancelled requests.
<!-- /guide-figure -->

- **Request Leave:** type (vacation, sick, personal day, bereavement, jury duty, parental, unpaid, other),
  start and end dates, a half-day flag for a single day, and a note for the approver.
- Requests start as pending. You can cancel a request only while it is pending.
- Approvers (MSP technicians with the leave approval permission) decide requests in the approvals queue.
  Nobody decides their own request except a superuser. Pending and approved leave shows on the
  [shift schedule](#my-schedule-and-shift-schedule).

## My Resources

**My Work → My Resources** (`/resourcing/me/`) is your profile for resourcing: what you can do and when you
work.

<!-- guide-figure: guide-my-resources -->
![My Resources with numbered callouts on skills, certifications, leave this year, billable target and working hours](images/guides/guide-my-resources.png "My Work → My Resources.")

1. Your skills, with proficiency and years of experience.
2. Certifications with issuer and expiry. SOON marks one that expires within 60 days.
3. This year's leave: approved and pending requests and days used.
4. Your weekly billable-hours target, and your loaded cost rate (MSP staff only).
5. The days and hours you work. Dispatch and routing use them when you have no shift.
<!-- /guide-figure -->

- You add, edit and delete your own skills, certifications (issuer, credential ID, issue and expiry dates,
  verification link, attachment) and working hours. Accounts with the Django staff flag and superusers can
  manage another person's rows from the roster.
- **Working hours.** With no rows you count as always working: capacity reporting and the off-shift
  location filter cannot use your hours.
- **Loaded cost rate** is shown only to MSP staff; people with the cost-rate permission can change it.

## My Billable Target

**My Work → My Billable Target** (`/resourcing/billable-target/`) shows the weekly billable hours you are
expected to log, whether the target is active, and any note. With no target set, the default is 32 hours a
week. Only MSP technicians with the cost-rate permission can set or change a target, including their own;
everyone else sees it read-only.

A change takes an **Effective from** date (today or earlier). Utilization and capacity reports use the target that
applied on each day of the period, so changing a target does not rewrite earlier periods. The page lists the
history: each target, the date it applied from, and who set it.

## Scheduling: All Tasks, My Tasks and Calendar

**Schedule → Scheduling** holds recurring and one-off jobs for the customer selected in the client
switcher: maintenance windows, restore tests, reviews. It appears when `scheduling_enabled` is on. With no
customer selected, the lists are empty.

<!-- guide-figure: guide-scheduled-tasks -->
![Scheduled Tasks with numbered callouts on the Scheduling tabs, New Task, the filters, an overdue task and a recurring task](images/guides/guide-scheduled-tasks.png "Schedule → Scheduling → All Tasks.")

1. Scheduling in the sidebar: All Tasks, My Tasks, Calendar and Wallboard.
2. New Task: title, priority, due date, recurrence, who signs off and when to warn.
3. Filter by status and priority, or jump to your tasks or overdue ones.
4. An overdue task: past its due date and not yet completed.
5. A recurring task. When it is completed, the next occurrence is created.
<!-- /guide-figure -->

- **All Tasks** (`/scheduling/tasks/`) lists the customer's tasks with priority, status, due date,
  recurrence and assignees. Filter by status or priority, or jump to your tasks or overdue ones.
- **New Task** asks for a title, description, priority, due date, recurrence (daily, weekly, bi-weekly,
  monthly, quarterly or every so many days), an optional linked ticket, email or SMS alerts, how long before
  the due date to warn, and who is assigned. Assignees are active members of that customer. Creating a task
  needs Editor or above; editing, deleting, completing or cancelling one needs Admin (or a staff account).
- **My Tasks** (`/scheduling/my-tasks/`, also on the My Work tabs) shows your pending and in-progress tasks
  for the selected customer, overdue ones outlined in red. **View & Sign Off** opens the task, where you sign
  off with an optional note and can comment.
- **Sign-off and completion.** A task completes on the first sign-off, or once every assignee has signed off
  when it requires all sign-offs. A recurring task then creates its next occurrence.
- **Calendar** (`/scheduling/calendar/`) groups the next 60 days of open tasks by due date. A task inside its
  warning window shows *Due soon*.
- The **My Queue** Appointments panel lists your assigned tasks across all customers, so you can see them
  without switching customer.

## Field Mode

**My Queue → Field mode** (`/psa/field/`) gathers what a technician needs on the road. Every ticket page also has a
**Site visit** card under the timer.

- **Site check-in / check-out.** **I have arrived** and **I have left** on the ticket record a site visit for you on that
  ticket, separate from the Timeclock. The card shows the total onsite minutes on the ticket and every visit; you can
  be checked in on one ticket at a time. **Onsite now** lists technicians currently checked in on tickets you can see.
- **Location (optional).** Turn on **Share my location with field records** to attach the device location and its
  accuracy (in metres) to timer start/stop and check-in/out. The browser asks permission first; nothing requires it,
  and with it off everything is recorded without a location. Field mode lists your located visits and time entries,
  and **Remove my stored locations** clears the coordinates from all of them (durations and miles stay).
- **Mileage.** When you check in with a location and your previous check-out (within 14 hours) also had one, a trip
  is logged automatically with the straight-line distance (fixes less accurate than 1 km are skipped). Correct it to
  the road distance in **My trips** (the computed figure is kept), or log a trip by hand against a ticket or customer.
  **Mileage report** totals miles per technician and per customer for a date range, with CSV export; people who
  approve timesheets can switch it to all technicians at those customers.
- **Offline access (administrator setting).** Everything below works only when an administrator turns it on in
  **Settings → Security → Security Settings → Offline access**; it is **off** on new installs and after upgrading (from v3.17.888 —
  v3.17.887's offline pages were on for every technician, and a device that kept anything deletes it at its next page
  load). The modes are *Off*, *On for technicians' browsers*, and *On only for browsers an administrator approved*
  (managed devices: on that browser, Field mode's **Request offline access for this browser** gives it a random
  enrolment token in an HttpOnly cookie — only its hash is stored — and a superuser approves or revokes it on the same
  settings page; one enrolment per browser, and another user signing in on the browser is not covered by it). The
  **retention period** (1–72 hours, default 24) bounds how long anything is kept: older saved pages and queued items
  are deleted on the device and refused by the server. Customer users never get offline copies or queues. Changes,
  requests, approvals and revocations are audited.
- **Offline.** Check-in, check-out, timer start/stop and manual trips made without a connection are kept on the device
  and sent when it reconnects (or with **Sync now**), with the time they really happened (within the retention
  period). A retried action is never recorded twice.
- **Offline pages.** Field mode, My Work and a *field copy* of the ticket pages you opened are kept on the device for
  reading while it has no connection; a saved copy opens under an **Offline — last updated …** banner. The field copy
  of a ticket holds only what field work needs: number, subject, status, priority, customer, site address, contact
  name/phone/email, requester, assignee, description, the public conversation and the internal notes *you* wrote (not
  other technicians' internal notes, system entries or secure messages), the site-visit panel and a reply/note box. It
  never holds vault entries or their titles, assets, attachments, time entries, billing or AI panels. Vault,
  passwords, secure notes, secrets, settings and administration pages are never kept, and a page the server marks
  `no-store` is not. Saved pages are tied to your sign-in and organization: signing out, signing in again, switching
  organization, another user signing in on the device, offline access being turned off or revoked for the browser,
  and the retention period passing each delete them. When the device reconnects it asks the server which saved
  pages you may still open and deletes the rest (for example a ticket of a customer you no longer have access to).
- **Replies and notes offline.** With no connection, **Post reply** / **Add internal note** keeps the text on the
  device, shows it as *Queued* under the composer and in Field mode's offline queue, and posts it when the device
  reconnects. The server checks it again then like any reply: your access to the customer and ticket, write
  permission, that the ticket is still open, new activity since you opened the page, and communication rules — a
  reply that needs supervisor approval is held for approval, never sent. A secure message cannot be queued. Anything
  refused stays in the queue marked **Not synced** with the reason (and, where it applies, the text is kept as your
  draft on the ticket), with **Open ticket**, **Copy text** and **Dismiss**; nothing is dropped silently, and a
  retried delivery never posts twice — also when two tabs sync at the same time.
- **Who a queued item belongs to.** Every queued item carries a token the server issued for your user and this
  sign-in (signed and time-stamped, so it cannot be made up on the device). Only your own items from your current
  sign-in are sent automatically. Items from an earlier sign-in (for example after your session expired) are listed as
  **Needs review** with **Send**, **Copy text** and **Dismiss**. Items saved before v3.17.888 have no such token: they
  are never sent, only listed as **Needs review** with **Copy text** and **Dismiss**. Another user's items are deleted
  when you sign in on the device. **Sign out** deletes your saved pages and queued items, and asks first when items
  have not been sent.
- **Browser notifications.** **Turn on notifications on this device** subscribes the browser (on iPhone, add the app to
  the home screen first). You then get a notification when a ticket is assigned or scheduled for you; **Send a test**
  checks it. The install creates its own notification keys on first use and keeps them encrypted in the
  database; keys that were set in `.env` before v3.17.940 are carried over by the upgrade, so subscribed browsers
  keep working. The contact address sent to the push services is under **Service Desk settings → Browser
  notifications**. Only the
  standard browser push services are contacted (`WEBPUSH_ALLOWED_HOST_SUFFIXES` adds others), with short timeouts,
  away from page loads.

## Related guides

- [Getting started](GETTING_STARTED.md)
- [Billing, prepaid hours and contracts](BILLING.md)
- [Ticket routing](TICKET_ROUTING.md)
- [Technician access](TECHNICIAN_ACCESS.md)
- [Roles and access](ROLES_AND_ACCESS.md)
