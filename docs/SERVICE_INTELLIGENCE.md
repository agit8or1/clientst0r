# Clientst0r Service Intelligence

*Smarter tickets. Better communication. Consistent results.*

Service Intelligence helps technicians write clear replies, work through a ticket the same way every time and close
it completely. It is not a separate module with its own menus: it has one settings page, one icon (a compass) and one
panel on the ticket, and its parts sit in the screens you already use — the reply box, the ticket checklist, the
dispatch board and the close-out. Every screenshot is a capture of the application against a demo database; the
customers and people in it are invented.

It has six capabilities:

| Capability | What it does today | Needs AI? |
|---|---|---|
| **Communication Intelligence** | Reply rules on technicians' public replies, held replies, customer and contact communication preferences, response review with built-in checks; AI review and rewrites | No (AI review and rewrites: **OPTIONAL AI**) |
| **Workflow Intelligence** | Ticket checklists with dependencies, approvals, evidence, subtasks and IF/THEN branches; versioned checklist templates recommended by ticket classification; process-flow view; checklist endpoints in the mobile API; proposed workflows | No (proposed workflows: **OPTIONAL AI**) |
| **Field Service Intelligence** | Onsite visit preparation from a dispatch appointment, and a phone-first visit sheet that works offline | No |
| **Quality Intelligence** | Closure requirements checked on every close, with an audited override; closure review | No (AI closure review: **OPTIONAL AI**) |
| **Resolution Intelligence** | Suggested solutions and internal notes on a ticket; knowledge reuse (template success rates, improvement, duplicate and recurring-issue suggestions) | Suggestions and notes: **OPTIONAL AI**; knowledge reuse: no (AI KB suggestions: **OPTIONAL AI**) |
| **Service Insights** | Communication quality reporting: recurring concerns, scores, triggered rules, customer trends, coaching opportunities | No (AI coaching summary: **OPTIONAL AI**) |

Everything that is not AI works with AI switched off for the whole installation. Every AI part is **OPTIONAL AI**:
it runs only while AI is on for the installation (`psa_ai_enabled`, **Administration → General → Service Desk**)
**and** its own Service Intelligence switch is on, both off by default. No part of Service Intelligence — AI or not —
ever sends a message to a customer on its own or runs a command on a device.

With nothing configured, nothing changes: no reply rule, no closure requirement and no approved template exists on a
new installation, so replying, checklists and closing behave as before until an administrator sets them up.

**The Service Intelligence page** (**Service desk → Service Management → Service Intelligence**,
`/service-intelligence/`) describes each capability, shows which OPTIONAL AI switches are on and links to its pages.
Every capability screen (the reply box, the checklist, closure readiness, the dispatch board, the knowledge base and
the reports) carries a small **?** that explains it and opens the matching section of this guide.

Every OPTIONAL AI part takes the same path to the model provider (roadmap 115.14): the master and feature switches,
customer exclusions, the technician's AI access on that ticket, the customer's AI policy and sharing rules, the
usage limits on this page plus the customer's AI budget, credentials redacted and ticket content fenced as untrusted
data before anything is sent, one customer per request, and an audit entry. Model answers are checked before they
are shown (a finding must quote the text it is about, a rewrite may not add times or commitments, a proposed step is
text only) and nothing an answer says is sent, run or published without a person accepting it.

## The settings page

**Administration → General → Service Intelligence** (`/service-intelligence/settings/`). Superusers only. It is also
the way into every Service Intelligence configuration page.

<!-- guide-figure: guide-si-settings -->
![The Service Intelligence settings page with numbered callouts on the capabilities, the Configure links, the AI assistance switches, the limits and the customer exclusions](images/guides/guide-si-settings.png "Administration → General → Service Intelligence.")

1. The six capabilities, with one line each. Everything that is not AI works with AI switched off.
2. Configure: reply rules, customer communication preferences, held replies, checklist templates and closure requirements.
3. AI assistance (OPTIONAL AI): one switch per AI part, all off by default and locked while AI is off for the installation.
4. Limits for AI requests per user per hour, per day and per month, and how long AI outputs are kept.
5. Customers whose tickets are never sent to an AI provider by Service Intelligence.
<!-- /guide-figure -->

- **Configure** links to the configuration pages described below: Reply rules, Customer communication preferences,
  Replies waiting for approval, Checklist templates, Closure requirements and Blocked automatic closes.
