# Getting started: finding your way

A tour of the screens you use every day: the dashboard and navigation, a customer's workspace, a ticket,
and these docs. The numbers in each screenshot match the list under it. Every screenshot is a capture of
the application against a demo database; the customers and people in it are invented.

## The dashboard and navigation

<!-- guide-figure: guide-dashboard -->
![The dashboard with numbered callouts on the sidebar, Go to, the customer switcher, the Needs attention widget, Customise and the Clientst0r Docs link](images/guides/guide-dashboard.png "The dashboard, sidebar and top bar.")

1. The sidebar: Dashboard, My Work, Tickets, Customers, Assets, Projects, Schedule and Reports, then Business, Knowledge and Security. Only the current group is open; type in Jump to to filter every page you may open.
2. Go to (Ctrl+K): open any page, setting or record by name.
3. The customer switcher: the customer you are working for. Pages show that customer's records. Superusers can also choose Global View.
4. Needs attention: the tickets someone has to act on, most urgent first (critical outages and P1s before SLA breaches, customer replies and approvals). View all opens the same list in the same order.
5. Customise: move, resize, add and remove widgets. See The dashboard guide.
6. Clientst0r Docs: these guides, searchable, in the app.
<!-- /guide-figure -->

- **The dashboard** puts the client locations map, Needs attention, client health and today's schedule on one
  screen, with five key figures and the integration status strip above them. **Customise** moves, resizes,
  adds and removes widgets; the layout is saved for you, separately for Global View and the customer view.
  Everything about it, including what the map colours mean, is in [The dashboard](DASHBOARD.md).
- **Needs attention.** A compact list of the tickets someone has to act on (in Global View and for a selected
  customer): five rows by default, more when the widget is made taller. Each row shows an icon for the reason,
  the subject, the customer and the next deadline (or the age); a ticket recorded as a duplicate of another, or
  a child of the same parent ticket, is folded into one row ("+2 related"). The order follows urgency, most
  urgent first: critical outages and P1 tickets (an open site outage on the ticket, priority P1 or Critical, or
  impact Critical), breached SLAs, high-priority tickets, SLAs about to breach, tickets nobody owns, customers
  waiting (escalations, customer replies, no first response yet), approvals and held replies you can decide,
  and your own reminders that are due. A routine approval or a low-priority ticket never ranks above a critical
  outage. A ticket appears once, under its most urgent reason. Closed tickets never appear, and a ticket waiting
  on the customer or a vendor (SLA paused) appears only for something owed now, such as a customer reply or an
  open outage. Technicians see **Mine**; dispatchers and managers can switch to **Team** (themselves, their
  access groups and unassigned work) or **All** from the widget's menu. **View all** shows the number of
  tickets and opens the ticket list with exactly those tickets in the same order. On the list, ↑ and ↓ move,
  Enter opens the ticket and P opens a preview beside the dashboard; Esc closes it and you are back on the same
  row.
