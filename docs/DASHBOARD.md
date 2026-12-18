# The dashboard

The dashboard is the first page after sign-in: what needs attention now, where your customers' sites stand,
how healthy each customer is and what is on today's schedule. It is one page for everyone; what it shows
depends on your role, your permissions and the customer selected in the client switcher. Every figure and
widget reads the installation's own records through the same permission checks as the page it links to.
Nothing on it is sample data: information that is missing or out of date is shown as unknown or empty, never
as healthy.

The screenshots are captures of the application against a demo database; the customers and people in them
are invented.

## Global View and a customer

The dashboard has two views, chosen with the client switcher in the top bar:

- **Global View** (superusers and staff who can reach every customer): every customer you may reach together.
  The map shows every mapped site, Needs attention lists work across customers and Client health ranks the
  customers with the lowest scores first.
- **A customer**: the same page for that customer only. Client health then shows the customer's health
  dimensions instead of a ranking.

Each view keeps its own layout. Arranging the Global View dashboard never changes the customer dashboard, and
the other way round.

<!-- guide-figure: guide-dash-global -->
![The Global View dashboard in the Professional Dark theme with callouts on the client switcher set to Global View, the daily summary, the figures, the client locations map with its customer filter, Needs attention, client health and Connected services](images/guides/guide-dash-global.png "Global View: every customer you may reach.")

1. Global View is chosen in the client switcher. It keeps its own layout, apart from the customer dashboard.
2. The daily summary, written from the same counts as the figures.
3. Five figures. Each count equals the list it opens.
4. Client locations: every mapped site of every customer, with a filter by status and by customer.
5. Needs attention across customers, most urgent first.
6. Client health: the customers with the lowest scores first.
7. Connected services: one tile per configured connection, problems first (the header strip is hidden while this widget is shown).
<!-- /guide-figure -->

## The layout

From the top:

- **Header.** The page title, the customer you are working for (the button opens the client switcher), a
  short daily summary and, on the right, **Refresh**, **Customise** and **+ New Ticket**. The summary is
  written from the same counts the figures use: a greeting, then critical and high tickets, breached SLAs,
  sites with an outage and approvals waiting for you, with nothing invented and nothing left out.
- **Integration status strip.** One small indicator per configured connection (see below). It is hidden while
  the Connected services widget is on the dashboard.
- **Figures.** Five key figures by default: open tickets, unassigned, critical or high, SLA breached and
  monitors down. Each number equals the length of the list it opens: select a figure and the list shows
  exactly those records. More figures can be shown in Customise (SLA at risk, active clients, pending
  approvals, assigned to me, due today, RMM alerts and, for a customer, counts such as assets, documents,
  passwords and monitors, plus sales, contract and billing figures where your role has them) and the order
  is yours.
- **Widgets.** A 24-column grid. The recommended layout puts **Client locations** and **Needs attention**
  side by side on the first row and **Client health**, **Today's schedule** and **Connected services** below
(Connected services takes its third of the row only when at least one integration is configured; otherwise
client health and the schedule share the row),
  fitting a 1920 x 1080, 1600 x 900 or 1366 x 768 window without scrolling.

Every staff role starts on the same recommended layout. Panels that some roles used to get by default (my
ticket queue, technician workload, team utilization and my time this week) are in the widget library under
**Add widget**, so anyone can add them. An administrator can still save a different default for a role (see
Customising below).

When a widget is not available to you (its module is switched off, or your role cannot open what it shows) it
is not drawn, and its space goes to the next widget instead of staying empty.

