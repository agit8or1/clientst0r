# Cryptographic Security (beta)

**This module is a beta**, first released in v3.17.938, and it is off by default. Parts of it may still change. Test it with
one customer first, and check its results before you act on them. It has been tested with invented data only. Drafts with AI,
e-mails and the check of official pages have never been tried with a real AI provider, mail server or official page.

Shows where cryptography is used at each customer and compares it with published transition dates, including the move
to post-quantum cryptography. This guide covers the parts that exist today. The
[roadmap](ROADMAP.md#phase-158) lists what is still planned.

The module works from records you authorize. It scans nothing, attacks nothing and stores no keys or passwords.

<!-- guide-figure: guide-crypto-customer -->
![A customer's Cryptographic Security page with numbered callouts on the switch for this customer, the current authorizations and records, and the results compared with the NIST transition dates](images/guides/guide-crypto-customer.png "Security → Cryptographic Security → a customer.")

1. Switch the module on or off for this customer. Stored records are kept.
2. Current authorizations and records. Without an approved authorization nothing is collected.
3. Results against the published dates. Unknown is shown separately and never counts as meeting the policy.
<!-- /guide-figure -->

## Turning it on

The module is **off by default**.

1. A superuser switches on *Cryptographic Security* in **Administration → Modules → Optional Modules**.
2. In **Administration → Modules → Cryptographic Security**, switch on *Inventory collection*.
3. Open **Security → Cryptographic Security**, choose a customer and switch the module on for that customer.
4. Create a **collection authorization** for the customer.

Switching the module off hides it, stops it and keeps every record.

## Collection authorizations

Evidence is accepted only while an approved authorization covers the customer, the source, the kind of record and the
asset. The page shows exactly which assets are covered before you approve it with your password.

- An asset under *Never these assets* stays out, even if another authorization includes it.
- Assets added later are covered only if you ticked *Every managed asset*.
- Revoking works at once, also for an import that is running.
- With *A second person approves* switched on, you can't approve your own request.

## Findings

<!-- guide-figure: guide-crypto-findings -->
![A customer's cryptographic findings with numbered callouts on Assess now, the filters and the findings table](images/guides/guide-crypto-findings.png "Security → Cryptographic Security → a customer → Findings.")

1. Assess now compares every current record with the policy.
2. Filter by class or state, or search for a rule or an algorithm.
3. One finding per cause, with its class, state, affected records, and the date the policy changes.
<!-- /guide-figure -->

**Assess now** compares every current record with the policy and creates one finding per cause. The assets it affects are
listed inside the finding.

| Class | Meaning |
|---|---|
| Critical | The policy does not allow it today, and it protects something important or exposed |
| High | Replace it ahead of normal planning |
| Medium | Being phased out. Schedule the replacement |
| Low | Fine today. Include the replacement in future planning |
| Unknown | Not enough current information to judge |

The policy sets the class. **Business facts**, such as how exposed or important an asset is, can raise it, never lower
it. The class is not the probability of an attack.

A finding becomes *Resolved* only when current evidence shows that the algorithm is off or meets the policy. Closing a
ticket or letting evidence expire does not resolve it.

### Exceptions

An exception accepts a finding until an end date. Someone other than the requester approves it with their password. The
finding and its class stay visible and are counted separately as accepted. On the end date the finding goes back to
review.

## Emergency stop

**Stop now** on the settings page works for every customer at once. Lifting the stop needs your password.

| State | What |
|---|---|
| Stopped | Collecting and importing evidence, also through the API and from connected applications. Assessments, also by hand. Planned reports, automatic tickets, new alerts, the check of official pages and deleting expired records. Drafts written with AI |
| Waiting | E-mails and push messages of this module. After the stop they go out within a few minutes, if there is still a reason for them and the person may still see it |
| Not stopped | Reading stored records. Reports, exports, plans, tickets, projects, quotes and questions that someone makes by hand. What customers see in the portal. The end dates of exceptions |

A message that is being sent at the moment of the stop can still arrive. Other parts of Clientst0r, such as ticket e-mails,
go on. No data is deleted.

## Reading the inventory

Each line is one use of an algorithm, with the source, the date and the confidence of the evidence.

| Result | Meaning |
|---|---|
| Not allowed | The policy does not allow it for new use |
| Being phased out | Still allowed, with a known end date where the source gives one |
| Meets the policy | A rule names it as acceptable, and current evidence shows it in use |
| Unknown | Not recognized, no rule, no key size, evidence too old, or sources disagree |
| Not in use | The latest evidence says it is switched off or removed |

*Unknown* never counts as meeting the policy. A phased-out algorithm does not mean that a system was compromised.

The comparison uses the policy chosen for the customer. Without a choice that is the
[NIST transition dates of 2026-12-30](https://csrc.nist.gov/projects/crypto-transitions/timelines). They bind US federal
use. For everyone else they are a recommendation.

## Who can do what

Roles are described in [Roles and access](ROLES_AND_ACCESS.md). No built-in role may delete assessment data. Customers
see nothing of this module until you switch on *Customer portal visibility*.

## Importing and exporting

**Import** on a customer's page reads CSV, Excel, JSON and CycloneDX files. You see what a file contains, and what is
left out and why, before anything is stored.

- Assets are matched by exact name. A name that matches none or several assets is reported, never guessed.
- A file with a private key, or with a column for passwords or keys, is refused as a whole.
- Files with more than 200 records are imported in the background within a few minutes.
- The uploaded file is stored encrypted and deleted once you import or discard it.

**Export** on the inventory page gives a CSV file or a CycloneDX 1.6 file. Every export is recorded in the audit log.

## Post-quantum readiness

<!-- guide-figure: guide-crypto-readiness -->
![A customer's post-quantum readiness with numbered callouts on the figures and the list of places](images/guides/guide-crypto-readiness.png "Security → Cryptographic Security → a customer → Post-quantum readiness.")

1. Places that can do post-quantum, where it is switched on, and where its use was seen.
2. Every place with its state. Support by a vendor never counts as use.
<!-- /guide-figure -->

**Readiness** on a customer's page answers six separate questions, each with its own total: how many assets have current
evidence, how many records meet the policy, and at how many places post-quantum or hybrid cryptography is possible,
switched on, or seen in use, and how many are left to migrate. A place is one service on one asset.

The figures are not combined into one score. Being able to do something is not the same as using it, and expired or
conflicting evidence counts as unknown. A place where the old algorithm is still offered next to the new one stays on the
list of places to migrate.

With *Scheduled assessments* switched on, every customer is assessed once a day.

## On the customer and asset pages

A customer's page has a **Cryptographic Security** tab with open findings, readiness, the next policy dates, exceptions
and recent changes. An asset's page lists its cryptographic records. Open a record to see its whole evidence history,
which is kept when the asset is removed.

## Policies and their versions

**Settings → Cryptographic policies** shows every policy, its version, its sources and when they were last checked. A new
version that comes with an update waits for review. Its page shows how many customers, assets and records would get
another result. Approving it, or bringing an earlier version back, needs the *approve standards* permission and your
password. Stored records are then judged again; nothing is collected for it.

You can import your own policy, such as a contract requirement, and choose a policy per customer. An imported policy can't
use the name of an official one or call itself a government requirement. A result under a policy is not a statement about
what the law requires.

Four official policies come with Clientst0r. Each names the publications it was made from and only judges what they name:

| Policy | Made from | Worth knowing |
|---|---|---|
| NIST | NIST transition dates of 30 December 2026 | Binding for US federal use, a recommendation for others |
| US joint statement | Statement of 30 December 2026 | An order of urgency without dates |
| BSI (Germany) | TR-02102-1, version 2026-01, and the notes on the BSI page | Asks for RSA of 3000 bits and curves of 384 bits |
| NCSC (United Kingdom) | Timelines, TLS, IPsec and preparation guidance | Still recommends P-256 today, with the move done by 2035 |

With *Standards updates* switched on, the official pages are read once a week and compared with the last visit. Only pages
that came with the release are read, and nothing about your installation is sent. A changed page is marked until someone
has read it. No policy changes by itself. Some sites refuse automatic visits; the page then says that it could not be read.

## Sites

**Sites** on a customer's page switches the module off at a single site. Nothing is collected about the assets of that site
any more; stored records are kept.

## Changing many findings

Choose findings in the list, set a state, a person or both, and select **Change**. Either all chosen findings change or none
does. A finding with an exception in force can't be changed this way, and approving needs its own permission.

## History and comparison

Every assessment keeps a snapshot: the figures, the results per record and the policy version they were judged by. Open
**History** on a customer's page, choose two assessments and select **Compare** to see what is new, what changed and what
is gone. If the policy changed in between, the page says so, because a result can then differ without any change on the
asset.

## Vendor readiness

**Vendors** on the start page lists products and what their vendors have published about post-quantum support. The list
starts empty: add the products your customers use. A statement needs a source and the date you checked it, and is marked
for another check after half a year. *Announced* and *Preview only* never count as available.

A product's page shows where it is used and a list of questions for the vendor. Copy the text and send it yourself;
Clientst0r never contacts a vendor.

## Plans, tickets, projects and quotes

<!-- guide-figure: guide-crypto-plan -->
![A migration plan with numbered callouts on the approaches side by side and the first period of work](images/guides/guide-crypto-plan.png "Security → Cryptographic Security → a customer → Plans → a plan.")

1. The approaches side by side: hours, costs, missed dates and budget.
2. The work by period for the chosen approach. Work without an estimate stays marked as unknown.
<!-- /guide-figure -->

Open a finding and select **Estimate** to record hours, costs, downtime and what has to be done first. Leave what you
don't know empty: plans show it as unknown, never as zero.

Under **Plans**, create a plan and compare seven approaches side by side, for example highest risk first or together with
hardware replacement. Three rules apply to all of them, whatever the budget: what the policy does not allow today is
immediate, nothing is planned after its policy date, and what must be done first comes first. Approving a plan needs its
own permission and your password, and keeps the plan as it was. From an approved plan you can create a project and a
draft quote. Work without a price is named in the quote and not priced. Nothing is sent to the customer.

You can also create one ticket for one or several findings, or let the module open one ticket per assessment for new
findings (*Settings*). Closing a ticket does not resolve a finding. It moves to *Pending verification*, and the next
current evidence decides.

## Reports

<!-- guide-figure: guide-crypto-reports -->
![A customer's report center with numbered callouts on the reports made before and on making a new one](images/guides/guide-crypto-reports.png "Security → Cryptographic Security → a customer → Reports.")

1. Reports that were made, for your team or for the customer.
2. The available reports by subject. A customer sees a report only after someone publishes it.
<!-- /guide-figure -->

Switch on *Reports* in the settings, then open **Reports** on a customer's page, or on the start page for reports across
customers. The catalog has 130 reports in eight groups. One of them, CNSA guidance, isn't available, because its dates
could not be checked against the publication.

A report is stored as it was made, with a checksum. You can download it as PDF, Excel, CSV or JSON, and the bill of
materials also as CycloneDX. Opening a report needs the permissions its data needs, for example costs. The period applies
to events; the inventory is always as of the day the report is made.

- **Build your own** puts a report together from the same tables, with your own text.
- A report made *for the customer* leaves out internal notes and names. The customer sees it only after someone with the
  publish permission has published it.
- **Schedules** make a report every day, week, month, quarter or year, with the permissions of the schedule's owner,
  checked again each time.

## What the customer sees

Switch on *Customer portal visibility*. People at the customer who hold *View executive summary* then get the page
**Encryption** in the portal. It shows totals and progress by month, and the reports you published. It never shows assets,
findings or internal notes.

With **Questions** on the customer's page you can ask the customer to accept a risk, review an approved migration plan,
confirm a fact, answer a question or review completed work. The customer reads exactly the text you wrote. An
administrator of the customer answers with their full name; the text, the answer and the time are kept.

An answer changes nothing by itself. If you asked the customer about an exception, though, it can't be approved until the
customer has agreed. Prices of a plan are shown only if you choose so, and hours and your hourly rate never.

## Alerts

Switch on *Notifications*. The page **Alerts** then lists what needs attention: new serious findings, policy dates that come
near or have passed, exceptions and authorizations that end, expired evidence, failed imports, vendor news, late plans,
exceeded budgets, answers of a customer and more. Conditions are checked about once an hour. An alert ends by itself when
its reason is gone.

Nobody receives messages until they choose **Receive alerts**: at once, once a day or every Monday, for one customer or for
all they may see. A message is sent only when there is something new, and what the person may see is checked again when it
is sent. In the settings you can set quiet hours and pass urgent alerts nobody has seen on to one more person. On a
customer's page you can pause messages, for example during maintenance.

Website monitoring already reports certificates that end soon, so they are not repeated here. An alert also
tells you when a connected application reports a problem with collecting.

## API

Other tools can read the results and hand in inventory records: see [the API page](CRYPTO_SECURITY_API.md).

## Keeping and deleting data

Nothing is deleted until an administrator switches it on under **Settings → Keeping data**. The page shows first what would be
deleted. Each authorization sets how long its evidence is kept; assessments, settled findings, reports and import entries
have their own periods. Evidence that counts now and everything an open finding rests on always stay, and so does the audit
log.

**Stored data** on a customer's page shows what the module keeps about that customer. There you can place a customer on hold,
so nothing of it is deleted, or delete everything after switching the module off for the customer. Copies in older backups
stay until those backups expire.

**Settings → Health** shows whether the background work runs, what waits, what failed and how old the evidence is. The
download for support holds no names of customers, people or devices.

## Guided setup

**Setup and guides** on a customer's page lists every step with its current state and the next thing to do. The state is read
from the settings and records themselves, so you can stop at any time and a colleague can go on. Below it are short guides
for common tasks, each with a link to the page where it starts.

## Texts written with AI (OPTIONAL AI)

Off by default, and everything else works without it. It needs AI switched on for the installation, the module's own AI switch
and an AI policy for the customer, which also names the provider; a local one works too.

**Write with AI** on a finding or a plan, and **Texts written with AI** on the customer's page, make drafts: explanations, texts
for the customer or for management, checklists, ticket and project descriptions, questions for a vendor and more. You first see
exactly what will be sent. The names of the customer, its people, devices and sites aren't added; look for names in imported
text yourself. Prices are only included for people who may see costs.

An answer with figures that aren't in those facts is refused. That check can't judge whether the words are right, so read the
draft against the facts before you approve it. An approved text is something to copy: it changes no finding, plan or setting,
and it is never sent to anyone.

## Evidence from records Clientst0r already has

An approved authorization for the source **Records in Clientst0r**, **Device management** or **RMM integration** collects by
itself at the interval it names, or with **Collect now** on its page. Nothing is contacted for it. It reads:

| Source | What it becomes |
| --- | --- |
| Website monitor | Key type, issuer's signature and cipher of the last successful check, as observed evidence |
| Documented VPNs | A statement. WireGuard has fixed algorithms; for other protocols the algorithm is "Not recorded" |
| Backup plans | A statement whether backups are encrypted |
| Device management | Whether device storage is encrypted, and what the system can do |
| RMM | What the operating system, OpenSSL and OpenSSH can do |

"Not recorded" counts as unknown, never as compliant. "Can do" never counts as "is in use". When a record says something else
than before, the old use ends; when a record disappears, nothing is concluded and the evidence gets old.

The readiness page lists which systems are known to be capable, with the vendor's page for each. Systems that aren't listed
weren't checked.

## Tell people about a report

On a report's page you can send a short message to colleagues who may read it. The message holds a link and no figures;
the report opens after signing in, with the permissions the reader has at that moment. A schedule can do the same for
every new report. Only staff can get
one, and portal users of the customer once the report is published for them.

## What was measured

Measured on 2026-12-31 with invented data on SQLite, on a machine with 40 cores, one process: 1,003 customers with the
module on, one of them with 5,000 records, 8,012 findings.

| What | Result |
|---|---|
| Storing new records | about 300 a second |
| Assessing 5,000 records | about 4 seconds |
| Assessing a customer with 20 records | about 0.06 seconds |
| Pages of the module | 0.3 to 1.1 seconds |
| A report about one customer with 5,000 records | about 3 seconds |
| A report about 1,000 customers | about 12 seconds |

Nothing larger was measured, and other machines and databases give other times. The dashboard lists the 100 customers with
the most serious open findings; a report table holds 5,000 rows at most and says so when it was cut.

## Words used here

| Word | Meaning |
|---|---|
| Encryption | Makes data unreadable without a key. *Symmetric* encryption (AES) uses one shared key and is fast |
| Public-key cryptography | A pair of keys: one to give away, one to keep secret (RSA, elliptic curves). Quantum computers threaten this kind |
| Key establishment | How two sides agree on a shared key without sending it, at the start of a VPN or a TLS connection |
| Digital signature | Shows who made something and that nobody changed it |
| Certificate | Names the owner of a public key and is signed by an authority. It expires |
| Authentication | Checking who someone is. It can use signatures, passwords or a second factor |
| Hashing | A fingerprint of data. It can't be turned back, and it is not encryption |
| Password hashing | A slow hash made for storing passwords, such as Argon2 |
| Post-quantum cryptography | Public-key methods meant to withstand quantum computers: ML-KEM for keys, ML-DSA and SLH-DSA for signatures |
| Hybrid | A classic and a post-quantum method together. The connection stays safe as long as one of them holds |
| Supported, configured, observed | It *can* do it, it is *set up* to do it, it was *seen* doing it. Only the last shows use |
| Being phased out | Still allowed by the policy, with an end date. It does not mean that it was broken |
| Compromised | Someone got in or got the key. This module can't tell you that |

## Connected applications

*Integration pending: no application supports this yet, and Clientst0r does not offer it to any.*

The Clientst0r side of the contract `crypto-inventory`, version 1, is ready. An application that is connected through
Agit8or Connect and manages a customer's devices could then report how they encrypt. **Connected applications** on a
customer's page lists the applications of that customer, what they last reported, and lets you pause each one.

| Who | Decides about |
|---|---|
| The connected application | The evidence of the devices it manages, and whether and how it changes them |
| Clientst0r | Customers, policies, findings and their state, exceptions and reports |

- The customer follows from the connection, never from the message. A device counts only after an administrator linked it.
- A current authorization with the source *Agit8or Connect* has to cover each record at the moment it arrives.
- Old, repeated and contradicting messages change nothing. A record that disappeared becomes unknown, not solved.
- A request to plan a change holds no command. "Done" is noted; the finding closes only when evidence shows it.
- Pausing here, revoking the authorization or a stop from the other side takes effect at once.

The messages are described in `crypto_security/contracts/crypto_inventory_1.json`.

## Dashboard

<!-- guide-figure: guide-crypto-dashboard -->
![The Cryptographic Security dashboard for all customers with numbered callouts on the filters, the totals, the trend and the customers side by side](images/guides/guide-crypto-dashboard.png "Security → Cryptographic Security → Dashboard.")

1. Narrow everything on the page to a customer, a class, a date or a kind of system.
2. Totals of the stored assessments. Capability, switched on and seen in use are counted apart.
3. Changes by month. The same figures are in a table below it.
4. Customers side by side, the most serious first. A customer without a result shows Unknown, not 0.
<!-- /guide-figure -->

**Dashboard** on the module's page shows every customer you may see; **Dashboard** on a customer's page shows that one. It
counts findings by class, policy date, state, purpose and kind of system, the most used algorithms, the age of the evidence and
website certificates, and draws the last 12 months. A figure about findings opens exactly the findings it counts. A customer
that was never assessed shows "Unknown", not zero.

Filters narrow the page; a set of filters can be saved under a name. Totals and trends belong to whole assessments, so they
are left out while a filter other than the customer is set. Costs show only when you may see them at every customer on the page.