- **AI assistance** lists eleven switches, all off by default. While AI is off for the installation they are shown
  greyed out and cannot be changed; what was set is kept. Ten of them have an effect:
  - **Troubleshooting suggestions** — the *Suggested solutions* section and on-demand AI notes (115.5).
  - **Automatic internal notes** — AI internal notes written without a technician asking (115.6). *When automatic
    internal notes are written* opens the page that sets when.
  - **Response analysis**, **Quality scoring**, **Response rewriting** — the AI parts of the response review (115.2).
  - **Checklist generation**, **Process flow generation** — proposed workflows, with branches for the second (115.10).
  - **Closure review** — Review with AI on closure readiness (115.11).
  - **Knowledge base recommendations** — KB article ideas for recurring issues (115.12).
  - **Management reporting** — the AI coaching summary on the communication quality report (115.4).

  **Onsite preparation** belongs to a planned part (AI suggestions for visit preparation) and stays greyed out; it
  does nothing until that part ships.
- **Limits and retention** — AI requests per user per hour (default 30), per day for the installation (default
  500), tokens per calendar month (0 = no limit beyond the budgets set for Ticket AI models), and how long AI outputs
  are kept (default 90 days). A request over a limit is refused with a message; nothing is queued for later.
- **Customer exclusions** — customers whose tickets Service Intelligence never sends to an AI provider, whatever the
  switches say. The non-AI parts still apply to them.

Saving records who changed what in the audit log. The AI provider and models are not set here: they come from
**Administration → AI Configuration** (see [AI, automation and communications](AI_AUTOMATION_AND_COMMUNICATIONS.md)).

## The Service Intelligence panel on a ticket

MSP staff see a **Service Intelligence** panel on the ticket page, closed by default. Its sections load only when
you open it, so the ticket page is no slower. Customers never see it, and a section you have no use for on this
ticket is not shown.

<!-- guide-figure: guide-si-panel -->
![The Service Intelligence panel opened on a ticket, with numbered callouts on the Communication, Checklist, Visit preparation and Closure readiness sections](images/guides/guide-si-panel.png "The Service Intelligence panel on a ticket (AI switched off).")

1. The panel header: closed by default; the sections load when you open it.
2. Communication: the customer's communication preference and the reply rules that apply to your replies here, with where each comes from.
3. Checklist: progress, the next open steps, and links to the full checklist and the process flow.
4. Visit preparation: onsite appointments of this ticket, with Prepare visit or Open visit sheet.
5. Closure readiness: the closure requirements still missing, each linking to where it is fixed.
<!-- /guide-figure -->

| Section | Shown | What it holds |
|---|---|---|
| Communication | MSP staff | The communication preference for the ticket's contact (or customer), the reply rules that apply to *your* replies on this ticket with where each comes from, held replies waiting, and *Why these rules?* |
| Checklist | MSP staff | Progress, the next open steps, *Open checklist* and *Process flow* |
| Visit preparation | MSP staff | The ticket's onsite appointments with *Prepare visit* or *Open visit sheet* |
| Suggested solutions | AI on, *Troubleshooting suggestions* on, customer not excluded, and you have Ticket AI access on this ticket | OPTIONAL AI troubleshooting suggestions |
| AI internal note | AI on, one of the two Resolution switches on, same conditions | OPTIONAL AI internal note waiting for review |
| Closure readiness | When closure requirements apply | Which requirements are met and which are missing, each linked to where it is fixed |

Dispatch board cards also show a ticket's checklist progress (for example `3/7`).

### Quick links and "Applies to this ticket"

Above the panel's sections, always visible without opening it, the card holds a row of quick links — **Analyze
reply** (jumps to the reply box with its *Analyze response* button), **Checklist**, **Process flow**, **Closure
readiness**, and, when the AI switches allow them, **AI internal note** and **Suggested solutions** (they open the
panel at that section) — and **Applies to this ticket**, loaded right after the page:

| Part | What it says | Edit link for |
|---|---|---|
| Reply rules | Which reply rules apply to *your* replies here, which of them hold a reply for supervisor approval ("Replies can be held"), and where each came from (installation, queue, category, priority, role, technician, customer or contact); held replies on this ticket and how many you can decide | Superusers (rule edit, Manage reply rules) |
| Checklist and workflow | Each checklist template on the ticket with its version and how it got there — *Customer support policy (ticket type … / queue … / every ticket)* or *Added on this ticket* — steps added by hand, progress, branches and steps waiting for an approval | People who may edit the customer's support policy (Edit policy) |
| Closure requirements | Each requirement that applies and the scope that decided it (installation-wide, customer, queue, ticket category, priority; mandatory marked) | People who may manage closure requirements |
| SLA targets | The first-response and resolution targets of the ticket's priority and where each comes from: the customer's own override, a parent customer's override, the active contract, or the priority default | People who may change that customer's settings (customer SLA); superusers (priority default) |