- **Sections.** The sidebar holds Dashboard, My Work, Tickets, Customers, Assets, Projects, Schedule and
  Reports, then, under a divider, Business, Knowledge and Security; Settings and your name and role are at
  the foot. You see only the sections and pages your role allows. Collapse the sidebar to an icon rail with
  the « button (or press [). The top bar holds search, Go to (Ctrl K), notifications, the client switcher,
  **+ New Ticket** (when you may create tickets for the selected customer) and your account menu.
- **Pages inside a section** carry their own tabs, and some have a *Configure* menu for that area's
  settings. The breadcrumb reads Section › Workspace › Page.
- **Keyboard.** Ctrl+K opens Go to; `?` lists every keyboard shortcut; `g` followed by a letter jumps to a
  section (the shortcuts list shows which).
- **Favorites and Recent** (the star and clock in the top bar) keep the pages you pin and the ones you
  opened last.
- **One dashboard for everyone.** The older Classic dashboard was retired in v3.17.885; anyone who had
  chosen it now opens this one, and old links (`?layout=classic`, the former Global View page) land here.
  To bring back its count cards, open **Customise** → **Widgets and figures** and tick the Passwords, Assets,
  Documents and Monitors figures (and add the Schedule, Upcoming tasks and Service health widgets), or ask an
  administrator to save that as your role's default.

## Searching

Type in Go to (Ctrl+K) or the search box in the top bar, or open **Search** for every match grouped by type.

- **Every word counts.** A search matches records that contain all the words you type, in any order and
  anywhere in the record: document and knowledge-base text, ticket subjects and descriptions, and asset
  names, host names, serial numbers, IP and MAC addresses, models and notes. Words also match as the start of
  a longer word (`fire` finds *firewall*). Exact names still come first: a document called exactly what you
  typed is listed before one that only mentions it.
- **Abbreviations.** Common short forms find the long ones and the other way round: `pw` finds *password* and
  *credential*, `fw` *firewall*, `dc` *domain controller*, `ad` *Active Directory*, `ap` *access point*,
  `o365` *Microsoft 365*, `mfa` *2FA* and more.
- **Ticket numbers.** `#123`, `T-123`, `ticket 123` or just `123` open ticket PSA-*year*-000123 first.
- **Customers** are found by name or by their initials (`awc` for *Acme Widget Co*).
- **Folders.** A document is found by its own name, by the name of the folder it is in, or by a folder path
  typed with slashes — `Network/Firewalls/Site A`, or just its end (`Firewalls/site a`). The last part can also
  be the document's title inside those folders (`Firewalls/runbook`). Results show the folder path.
- **What a result shows.** The matched text with your words highlighted, which field matched (for example
  *Serial: SN123*), and related records: the tickets on an asset, the documents linked to it, the assets a
  document describes, the tickets that cite it, a ticket's device and documentation, and the customer's
  Customer 360 page.
- **Only what you may open.** Results, counts, highlighted text and related records follow the same rules as
  the pages they link to: your customers, your role and access groups, the customer portal's rules for
  customer users (text in internal-only blocks never matches for them), and the vault's secrecy — search
  never shows a password or a highlighted line from a vault entry, and Go to does not search the vault at all.

## Choosing the customer you work for

Most pages show the records of one customer at a time: the one in the customer switcher. Pick another
customer there, or open **Customers → All Customers**. A new sign-in opens where you left off: the last
customer you worked in. Superusers and staff who can reach every customer can choose **Global View**
instead, which shows all customers together. A customer set as *Default organization* in My Profile always
opens first.

<!-- guide-figure: guide-client-overview -->
![A customer's workspace with numbered callouts on the customer bar, quick actions, key figures, open tickets and open invoices](images/guides/guide-client-overview.png "A customer's workspace (Customers → the customer).")

1. The customer you are viewing, with links back to all clients and to Global View.
2. Quick actions for this customer: ticket, contact, asset, project, document, quote.
3. Key figures: open tickets, SLA at risk, managed assets and more.
4. Open tickets, with SLA breaches and those at risk.
5. Open invoices and the balance owed.
<!-- /guide-figure -->

The workspace's tabs (Tickets, Assets, RMM, Contacts, Documents, Passwords, Contracts, Billing, Projects)
open the same lists filtered to this customer. More about customers, members and access is in
[Organizations & Access Control](ORGANIZATIONS.md) and [Roles and access](ROLES_AND_ACCESS.md).

## Working a ticket

<!-- guide-figure: guide-ticket -->
![A ticket with numbered callouts on the next step, the conversation, the reply composer and the devices panel](images/guides/guide-ticket.png "Working a ticket.")

1. Next step: what the ticket is waiting for (here, a reply to the customer).
2. The conversation: the request, replies, internal notes (marked STAFF ONLY) and status changes, oldest first.
3. Reply or add an internal note. Pick a canned response, attach files, copy people in (Cc).
4. Devices on this ticket, with RMM tools when an RMM is paired.
<!-- /guide-figure -->

- **Public reply or internal note.** The composer starts on *Public reply*; press `n` for an internal note,
  which the customer never sees, and `r` to switch back. The composer's label and colour always say which
  one you are writing.
- **Time.** Log time in *Time & Charges*, further down the ticket. Time marked billable or covered by an
  agreement is what [billing](BILLING.md) picks up.
- **Closing.** Steps added to the closeout checklist as *required* must be ticked before the ticket can be
  resolved or closed.
- **Alerts.** A ticket raised from a monitoring alert can open a [support workflow](SUPPORT_WORKFLOWS.md):
  evidence, likely causes, a fix and a check that it worked.

## Finding help: Clientst0r Docs

<!-- guide-figure: guide-docs-viewer -->
![Clientst0r Docs: the search box, guide categories, a screenshot count badge and the sidebar link](images/guides/guide-docs-viewer.png "Clientst0r Docs in the app.")

1. Search every guide. Results list the matching sections with your words highlighted, and open the guide at that section.
2. Guides by subject.
3. The number of screenshots in a guide.
4. Open the docs from any page, at the foot of the sidebar (also linked in the page footer).
<!-- /guide-figure -->

The guides are the Markdown files in the repository's `docs/` folder, so the copy in the app always matches
the version installed. Search matches every word you type and opens the guide at the section it found.

**Training paths** (Help → Training Paths, `/core/help/training/`) are short checklists of guide sections in a
sensible order: Your first day, Technician essentials, Service manager, Administrator and Sales for MSP staff, and
Using the support portal for customer users. The paths for your role are marked "For your role" and listed first.
Tick each section as you read it; the progress is yours alone and changes nothing else.
For a short answer about one screen, **Help** in the top bar opens the quick help topics.

## Next steps

- Administrators: [Administrator guide](ADMIN_GUIDE.md) lists where each optional feature is switched on.
- [Billing, prepaid hours and contracts](BILLING.md)
- [Backing up and restoring Clientst0r](BACKUP_AND_RESTORE.md)
- [Screenshot gallery](screenshots.md): every area of the application, in light and dark themes.