<!-- guide-figure: guide-dash-customer -->
![The dashboard for Northwind Logistics in light theme with callouts on the header actions, the figures, the map legend, client health and today's schedule](images/guides/guide-dash-customer.png "The dashboard for one customer.")

1. Refresh every widget, and Customise the layout. + New Ticket opens a ticket for this customer.
2. The figures for this customer.
3. The map legend: critical, warning, healthy and unknown or not monitored, with the number of sites in each and the sources the status was read from.
4. Client health: inside a customer, the customer's health dimensions.
5. Today's schedule: appointments, visits, maintenance and scheduled tasks in your time zone; Mine or Everyone.
<!-- /guide-figure -->

### Needs attention

A compact list of the tickets someone has to act on, most urgent first: critical outages and P1 tickets,
breached SLAs, high-priority tickets, SLAs about to breach, tickets nobody owns, customers waiting, approvals
and held replies you can decide, and your own reminders that are due. Related tickets (duplicates, children of
the same parent) fold into one row. **View all** shows how many tickets there are and opens the ticket list
with exactly those tickets in the same order. The widget's menu switches between **Mine**, **Team** and
**All** where your role allows it; the choice is remembered. More detail is in
[Getting started](GETTING_STARTED.md#the-dashboard-and-navigation).

### Client locations map

Every customer site that has coordinates, coloured by its current status:

| Colour | Status | What it means |
|---|---|---|
| Red | Critical | An active outage at the site: a monitored WAN link down, an open site outage, a critical RMM or backup alert on a device placed at the site, a P1 or critical ticket about the site, or every monitored device at the site offline. |
| Amber | Warning | Something needs attention: a WAN link under maintenance or whose last check failed, an offline server or network device, an RMM warning, an open backup alert, a high-priority ticket about the site. |
| Green | Healthy | No problem above **and** current monitoring data: a WAN link checked recently, or RMM devices at the site that reported recently. |
| Grey | Unknown or not monitored | No problem above, but nothing monitors the site, or what does has not reported recently. |

**Why unknown is grey and not green.** A site with no monitoring, or whose last data is stale, has not been
shown to be working; it has only not been shown to be broken. Painting it green would say something the
installation does not know. Connect a WAN check or an RMM to the site and it turns green once current data
arrives. A customer's overall health score is not used for the map: it is not site availability.

- **Filters**: all sites, critical, warning, healthy, unknown, sites with open tickets, or sites with an
  onsite visit in the next seven days. In Global View a second list narrows the map to one customer.
- **Hover** a marker for the site name and status; **select** it for a popup with the reasons, open and urgent
  tickets, devices and offline devices, the next visit, the last update, and links you may follow: Client
  360, the site and its assets, the site sheet, monitoring, the site's tickets, **New ticket** and directions
  (OpenStreetMap, in a new tab).
- Nearby markers cluster; the cluster takes the colour of its worst site. **Fit** shows every site, **Reset**
  forgets the saved view, and **Full screen** fills the window. The position you leave the map at is saved for
  you, separately for each view.
- The count above the map says how many sites are mapped, and a link lists the sites **without
  coordinates** so they can be completed. The legend names the sources the status was read from.
- The map tiles come from OpenStreetMap and are darkened in the dark themes. If tiles cannot be loaded the
  sites are still drawn and a notice says so.

<!-- guide-figure: guide-dash-map -->
![The client locations widget with a popup open on a critical site: callouts on the status filter, the site count, the map controls, the popup's reason and actions, and the legend](images/guides/guide-dash-map.png "A site's popup on the client locations map.")

1. Show all sites, one status, sites with open tickets or with an onsite visit in the next seven days.
2. Fit every site, reset the saved view, full screen.
3. The site's status and why: here a WAN link is down. Counts, the last update and links to Client 360, the site, its tickets, a new ticket and directions.
4. Grey means unknown or not monitored: nothing current says the site is working, so it is never shown green.
<!-- /guide-figure -->

### Client health and Today's schedule

**Client health** lists the customers with the lowest health scores first, from the stored health snapshots
(the same scores as Business → Customer Health). Unknown and stale scores are marked as such. Inside a
customer it shows that customer's health dimensions. **Today's schedule** lists today's ticket appointments,
onsite visits, maintenance windows and scheduled tasks in your time zone, with ticket deadlines marked apart
and cancelled items left out; switch between **Mine** and **Everyone** in the widget menu.
Customer users see only appointments and onsite visits on the tickets the portal lets them see and the
planned maintenance on their status page, never technician names, internal tasks or SLA deadlines (the same
card is on the portal home; see [Customer portal](CUSTOMER_PORTAL.md#the-home-page-my-tickets)).

### Connected services and the integration status strip

The **integration status strip** in the header shows one indicator per configured connection (RMM, PSA,
backup, e-mail intake, Microsoft 365, connected applications and the other integrations), problems first,
with **+N** when there are more than fit:

- green: the last sync succeeded within the connection's expected interval;
- amber: the last sync was partial, or it is older than expected (stale);
- red: the latest attempt failed;
- grey: never synced or not used yet;
- spinning: a retry is running now.

A past successful sync is worded "Last sync succeeded …", never "connected". Hover an indicator for the last
success, the last attempt and the latest error; its status dot opens a popover with **Retry sync** and the
connection's **Settings** when you may change them. The summary at the start of the strip ("5 integrations ·
1 failing") lists every connection, and its options let you show icons only, show problems only, or hide the
strip; these preferences are yours alone. A
connection that is switched off is not shown, and with nothing configured the strip is not drawn at all, so a
standalone installation with no integrations shows no empty space. The strip reads integration health as it
is stored; the dashboard never contacts a provider while it loads or refreshes.

**Management portal links.** An indicator's name opens the connection's management portal in a new tab: the
provider's console by default, or the HTTPS address an administrator set on the connection
(Administration → Integrations, the connection's **Management portal URL**). Without a portal it opens the
integration's page in Clientst0r.

The **Connected services** widget (roadmap 152.17) shows the same stored health as tiles on the grid, problems
first: each connection's icon, name, status (with a clock when the data is stale), last successful sync and
the number of records that failed in the last attempt. The colours are the strip's, plus blue while a retry
runs and grey **Off** for a connection that is switched off. A tile opens the management portal (or the
integration's page), its tooltip gives the last attempt and latest error, and **Retry sync** is offered to
people who may run it. Tiles that do not fit the cell are counted in **+N more**, and **View all** opens the
integration health page. When the widget is on the dashboard the header strip is hidden, so the information is
not shown twice.

<!-- guide-figure: guide-dash-services -->
![The Connected services widget in Global View with callouts on the summary line, View all, a failing connection's tile and its retry button](images/guides/guide-dash-services.png "Connected services.")

1. How many connections, and how many are failing, warning or switched off.
2. +N more counts the tiles that do not fit; View all opens the integration health page.
3. Problems first. A tile opens the management portal (or the integration's page); hover for the last attempt and the latest error.
4. Retry sync, for people who may run it.
<!-- /guide-figure -->

## Customising the dashboard

Select **Customise** in the header. The widgets get a grip and a resize corner, and an edit bar appears:

- **Move** a widget by dragging its grip; **resize** it from its corner. Widgets do not overlap; **Compact**
  closes the gaps by moving widgets up.
- **Keyboard**: focus a widget's grip; the arrow keys move it and Shift + arrow keys resize it. Each widget's
  menu also has move, narrower, wider, shorter and taller buttons, and **Remove from dashboard**.
- **Widgets and figures** opens the Customise drawer: add a widget from the library (only the widgets you have
  access to are listed), show, hide and reorder the figures, choose the quick actions row, pick a density
  (compact or comfortable) and **Apply recommended layout**.
- **Save** keeps the layout; **Cancel** puts back what was there; **Reset to recommended** starts from the
  recommended layout.

Your layout is saved on the server for your account, separately for Global View and for the customer
dashboard, so it follows you to another browser. Administrators can save the layout on screen as the default
for a role (**Save as role default** in the drawer); people in that role who have not arranged their own get
it, and every widget still checks the viewer's own permissions. **Apply recommended layout** forgets your own
layout for the view and returns to the recommended one (or your role's default).

If you had arranged the dashboard before the 2026-12 redesign, your layout was carried over to the new grid
and a notice offers **Apply recommended layout** or **Keep my layout**. Your old layout is not changed until
you save.

<!-- guide-figure: guide-dash-edit -->
![The dashboard in edit mode with the Widgets and figures drawer open: callouts on the edit bar, a widget's drag grip and the drawer's widget list](images/guides/guide-dash-edit.png "Customising the dashboard.")

1. The edit bar: how to move and resize, Widgets and figures, Compact, Reset to recommended, Cancel and Save.
2. Drag a widget by its grip, or focus the grip and use the arrow keys (Shift + arrows resize).
3. Add a widget: only the widgets you have access to are listed. Further down: the figures, the quick actions row, density and Apply recommended layout.
<!-- /guide-figure -->

### The widget library

Besides the widgets above, the library offers: my tickets, ticket queue and unassigned tickets, ticket trends,
ticket activity and status, workload, SLA overview and SLA performance, monitoring health and monitors, RMM
alerts, backup health, security alerts, expirations, approvals, recent customers, tasks, quick actions, system
status and, for a selected customer, contracts, billing, quotes and CRM widgets. Each one is permission-gated
on the server: a widget you cannot use is not offered.

Each widget's menu (the **⋯** button) has **Refresh**, **Full screen** where it makes sense, and the widget's
own options, such as how many rows it lists or whose work it shows.

## Refresh

The dashboard keeps itself current without reloading the page:

- each widget refreshes on its own interval (one to five minutes, by widget), and the figures and daily
  summary every minute;
- refresh pauses while the browser tab is hidden, while you are customising and while a widget menu is open;
- only one request per widget runs at a time; when a widget's options or size change while it is loading, the
  out-of-date request is cancelled and its answer never shown;
- a widget, the figures row or a figure whose content has not changed is left as it is (no redraw, scroll and
  focus kept), and a figure loaded on its own keeps its last value while its new one loads;
- if a refresh fails, the widget keeps what it showed and says since when it has not been updated, instead of
  going blank;
- the map keeps its position and the layout never moves during a refresh.

**Refresh** in the header updates every widget at once; **Refresh** in a widget's menu updates that widget.

## Performance

The dashboard page renders only the widgets on the grid; the widgets you can add are fetched when you start
customising. Each widget body, the figures, the integration strip and the map data are separate requests that read
stored data only: no dashboard request contacts an RMM, PSA or other provider. The map downloads its data again
only when something on it changed (otherwise the server answers "not modified"), and builds a site's tooltip and
popup when you open them.

Measured on 2026-12-16 with `scripts/bench/` (an isolated generated database per size, SQLite, one process, the
Django test client; warm medians, single machine shared with other work, so times vary by about ±30 %):

| Clients (sites on the map) | Page, superuser Global View | Page, technician scoped to 10 % | Client health widget, Global View | Map data, Global View |
|---|---|---|---|---|
| 100 (135) | 360 → 149 ms, 13 queries | 191 → 157 ms, 35 → 26 queries | 83 → 34 ms, 5.5 → 0.5 MB peak | 154 → 131 ms, 165 → 80 KB |
| 1,000 (1,330) | 198 → 205 ms, 13 queries | 713 → 223 ms, 125 → 26 queries | 946 → 210 ms, 54.6 → 5.0 MB | 1,333 → 781 ms, 1.63 → 0.79 MB |
| 10,000 (5,000 shown) | 1,342 → 733 ms, 13 queries | 8,853 → 730 ms, 1,030 → 30 queries | 16,468 → 2,119 ms, 548 → 51 MB | 7,303 → 4,834 ms, 6.2 → 3.0 MB |

Budgets (from these measurements):

- **Query counts** do not grow with the number of customers, sites or a technician's client scope, for the page,
  every widget, the figures, the widget templates and the map data. `core/tests/test_dashboard_perf.py` enforces
  this without timing assumptions; a change that adds a query per customer fails it.
- **Map data** stays under 900 bytes per site (tested) and a refresh with nothing changed sends no body.
- **Server time** (warm, up to 1,000 customers): page under 300 ms, each widget under 500 ms, map data under
  1 s. These are reference figures for `scripts/bench/dashboard_bench.py`, not automated tests. At 10,000
  customers the page, the map data and the client health widget are above them (roadmap 152.78 and 152.79).

Measured again on 2026-12-18 at 10,000 customers (same dataset, 5 warm runs, medians, previous release run just
before; register and method in [optimization/DASHBOARD.md](optimization/DASHBOARD.md)): the page 1,043 → 194 ms
(superuser, Global View), the integration strip refresh 577 → 32 ms, map data 4,871 → 2,334 ms (superuser) and
3,704 → 757 ms (technician), client health 2,660 → 941 ms, Today's schedule for a technician reaching every
customer 1,140 → 131 ms. Needs attention (0.4–0.8 s) is unchanged; map data and client health are still near or
above 1 s at this size.
- **Script transfer**: the page loads about 192 KB of scripts (gzip); the map's Leaflet and clustering scripts
  (about 51 KB gzip) load only with the map widget.

To measure an installation-sized dataset without touching real data:

```
python scripts/bench/dashboard_dataset.py /var/tmp/clientst0r-bench/c1000/demo.sqlite3 --clients 1000
python scripts/bench/dashboard_bench.py /var/tmp/clientst0r-bench/c1000/demo.sqlite3 --json after.json
python scripts/bench/dashboard_compare.py before.json after.json
```

Snapshots stored before this release are read the slower way until the next daily health computation; `python
manage.py compute_health_scores --fill-variants` adds the stored figures to them right away.

## On tablets and phones

- From 1024 pixels wide the dashboard uses the 24-column grid.
- On tablets the widgets flow in two columns in reading order; on phones they stack in one column, the figures
  wrap two to a row and the sidebar becomes a drawer opened from the menu button.
- Layout changes are saved only from the 24-column grid, so rearranging on a phone never overwrites your
  desktop layout.

<!-- guide-figure: guide-dash-phone -->
![The dashboard at phone width in the Professional Dark theme: the menu button, the title and customer, the summary and the figures two to a row](images/guides/guide-dash-phone.png "The dashboard on a phone.")

1. The menu button opens the sidebar as a drawer.
2. Figures wrap two to a row; widgets follow in one column.
<!-- /guide-figure -->

## Related

- [Getting started](GETTING_STARTED.md): the sidebar, the top bar, searching and the client switcher.
- [Customer Health](CLIENT_HEALTH.md): how the health scores are calculated.
- [Integration setup guide](INTEGRATION_SETUP_GUIDE.md): connections and their health.
- [Roles and access](ROLES_AND_ACCESS.md): role dashboards and what each role may see.