Everyone else gets the read-only explanation (*Why these rules?*, the template, the closure readiness page). This
part is not AI; it works with AI switched off.
On a phone the *Applies to this ticket* strip starts closed; tap it to open.

![Applies to this ticket on a desktop: the customer's reply rule that holds replies for approval, the checklist progress and the step waiting for approval, the closure requirement and the SLA targets with their sources](images/service-intelligence/flow-1-applies-1280.png "Applies to this ticket")

The whole technician flow — reply checked, edited and held; the approver finding it under Needs attention and
approving it; checklist evidence and an approved step; the handoff summary; closeout refused until the root cause
is written, then closed — was run in a browser at desktop and phone width on a demo copy
(`scripts/ux/si_flow_acceptance.py`); the screenshots of each step are in `docs/images/service-intelligence/`.

## Communication Intelligence

Reply rules check a technician's **public** replies to a customer before they are posted. Internal notes are never
checked, and customer users' own replies are never checked. The same rules apply to replies posted from the ticket
page and from the mobile app.

### Reply rules

**Administration → General → Service Intelligence → Reply rules** (`/service-intelligence/communication/rules/`).
Superusers only. The tabs at the top lead to **Customer preferences**, **Configuration preview** and **Held
replies**.

<!-- guide-figure: guide-si-reply-rules -->
![The Reply rules page with numbered callouts on the page tabs, New rule, a mandatory rule, the scope column, the level column and the list of checks](images/guides/guide-si-reply-rules.png "Administration → General → Service Intelligence → Reply rules.")

1. Reply rules, Customer preferences, Configuration preview and Held replies.
2. New rule: a check, an enforcement level, who it applies to and optional guidance for technicians.
3. A mandatory installation rule: it always applies and nothing more specific can relax it.
4. Applies to: the installation, a queue, category, priority, technician role, technician, customer or contact.
5. The enforcement level, from Informational to Require supervisor approval.
6. The built-in checks. None of them uses AI.
<!-- /guide-figure -->

A rule is one **check**, one **enforcement level** and **who it applies to**, with optional guidance shown to the
technician next to a finding. The built-in checks need no AI:

| Check | Flags |
|---|---|
| Asks for a password or code | Wording that asks the customer to send a password, PIN or sign-in code (extra terms optional) |
| Password, key or token pasted in the reply | Private keys, API tokens, labelled passwords and passwords in links (extra patterns optional) |
| No next step | A reply that does not say what happens next (replies under a word limit can be skipped) |
| Reply too long / Reply too short | More or fewer words than the limit |
| Wording to avoid | Phrases you list, one per line; `phrase => suggestion` adds a suggested alternative |
| Unexplained acronyms | Acronyms you list (`DNS = Domain Name System`) used without being explained |

Findings are phrased as possible concerns about the text, never as a judgment of the technician, and a detected
secret is never repeated in the finding.

**Enforcement levels**, from lightest to strictest:

| Level | What happens when the check finds something |
|---|---|
| Disabled | Nothing (useful to switch an inherited rule off for one customer, contact or technician) |
| Informational | The concern is shown; the reply is sent |
| Warn before sending | The concern is shown; the reply is sent |
| Require acknowledgment | The reply is sent only after the technician ticks *I have reviewed these possible concerns* |
| Require correction | The reply is not sent; the text is kept as a draft until it passes |
| Require supervisor approval | The reply is held, never sent automatically, until an approver sends it (see Held replies) |

**Who a rule applies to:** the installation (everyone), a service team (queue), a ticket category, a priority, a
technician role, a technician, a customer or a contact. For each check the **most specific** matching rule wins, in
this order: installation → queue → category → priority → technician role → technician → customer → contact. A
customer's or contact's rule sits above technician settings, so a per-technician rule never relaxes what a customer
was promised. An installation rule marked **mandatory** always applies in addition and cannot be relaxed by a more
specific rule.

**Administrator exception.** When a reply is blocked, held or waiting for acknowledgment, a superuser can send it
anyway by giving a reason of at least 10 characters. The exception is recorded in the audit log.

### Writing a reply with rules in place

Technicians see **Check reply** under the reply box. It lists the findings with their level, guidance and the scope
each rule came from, without posting anything. Posting runs the same rules again on the server, so the check is a
convenience: nothing in the browser can let a reply past a rule. A reply that needs a change is not posted and stays
as your draft. A reply with an encrypted secure message cannot wait for approval; remove the secure message, have
the reply approved, then send the secure message separately.

### Response review

**Analyze response** under the reply box lists possible concerns about the wording of your draft — never judgments
of your intent: sensitive data (a password, key or token; never quoted back), commitments and promised times, wording
that may read as impatient, capitals and repeated punctuation, empathy when the customer's last message sounds
frustrated, a question the reply may leave unanswered, missing next steps, very long sentences, jargon for a customer
who prefers simple language and common misspellings. Each concern says why it may matter and what to do; where there
is a direct fix (an explanation for an acronym, a spelling correction) **Apply** puts it into your draft and
**Ignore** dismisses it. A score from 0 to 100 summarizes the review. These built-in checks need no AI.

With the **Response analysis** switch on (OPTIONAL AI), the model may add concerns; one is kept only when the words it
quotes really are in your reply. **Quality scoring** uses the model's score instead of the built-in one. **Response
rewriting** adds rewrite buttons (more professional, simpler, more empathetic, more concise, more technical, explain
simply, spelling and grammar): you see the rewrite and choose **Use this text** or **Keep mine**. A rewrite that
would add a time, a number, a link or a commitment your reply does not contain is not offered. Nothing is ever sent
from the review; the reply rules still run when you post. Each review is recorded (scores and concern categories,
never the reply text) for communication quality reporting.

### Communication quality reporting

**Service Intelligence → Communication quality** (`/service-intelligence/insights/communication/`), for superusers and
managers who may manage workflow rules, limited to the customers in their scope. For a period (and optionally one
customer or technician): recurring concerns and their share of analyzed replies, the average score, triggered reply
rules and their outcomes (acknowledged, held, approved, rejected, sent by exception), technician and customer rows,
customer trends by month, and **coaching opportunities** — a concern in at least 40 % of a technician's analyzed
replies (five or more), or repeated authorized exceptions. The page says it plainly: these figures are coaching
input, not a basis for discipline on their own. With **Management reporting** on (OPTIONAL AI) and one customer
chosen, **Write an AI coaching summary** sends only that customer's aggregated figures (no reply text, no other
customer) and shows the summary labelled as unverified.

