# Clientst0r Service Intelligence (Phase 115)

*Smarter tickets. Better communication. Consistent results.*

Status: **planned** (requested 2026-12-03). Nothing in this document is built unless the roadmap
([Phase 115](../../ROADMAP.md#phase-115)) marks it shipped.

Goal: help technicians communicate clearly, troubleshoot consistently and close tickets completely, with full human
control. Every AI part is **OPTIONAL AI**: gated by `psa_ai_enabled`, switched on feature by feature, and the
non-AI parts (communication rules, checklists, process flows, closure requirements, templates) work with AI switched
off entirely.

## Capabilities

One named, first-class capability, not a set of disconnected AI tools or a chatbot. One administration page
(115.13), one icon, one collapsible panel on the ticket (115.15), and its parts built into the existing ticket,
dispatch, reporting and knowledge base screens; never six top-level menu entries. Contextual help explains each
capability; AI controls are hidden when AI is off; everything non-AI keeps working without any AI provider.

| Capability | Items | What it covers |
|---|---|---|
| Communication Intelligence | 115.1, 115.2, 115.3 | reply rules, response review, tone and clarity, customer and contact preferences |
| Resolution Intelligence | 115.5, 115.6 | troubleshooting recommendations, internal notes, past resolutions, KB suggestions |
| Workflow Intelligence | 115.7, 115.8, 115.10, 115.12 | checklists, process flows, branching, templates and versions |
| Field Service Intelligence | 115.9 | onsite preparation, technician checklists, equipment, dispatch, onsite documentation |
| Quality Intelligence | 115.11 | closure requirements, documentation completeness, resolution checks |
| Service Insights | 115.4, 115.12 | reporting, recurring issues, communication trends, coaching, improvement |
| Shared | 115.13–115.17 | administration, security, ticket panel, tests and documentation, branding |

### Product description (for the README, feature list and site once components ship)

Clientst0r Service Intelligence turns ticket management into a structured service delivery experience. It helps
technicians communicate clearly, find likely solutions, follow standard troubleshooting procedures, prepare for
onsite visits and check service quality before closing a ticket. With optional AI assistance, customer-specific
communication rules, reusable workflows and quality controls, it helps MSPs deliver consistent service, reduce
repeat work, improve customer satisfaction and bring new technicians up to speed. Your technicians stay in control.
Your organization defines the rules. AI assists where enabled.

Benefits to describe: customer satisfaction, fewer communication mistakes, standard troubleshooting, fewer
unnecessary escalations, faster technician onboarding, retained knowledge, first-contact resolution, fewer repeat
visits, better documentation, accountability, consistency across technicians and customers, less dependence on
individual knowledge. Public pages describe each component only once it ships (roadmap rule: planned work is never
presented as available) and name no competitors.

## What already exists (extend, don't duplicate)

| Need | Existing piece | Where |
|---|---|---|
| Reply suggestions, review states, senior approval | `psa_ai.AISuggestion` (kinds reply, action, triage, handoff), `AIDraftDecision` | Phase 56, 52.22 |
| AI troubleshooting on a ticket or device | `psa_ai.TroubleshootSession` / `TroubleshootRun`, per-customer sharing rules, monthly cap, command allowlist, commands shown as text only | 63.5 |
| Structured guided procedures | `support_workflows.SupportWorkflowDefinition` / `WorkflowRun` (evidence, likely causes, remediation, recovery confirmation) | 63.7 |
| Ticket checklist, required items block close | `psa.TicketChecklistItem`, `Ticket.has_outstanding_checklist` | v3.17.312 |
| Close-out with checklist, resolution and sign-off | unified closeout | 52.28 |
| Draft KB article from a resolution, reviewed before publishing | KB drafts | 52.29 |
| Runbooks with stages, executions and audit | `processes.Process` / `ProcessStage` / `ProcessExecution` | Phase 38 (onboarding/offboarding runbooks) |
| Reply drafts and collision warnings | `psa.TicketDraft` | 52.27 |
| Scheduled onsite visits | `psa.TicketAppointment`, dispatch board | Phase 114 |
| Automation rules and templates | `psa.WorkflowRule` / `WorkflowRuleTemplate` | Phase 14 |

Decision needed before 115.7: one step engine for ticket checklists, process flows and templates. Candidates are
growing `TicketChecklistItem` into steps, or running `processes.Process` stages on a ticket; `support_workflows` stays
the guided-diagnosis format and links to steps rather than becoming a third engine.

Scope mapping for a single-MSP install (Organization = customer): "global organization" = installation-wide
settings; "department" = service team or queue; "customer" = Organization; "contact" = the customer's contact or
portal user; plus technician, technician role, ticket category and priority.

## Requirements by item

### 115.1 Communication rules (works without AI)
Rules for replies to customers, each with an enforcement level: disabled, informational, warn before sending, require
acknowledgment, require correction, require supervisor approval. Set at installation, team/queue, customer, contact,
technician or role, category and priority; the most specific wins except where an installation-wide security or
compliance rule is marked mandatory. Deterministic rules need no AI (asking for a password or credential, secrets
pasted in a reply, missing next steps, length limits, banned phrases). If an AI-backed mandatory rule cannot run
(provider down, timeout, invalid answer, limit reached) the reply is held, not sent unchecked; a documented,
audited exception path (role-restricted override with reason) releases it. Configuration preview: for a customer,
contact, technician or ticket, which rules apply and where each was inherited from.

### 115.2 Response review in the reply editor (OPTIONAL AI)
Analyze response button and optional analysis before sending. Findings are phrased as possible communication
concerns, never judgments of attitude or intent: tone and professionalism, dismissive, condescending or
passive-aggressive wording, blame, impatience, lack of empathy, too technical or jargon, unclear instructions,
incomplete answer or original question not addressed, spelling and grammar, too long or too short, unprofessional
promises, sensitive information or credential requests, missing next steps. Quality score, highlighted wording with
the reason and a suggested replacement; actions rewrite professionally, simplify, more empathetic, more concise, more
technical, explain simply (ELI5), fix spelling and grammar. Each suggestion is accepted, edited or rejected
individually. Never rewrites and sends without the technician; must not invent findings, actions performed,
resolution times or promises (checked against the ticket's own record). Extends `AISuggestion` kind reply.

### 115.3 Customer and contact communication preferences
Per customer and per contact: technical level, preferred length and format (step-by-step, summary with estimated
time, detailed findings), language notes. Shown to technicians in the reply editor without AI; used by 115.2.

### 115.4 Communication quality reporting (OPTIONAL AI)
Recurring concerns, average scores, most-triggered rules, acknowledgments and overrides, per-customer trends,
improvement over time, coaching opportunities. Labelled as coaching input, not a basis for discipline on its own.

### 115.5 Troubleshooting recommendations (OPTIONAL AI)
Extends 63.5. Reads only what the requesting technician may see: ticket, replies, internal notes, related and
similar resolved tickets, KB, customer documentation, assets, configuration, monitoring alerts, RMM/Rem0te data where
paired and permitted. Produces summary, likely and alternative causes, diagnostic sequence, KB articles and past
resolutions (with references), suggested commands as text, risks, required permissions, questions for the customer,
missing information, escalation advice, complexity and skill level, rollback and verification steps. Verified facts,
assumptions and hypotheses are visibly separate.

### 115.6 Internal AI notes (OPTIONAL AI)
Structured note: summary, findings, suspected cause, proposed resolution, next steps, impact, risks, rollback,
verification. Modes: on demand, on ticket creation, on significant new information, on escalation, after a
configurable unresolved period. Labelled AI-generated and unverified until a technician reviews it; never visible to
customers; de-duplicated and rate-limited; AI-generated content is never fed back as a trigger. Never executes
anything.

### 115.7 Ticket checklists and workflows (works without AI)
Manual checklists and process flows, reusable templates, copy from another ticket, build from a KB article or a
resolved ticket, template recommended by ticket classification. Step fields: title, description, instructions,
assignee, required or optional, estimated and actual time, dependencies, conditions, subtasks, approvals, notes,
attachments and photos, pass/fail, required evidence, customer acknowledgment, completed at and by, skip reason,
failure reason, rollback instructions, assets, KB articles, scripts or procedures (as references, never run).
Example template set: onsite visit, remote troubleshooting, workstation deployment, onboarding, offboarding, server
deployment, firewall replacement, network, Microsoft 365, security incident, backup and recovery, hardware
replacement, preventative maintenance, software installation, customer onboarding, disaster recovery, change
management, acceptance testing.

### 115.8 Branching and process-flow view
IF/THEN branches on step outcomes (for example: gateway reachable → DNS tests; not reachable → cabling, switch port,
VLAN, IP configuration), dependencies and approval gates. Checklist view is the default; a read-only-or-editable
flow diagram is available on demand.

### 115.9 Onsite visit preparation
Template tied to a dispatch appointment (Phase 114): location, site contact, arrival time, access requirements,
tools, parts, authorized access methods (never credentials in the checklist), documents to review, pre-visit
diagnostics, onsite steps, required photos, customer verification, post-visit documentation, follow-up. Completed
from a phone; offline completion with sync when practical (shares the offline queue of 21.1).

### 115.10 Workflow generation (OPTIONAL AI)
Proposed workflow from the ticket, environment, assets, findings, history, KB, existing templates, customer
requirements, technician permissions, security policies and approval rules; asks for missing information before any
disruptive step. Inactive until a technician approves it; individual steps can be regenerated without touching
completed ones.

### 115.11 Closure requirements and closure review
Configurable requirements before close (extends 52.28): mandatory steps done, root cause, resolution, evidence,
customer notified, customer confirmation, supervisor approval, documentation updated, post-resolution test, time
entries. Each works without AI. Authorized override with reason and audit. Optional AI review lists missing
documentation, unanswered customer questions, incomplete troubleshooting, unverified resolution, likely recurrence
and KB opportunities.

### 115.12 Knowledge reuse and template lifecycle
Completed workflow → template; resolution → draft KB article (52.29); suggested improvements, duplicate or outdated
templates, recurring customer issues, preventative maintenance and automation candidates, success rate per
workflow. Templates versioned with approval, history and rollback; a ticket keeps the version it started with
unless updated deliberately. AI never changes a published article or template without approval.

### 115.13 Administration: Ticket Intelligence & Workflows
Independent switches, all automatic AI off by default: response analysis, quality scoring, rewriting, troubleshooting
suggestions, automatic internal notes, checklist generation, process-flow generation, onsite preparation, closure
review, KB recommendations, reporting. Provider and model from the existing AI settings; per-customer and per-contact
settings; role permissions; enforcement levels; request, token and cost limits; retention; audit; notifications;
analysis frequency; confidence thresholds; customer exclusions; the configuration preview of 115.1.

### 115.14 Security, privacy and tenancy
Customer isolation and RBAC: the AI context is limited to what the requesting user may see and the enabled feature
needs; no cross-customer analysis. Credentials, keys, tokens and passwords are redacted before any provider call
(configurable additional redaction). Ticket text, e-mails, attachments, notes and documentation are untrusted data
and cannot change instructions or policy (prompt-injection tests). No command execution, no automatic customer
messages, no Rem0te access beyond the paired permissions. Rate limits, audit of AI-assisted changes and approvals,
retention controls.

### 115.15 Ticket Intelligence panel
One collapsible panel on the ticket: Response Review, Suggested Solutions, Checklist, Process Flow, Related
Resolutions, Closure Review; AI controls only when their switch is on. Technician-authored, AI-suggested, verified,
approved, pending and completed content visually distinct. Checklist progress on the ticket and optionally on the
dispatch board.

### 115.16 Documentation, tests and acceptance
Guides, help pages, API documentation and screenshots. Tests: AI fully off; provider failure, timeout, invalid
answer and rate limit (mandatory rules fail closed); rule inheritance and overrides; tenant isolation and RBAC;
prompt injection and sensitive-data leakage; branching, approvals, dependencies and closure requirements; phone
layout and onsite use. Development and QA tracked separately in the feature inventory.

## Suggested order

1. 115.7, 115.11 non-AI parts, 115.13 switches and 115.14 groundwork — useful with AI off.
2. 115.1 and 115.3 (rules and preferences without AI), then 115.8 and 115.9.
3. AI parts: 115.2, 115.5, 115.6, 115.10, closure review, then 115.4 and 115.12 recommendations.
4. 115.15 panel throughout; 115.16 with each step.

### 115.17 Branding and product pages
Service Intelligence name and one icon wherever its parts appear; tooltips per capability; README, FEATURES, guides,
screenshots, release notes and the roadmap updated per component as it ships.

## Decision: step engine

Decided 2026-12-03 for 115.7 / 115.8 (Workflow Intelligence). **The per-ticket step is `psa.TicketChecklistItem`**,
grown in place by one migration (`psa` 0107): description, instructions, rollback instructions, procedure reference
(text only, never run), assignee, estimated and actual minutes, `status` (pending / done / skipped / failed /
not applicable), outcome (pass / fail), skip and failure reasons, evidence note and evidence attachment (an existing
`psa.TicketAttachment` of the same ticket), customer acknowledgment, approval (by, at), `depends_on` (another step of
the ticket), `branch_on` (pass / fail), knowledge base article, asset, and the source template and version.
Templates live in `service_intelligence/models/workflows.py` (`ChecklistTemplate`, `ChecklistTemplateStep`).

Why not `processes.Process`: runbook stages are organization-scoped documents with their own executions, audit
and sign-off; the ticket checklist is already what the close-out (52.28), the sign-off gate (`psa/signals.py`), the
hand-off summary and the mobile app read. Growing it keeps every existing row and reader working, and gives one
place for the close rule. `support_workflows` stays guided diagnosis; a step can reference it in text.

Rules (server side, `service_intelligence/workflows.py`): `is_completed` stays the "settled" flag every older reader
uses (True for done, failed, skipped and not applicable; `save()` keeps `status` in step for writers that only set
`is_completed`). A step can't be done or failed while the step it depends on is pending; a branch step applies only
when that step ended with its outcome — otherwise it is set not applicable (and back to pending when that step is
reopened); evidence, customer acknowledgment and approval are enforced when the step asks for them; skip, fail and
not applicable need a reason; every change is audited. Closing is blocked by required steps that are not settled
and apply (`TicketChecklistItem.outstanding_q()`, used by `Ticket.has_outstanding_checklist` and the close-out);
a branch still waiting for its outcome does not block — the step it waits for does, when that one is required.

Versions: each version is a row (shared `family`); only drafts are edited; editing an approved or retired version
starts the next draft (also the rollback path); approving a draft retires the version it supersedes. Applying copies
the steps onto the ticket with the template row and version, so a ticket keeps the version it started with.
Permissions: working a checklist needs MSP staff with `tickets_edit` at the ticket's customer (ticket from the
caller's ticket scope); approving a step needs `psa_manage_workflow_rules` there; any technician who may edit tickets
can start a draft template; editing others' drafts, approving, retiring and switching templates on needs an
administrator (superuser, Django staff, or `psa_manage_workflow_rules` with an unrestricted client scope). Copying a
checklist works only between tickets of the same customer, both in the caller's scope.