### Customer communication preferences

**Service desk → Service Management → Customer Preferences** (also a tab on Reply rules;
`/service-intelligence/communication/preferences/`). For each customer, and
optionally for each of its contacts: **technical level** (simple, standard, technical), **preferred length**
(short, medium, detailed), **format** (step by step, summary with estimated time, detailed findings) and free-text
**notes**. A contact's preference overrides the customer's field by field. The preference is shown above the reply
box and in the ticket panel. Viewing needs *view tickets* for that customer and editing needs *edit tickets*;
technicians limited to some customers see only those customers.

### Configuration preview

**Reply rules → Configuration preview** shows which rules apply for a customer, contact, technician or ticket, at
which level and where each was inherited from, and lists every matching rule with whether it applies, was
overridden by a more specific rule, or applies because it is mandatory. *Why these rules?* in the ticket panel opens
the preview for that ticket.

### Held replies

**Service desk → Service Management → Held Replies** (also a tab on Reply rules and *Replies waiting for approval*
on the settings page). A reply held by a
*Require supervisor approval* rule waits here. An approver opens it and **approves** it (it is posted as the
author's reply, and e-mailed if the author asked for that) or **rejects** it with a reason the author can read. The
author can **withdraw** it; its text comes back as their draft. Approvers are superusers and technicians who may
work other technicians' tickets at that customer — never the reply's own author. Every decision is audited.

Held replies also appear under **Needs attention** on the dashboard (reason *Held reply*), but only for people who
can decide them — never for the author. Checklist steps waiting for an approval appear there as *Approval* for
people who may approve steps at that customer.

## Workflow Intelligence: checklists, templates and process flows

### A ticket's checklist

The ticket page's **Closeout checklist** card shows progress and step status; *Full checklist, templates and process
flow* (and *Open checklist* in the panel) opens the checklist page (`/service-intelligence/t/<ticket>/checklist/`).
Working a checklist needs MSP staff with *edit tickets* for the ticket's customer.

A step can carry instructions, rollback instructions, a procedure reference (shown as text, never run), an
estimated and an actual time, an assignee, a linked KB article or asset, and these requirements:

- **depends on** another step: it cannot be settled while that step is still pending;
- **needs evidence**: a note or one of the ticket's attachments;
- **customer acknowledgment**: tick that the customer acknowledged it;
- **needs approval**: someone with *Manage PSA workflow rules* for the customer approves it first.

Settle a step as **Done** (with an outcome of *Pass*, *Fail* or none), **Failed**, **Skipped** or **Not
applicable**; the last three need a reason. **Reopen step** puts it back to pending. Required steps that are still
open block closing the ticket. Every change is audited.

The checklist page can also **add a step**, **apply a template** (approved templates that are offered on tickets),
**copy steps from another ticket** of the same customer, **build steps from a knowledge base article** (you review
the proposed steps before they are added) and **save the checklist as a draft template**.

### Branches and the process flow

A step can be an IF/THEN branch of an earlier step: it applies only when that step passed, or only when it failed.
When the earlier step settles with the other outcome, the branch becomes *not applicable* and does not block
closing; reopening the earlier step puts the branch back to pending. **Process flow** (the second tab of the
checklist page) shows the steps as a read-only tree of dependencies and branches.

<!-- guide-figure: guide-si-process-flow -->
![The process flow of a ticket's checklist with numbered callouts on the Checklist and Process flow tabs, the progress bar, a failed step, the branch not taken and the branch taken](images/guides/guide-si-process-flow.png "A ticket's checklist, Process flow view.")

1. Checklist (to work the steps) and Process flow (read-only).
2. Progress, and whether open required steps block closing.
3. A step recorded as failed: its outcome picks the branch.
4. If passed: the branch not taken. Its steps became not applicable and do not block closing.
5. If failed: the branch taken, now the path to follow.
<!-- /guide-figure -->

### Checklist templates

**Administration → General → Service Intelligence → Checklist templates**
(`/service-intelligence/workflows/templates/`).

<!-- guide-figure: guide-si-template -->
![A checklist template with numbered callouts on its status badges, the version actions, a step dependency, the two branch steps and the version history](images/guides/guide-si-template.png "Checklist templates → Example: Network troubleshooting.")

1. Status (Draft, Approved or Retired), whether it is offered on tickets, and how many tickets use it.
2. An approved version is never edited in place: Edit starts a new draft version.
3. Administrators stop or start offering it on tickets, or retire it.
4. A dependency: this step waits for the step before it.
5. An IF/THEN branch: this step applies only when the gateway test passed.
6. The other branch: it applies only when the gateway test failed.
7. Every version of the template, with who approved it and when.
<!-- /guide-figure -->

- Any technician who may edit tickets can start a **draft**; its author or a template administrator edits it.
- A template administrator (a superuser, Django staff, or someone with *Manage PSA workflow rules* for every
  customer) **approves** a draft, switches it on or off for tickets (**Offer on tickets** / **Stop offering on
  tickets**) and **retires** it.
- An approved version is never edited in place: **Edit** starts a new draft version. Approving it retires the
  version it replaces. A ticket keeps the steps and the version it started with.
- Three built-in examples — *Remote troubleshooting*, *Onsite visit* and *Network troubleshooting* (a branching
  example) — are installed as inactive drafts marked *Example — review before use*. Review and approve them before
  they are offered on tickets. `python manage.py si_seed_workflow_examples` puts back any example that was deleted.
- Template steps can be placed *before the visit*, *on site* or *after the visit* for onsite visit sheets.
- The **Process flow** tab on a template shows its steps as the same read-only tree of dependencies and *If
  passed* / *If failed* branches as a ticket's process flow, without step status.

### Template recommendations and subtasks

A template can name the **ticket types, queues and priorities** it suits and **subject keywords** (comma-separated).
The ticket's checklist page then shows **Recommended templates** with the reason for each (its type, queue, priority,
a keyword in the subject, or its use on resolved tickets of the same type for this customer) and an **Apply**
button. A template already on the ticket is not recommended again. A new version keeps the recommendation settings.

A step can have **subtasks** — on a template (*Subtasks*, one per line on the step form) or added on the ticket. They
are copied with the template, saved back by *Save as template*, ticked off one by one, and a step cannot be marked
done while a required subtask is open. Subtasks change only while their step is pending.

### Workflow generation (OPTIONAL AI)

With **Checklist generation** on, **Propose a workflow** on the checklist page asks the model for a checklist built
from the ticket, its recent messages and notes, its asset, resolved tickets of the same customer and your approved
templates. The proposal is shown labelled **inactive until you approve it**; nothing reaches the ticket before
**Approve and add steps**. Steps marked disruptive (reboots, outages, data or configuration changes) need an approval
on the ticket before they can be completed, and when the proposal lists questions (missing information), every
question needs an answer before it can be approved — the answers are saved as an internal note. **Regenerate this
step** replaces one proposed step and leaves the others as they are. After approval, a step that is still pending
can get a regenerated text that you accept or keep; settled steps are never changed. IF/THEN branches are kept only
with **Process flow generation** on. Without AI, use the recommended templates, a copy from another ticket or steps
from a KB article.

### Checklist API

The mobile API (`/api/mobile/v1/`, token authentication as for the rest of the mobile app) exposes a ticket's
checklist to MSP staff, under the same ticket scope and rules as the web page:

| Method and path | Does |
|---|---|
| `GET tickets/<id>/checklist/` | Steps with status, outcome, requirements, branch state, subtasks; progress; recommended templates |
| `POST tickets/<id>/checklist/steps/<step id>/` | JSON `{"action": "done" \| "fail" \| "skip" \| "na" \| "reopen" \| "approve" \| "evidence" \| "assign", "outcome", "reason", "evidence_note", "actual_minutes", "customer_acknowledged", "assigned_to"}` |
| `POST tickets/<id>/checklist/subtasks/<subtask id>/` | JSON `{"done": true \| false}` |
| `POST tickets/<id>/checklist/apply/` | JSON `{"template_id": n}` — an approved, offered template |

A rule the change breaks (dependency, branch, evidence, approval, open subtask) answers 400 with `detail`; a ticket
outside the caller's scope, a customer user or another ticket's step answers 404; missing *edit tickets* answers 403.
Every change is audited like the web page's.

## Field Service Intelligence: onsite visits

### Preparing a visit

An **onsite** appointment on the [dispatch board](TICKETS.md#dispatch-board) offers **Prepare visit**, in the appointment's
details on the board and in the ticket's Service Intelligence panel (**Visit sheet** once it is prepared). Preparing needs the same right as working
the ticket's checklist.

1. Pick an approved onsite checklist template (or none, to use the ticket's current checklist). Its steps are added
   to the ticket's checklist. A template administrator may also pick the built-in onsite example draft to try it.
2. **Edit preparation** records the site contact, access requirements, tools and equipment, parts (with quantity,
   optionally an inventory item and the asset a part replaces), documents to review, notes, and the vault entries
   that authorise access.

Access requirements are described in words: text that looks like a password or token is refused, and the vault
entry is linked instead. A vault entry appears on the visit sheet only as a link, and only for people the vault
lets see it.

### The visit sheet on a phone

**Open visit sheet** (`/service-intelligence/t/<ticket>/visit/<id>/`) is laid out for a phone: where and when (the
arrival time in your own time zone), the site contact with a tap-to-call number, access, tools and parts, documents
to review, then the steps grouped as before the visit, on site and after the visit.

When the visit's location has a Customer 360 [site sheet](CUSTOMER_360.md), a **Site** card shows what it records:
building access, parking, office hours, server room, network closets, demarc, emergency procedures, the onsite
contacts (tap to call) and access codes as links to vault entries you may open, with **Full site sheet** for
directions, racks, equipment, floor plans and photos. It appears only to people who may read that customer's sites
(*View assets*).

<!-- guide-figure: guide-si-visit-sheet -->
![The onsite visit sheet on a phone with numbered callouts on where and when, access, tools and parts, the step progress and a step's Done button](images/guides/guide-si-visit-sheet.png "The visit sheet on a phone.")

1. Customer, site, arrival in your own time zone, the site contact (tap to call) and the dispatch notes.
2. Access requirements in words; vault entries only as links, shown to those the vault allows.
3. Tools, equipment and parts to bring.
4. Steps settled so far, grouped below as before the visit, on site and after the visit.
5. One step: Done, or Can't complete this step with a reason. Offline, changes wait on the phone and are sent later.
<!-- /guide-figure -->

- **Done**, or *Can't complete this step?* with a reason (Failed, Skip, Not applicable). Steps that need evidence
  have an evidence note and **Photo for this step**, which opens the phone camera and attaches the photo to the
  ticket as that step's evidence.
- **Offline:** without a connection, step changes are kept on the phone and a banner shows how many are waiting;
  they are sent in order when the connection returns (or with **Sync now**), through the same permission and step
  rules. A change made on an out-of-date copy of a step is refused rather than overwriting someone else's change.
  Photos need a connection. Without JavaScript, step changes need a connection.

## Quality Intelligence: closure requirements

### Configuring requirements

**Administration → General → Service Intelligence → Closure requirements**
(`/service-intelligence/quality/requirements/`). MSP staff holding *Manage PSA workflow rules*; someone whose rights
cover only some customers can add rules for those customers only.

<!-- guide-figure: guide-si-closure -->
![The Closure requirements page with numbered callouts on Preview for a ticket, which rule wins, a mandatory requirement, a customer requirement, a relaxed requirement and Add a rule](images/guides/guide-si-closure.png "Administration → General → Service Intelligence → Closure requirements.")

1. Preview which requirements apply to one ticket, and where each comes from.
2. Which rule wins, who may override, and what cannot be overridden.
3. A mandatory installation-wide requirement: no customer, queue, category or priority rule can relax it.
4. A requirement for one customer only.
5. Relaxed: this customer does not need time entries, although the installation does.
6. Add a rule: requirement, scope, guidance shown to technicians, and Required or Mandatory.
<!-- /guide-figure -->

Pick any of ten requirements, none of which needs AI: *Required checklist steps done*, *Root cause documented*,
*Resolution documented* (at least 20 characters), *Evidence attached*, *Customer notified* (a public reply after work
started), *Customer confirmed the fix*, *Supervisor approval*, *Documentation updated* (a linked KB article or
document, or a note of what was updated), *Post-resolution test recorded* and *Time entries logged*.

Each rule applies installation-wide or to one customer, queue, ticket category or priority, with optional guidance
for technicians. The most specific rule wins: customer → queue → category → priority → installation-wide. Untick
**Required** to relax an inherited requirement at that scope. An installation-wide rule marked **Mandatory** cannot
be relaxed by any more specific rule. **Preview for a ticket** shows what applies to one ticket and where each
requirement came from.

Automatic closes (the customer follow-up auto-close, monitoring alert recovery and connected application recovery)
are checked against the same requirements. When one is not met the ticket stays open with an internal note, and
**Blocked automatic closes** (a button on this page, also under **Configure**; any MSP technician can open it at
`/service-intelligence/quality/blocked/`) lists those open tickets in your scope: the automatic close that was
blocked, the requirements not met and a link to the ticket's closure readiness. A ticket leaves the list when it is
closed or reopened.

These come on top of the standard close-out checks (resolution summary, closure category, sign-off, required
checklist steps) described in [Closing a ticket](TICKETS.md#closing-a-ticket). With no rules, tickets close exactly
as before.

### Closing a ticket with requirements

Every close path checks the requirements: the ticket's Close button and status menu, merging, change verification,
the mobile app and AI actions. A refused close lists the missing requirements in the close-out dialog, each linked to
where it is fixed. **Closure readiness** (`/service-intelligence/quality/ticket/<ticket>/`, also from the panel)
lists every requirement as met, missing or overridden, and is where you record the root cause, the customer's
confirmation, a post-resolution test, the documentation update and the supervisor's approval. A supervisor cannot
approve closing their own ticket (superusers excepted, so a one-person shop can still close).

**Override.** Someone with *Manage PSA workflow rules* for the customer can override missing requirements on one
ticket with a reason of at least 10 characters. The override is audited and noted on the ticket as an internal
note, and stops counting when the ticket is reopened (a reopened ticket starts a new closure cycle). *Required
checklist steps done* cannot be overridden.

### Closure review

**Closure readiness** also shows a **Closure review**: missing documentation (no or a very short resolution summary,
no technician note or reply, no time recorded, a failed checklist step), customer questions that may be unanswered
(a question in a customer message newer than the last technician reply) and knowledge base opportunities (similar
resolved tickets of the same customer without a linked article, or a detailed resolution). It is advice only: the
closure requirements remain the only check on closing. With **Closure review** on (OPTIONAL AI), **Review with AI**
adds the model's view of the same three lists, labelled as unverified; an "unanswered question" is kept only when it
quotes a customer message of the ticket.

## Knowledge reuse and template success rates

**Service Intelligence → Knowledge reuse** (`/service-intelligence/insights/knowledge/`, also from the knowledge base
page), for technicians who may create templates and for managers:

- **Template success rates** — per approved or retired version: tickets that used it, how many were resolved and
  reopened, and the success rate (resolved and never reopened).
- **Improvement suggestions** — a step skipped or not applicable in at least half of its uses, a step that often
  fails, a step technicians keep adding by hand next to the template, a low success rate (each after three uses).
- **Possible duplicate templates** — approved templates sharing at least 80 % of their steps.
- **Recurring issues without a KB article** — three or more tickets of one customer with the same type and a similar
  subject in 90 days, customers in your scope only. Draft a KB article from a resolved one (ticket page → *Draft KB
  article*) or open a problem record. With **Knowledge base recommendations** on (OPTIONAL AI), **Suggest KB
  articles** sends that one customer's ticket subjects and resolutions and shows article ideas labelled as
  unverified.

Suggestions change nothing: a template changes through a new version that needs approval, and a KB article is
published only through the KB approval queue.

## Resolution Intelligence (OPTIONAL AI)

Both parts are off by default. They need AI on for the installation, the matching switch on the Service
Intelligence settings page, a customer that is not excluded, Ticket AI access on that ticket for the technician (see
[Technician access](TECHNICIAN_ACCESS.md)), a customer whose AI sharing rules allow ticket text, and the in-process
AI gateway. Anyone else gets no section and the endpoints answer as if the ticket did not exist.

- **Suggested solutions** (115.5, switch *Troubleshooting suggestions*). On request: likely and alternative causes,
  a read-only diagnostic sequence, suggested read-only commands (shown as text only, never run), questions for the
  customer, missing information, risks, required permissions, escalation advice, complexity, rollback, verification
  and references to past tickets and KB articles. Each claim is labelled **Fact** (stated in the ticket, cited),
  **Assumption** or **Hypothesis**.
- **AI internal note** (115.6). A structured internal note, on request or automatically; the section appears when
  either Resolution switch is on, and automatic notes need *Automatic internal notes*. **Settings → When automatic internal notes are written**
  (superusers) chooses when: when a ticket is created, when the customer adds information, when it is escalated,
  or after it has been open a set number of hours, with a minimum gap between notes on one ticket and a maximum per
  run. The scheduled task *Service Intelligence: Automatic AI Notes and Retention* writes them with the access of
  the ticket's assigned technician (no assignee, no note), and skips a ticket while a note waits for review or when
  nothing changed.

Every output is labelled **AI-generated · unverified** and shown only in the panel. **Accept** adds it to the ticket
as an internal note, labelled as AI-generated and reviewed by you; **Dismiss** discards it. Neither is ever shown to
customers, sends anything or runs anything. Before anything reaches the provider, passwords and tokens are removed
and ticket content is treated as untrusted data; only what the requesting technician may see is used, never other
customers' data. Outputs are deleted after the retention period set on the settings page, and every generation,
acceptance and dismissal is audited.

## Who can do what

| Action | Who |
|---|---|
| Service Intelligence settings, reply rules, automatic AI note settings | Superusers |
| Customer communication preferences | View: *view tickets*; edit: *edit tickets*, for that customer |
| Approve or reject a held reply | Superusers and technicians who may work other technicians' tickets at that customer; never the author |
| Send a reply by exception over the rules | Superusers, with a reason |
| Work a ticket's checklist, prepare a visit | MSP staff with *edit tickets* for the customer |
| Approve a checklist step | *Manage PSA workflow rules* for the customer |
| Start a checklist template draft | Technicians with *edit tickets* |
| Approve, offer, retire templates | Superusers, Django staff, or *Manage PSA workflow rules* for every customer |
| Closure requirements, override, supervisor approval | *Manage PSA workflow rules* (for the customer, or customers, concerned) |
| Resolution Intelligence | Technicians with Ticket AI access on the ticket, while the switches are on |
| Response review | MSP staff on tickets in their scope; AI review and rewrites need Ticket AI access and the switches |
| Communication quality reporting | Superusers and *Manage PSA workflow rules*, customers in their scope |
| Knowledge reuse | Technicians with *edit tickets*, and managers |
| Proposed workflow, AI closure review | Technicians with *edit tickets* (proposals) and Ticket AI access on the ticket, while the switches are on |

## Related guides

- [Tickets, dispatch and projects](TICKETS.md): working and closing a ticket, the dispatch board.
- [Settings: General](SETTINGS_GENERAL.md): the other pages under Administration → General, including the Service
  Desk switch that turns AI on.
- [AI, automation and communications](AI_AUTOMATION_AND_COMMUNICATIONS.md): AI providers and models (OPTIONAL AI).
- [Technician access](TECHNICIAN_ACCESS.md): per-customer access and Ticket AI Assist.
- [Roles and access](ROLES_AND_ACCESS.md): the permissions named on this page.
- [Knowledge base](KNOWLEDGE_BASE.md): the articles checklist steps can be built from.
