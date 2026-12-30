# AI data flows

What the optional AI features of Clientst0r send, to whom, and under which rules. Reviewed for version 3.17.930, commit
`dd80a263d807504819afb73bc53eea4bc4e93ebe`, on 2026-12-29, by reading the source and running the tests named at the end.
No request to a real provider was captured for this review. How AI helps to write Clientst0r itself is a different subject and
has its own short section at the end.

## The short version

* AI is **off after installation**. One switch (Settings, AI) controls it. If that switch can't be read, AI counts as off.
  Up to 3.17.931 one picture-reading option was outside the switch; see [Receipt reading](#features-that-use-the-installation-wide-provider).
* There is no AI service run by the project. You choose a provider, or a model on your own server, and use your own key.
* **When AI is on with a cloud provider, the text you allow leaves your server** and is handled under your contract with that
  provider. With Ollama it goes to the address you enter.
* Most features wait for a person to press a button. A few can run by themselves after an administrator turns each of them on;
  the tables name them.
* Vault contents are not used as input. Attachments of tickets are not sent.

## Where requests can go

| Path | Used for | Destinations |
|---|---|---|
| Ticket gateway (`psa_ai/services/gateway.py`) | Tickets, troubleshooting, pricing explanations, customer summaries, threat assessments | `api.anthropic.com`, `api.openai.com`, or an Ollama address an administrator approved. Redirects are not followed |
| Installation-wide provider (`docs/services/llm_providers.py`) | Documentation, import review, asset notes, floor plans, receipts | One selected provider: Anthropic, OpenAI, Moonshot, MiniMax, MiniMax Coding, or Ollama |
| Property page import (`locations/services/property_url_importer.py`) | Building details from a public page | Always `api.anthropic.com`, also when another provider is selected |
| Analysis by a paired Rem0te server (`psa_ai/services/processor.py`) | Ticket analysis, where that is set up | Your Rem0te server, which then uses the ticket gateway for the model |

Keys are encrypted in the database. The ticket gateway stores its keys sealed to a separate gateway key; by default the same
process holds that key, and `AI_GATEWAY_MODE=worker` moves it to a process of its own.

## Features on tickets

These need the master switch, a provider profile **and** an AI policy for the customer. Without a policy the customer's
ticket text is not sent. A policy can exclude the customer, allow only local models, and set spending limits. Its sharing
rules start with ticket text, device data and article titles on, and with network identifiers and contact names off.

| Feature | What is sent | Starts |
|---|---|---|
| Suggested reply, suggested actions, triage | Customer name, ticket number, subject, description, last public comments; as the sharing rules allow, the asset's name, type, hostname and serial number and the titles of matching articles | A technician presses the button |
| Analyse ticket, compare models | Subject, description, up to 20 public comments, a summary of the linked asset and its status. A preview shows the exact text first | A technician confirms the preview |
| AI Troubleshoot | The same kind of summary, device name, system, alerts and finished read-only diagnostic output, as the sharing rules allow | A technician starts a session |
| Handoff wording | Ticket number, subject, status, priority, last public replies, open checklist items, devices if shared | A technician presses the button |
| Customer sentiment | The text of one customer message at a time, at most 4,000 characters | **By itself** on a schedule, once turned on. Off at first; a customer can be left out |
| Service insights | Ticket data the feature needs, after the customer's rules | Some parts run **by themselves** and write internal notes, each once turned on. Off at first |
| Customer summary (Customer 360) | The customer's record as shown on that page, after the customer's rules | A user presses the button |
| Threat assessment help | Assessment answers, counts and finding details the feature needs, after redaction | A user presses the button, or **by itself** where that switch is on. The module and its AI switches are off at first |
| Explain a pricing finding | The computed figures. Customer and contract names are replaced | A user presses the button |

**What is removed first.** Internal notes and device output in the conversation are replaced with a placeholder, and attachments
are counted, not sent. Text with the shape of a private key, access key, token or `password: ...` is replaced. For ticket text,
card numbers, e-mail addresses and phone numbers in common formats are replaced too; service insights and customer summaries
concentrate on credentials. Names in running text stay. This is pattern matching, not a guarantee: a credential written in
ordinary words, or a phone number in an unusual format, can be missed.

## Features that use the installation-wide provider

| Feature | What is sent | Starts |
|---|---|---|
| Write, improve or check a document; review an import | The text typed or the document chosen, with its title | A user presses the button |
| Asset documentation | The asset's name, type, tag, serial number, make, model, hostname, IP and MAC address, system, hardware, notes, customer name; for a linked device also its status and up to 80 installed program names | A user presses the button |
| Floor plan | Building name and size, number of employees, departments, extra wishes | A user presses the button |
| Receipt reading | The receipt photo as taken, without any removal | A user uploads a receipt |
| Property page import | The address of the page and up to 50,000 characters of its text | A user enters an address |

* Documentation features **refuse** text that contains something shaped like a credential; they don't redact it. They follow the
  customer's policy for exclusion and local-only. A customer *without* a policy is allowed here, unlike on tickets: the master
  switch alone decides.
* Receipts belong to the vehicles of the company that runs Clientst0r, not to a customer, so no customer policy applies.
* The mobile receipt scanner can use Google Cloud Vision instead, if the operator sets `OCR_PROVIDER=cloudvision` in `.env` and
  installs Google's library and credential. It is not set after installation. The photo then goes to Google. From 3.17.932 it
  follows the master switch and the limits below; before, turning AI off did not turn it off.

## Limits and records

From 3.17.932:

| Limit | Applies to | Where it is set |
|---|---|---|
| Requests per user in one minute | Both tables above, for work a person starts | Administration → General → Service Desk |
| Requests per user and per customer in one day | The same | `AI_MAX_DAILY_REQUESTS_PER_USER`, `AI_MAX_DAILY_REQUESTS_PER_ORG` |
| Tokens per customer and per user in one day | Suggested replies, actions, triage, handoff wording, and the second table | Administration → General → Service Desk |
| Budget per customer | Other ticket AI, service insights, summaries and assessments | The customer's AI policy |
| Size of one text: 100,000 characters | The second table | `AI_MAX_PROMPT_LENGTH` |

Each request to the installation-wide provider writes an audit entry with the user, feature, provider, model, tokens and result,
without the text. Tokens are the provider's own count where it reports one, otherwise an estimate. Cost counts only for a model
whose prices are entered in an AI model profile, so set a spending limit at your provider too. Requests sent at the same moment
can pass a daily token budget by the size of those requests. Work on a
schedule has no user and therefore no limit per user. The AI check of a drafted reply has the limits of service insights instead.

Workflow suggestions, asset remediation suggestions and the incident summary in Security are rules and templates. They call
no provider.

## Vault

AI requests run inside a boundary that refuses to decrypt vault items, stored integration credentials included, and the outgoing
text is checked before it's sent (`vault/ai_boundary.py`). A secret that someone typed into a ticket or document is ordinary
text and is only protected by the patterns above.

## Models on your own server

Ollama works for tickets and for documentation. The default address is `http://localhost:11434`. An address on another machine
sends the text there, without encryption if it starts with `http://`. The property page import can't use a local model.

## Storage, logs and retention

* **At the provider: not known to the project.** How long a provider keeps requests, and whether it uses them for training,
  depends on your account and contract. Clientst0r sends no setting that would change it.
* **On your server:** ticket AI runs are kept with the redacted text that was sent, so it can be audited. The retention setting
  starts at 365 days.

## When the provider or the network is unavailable

The feature reports that it failed or is unavailable. Tickets, documents and the vault don't depend on AI. Automatic features
try again a limited number of times.

## Evidence

Source: `core/ai_gate.py`, `core/models/settings.py`, `psa_ai/services/gateway.py`, `psa_ai/services/evidence.py`,
`psa_ai/services/tenant_rules.py`, `psa_ai/services/sentiment.py`, `docs/services/ai_guard.py`,
`docs/services/llm_providers.py`, `api_mobile/views_ocr.py`, `vault/ai_boundary.py`. Tests, run on 2026-12-29 with stand-ins for
the providers: `core.tests.test_ai_gate`, `psa_ai.tests_ai_security`, `core.tests.test_floor_plan_provider`,
`core.tests.test_receipt_ocr_provider`, `docs.tests_ollama_outbound`; run on 2026-12-30: `core.tests.test_ai_limits_157`.

## AI in the development of Clientst0r

Clientst0r is written with the help of AI coding tools, and commits made that way carry a co-author line. That is work on the source
code. It is not part of the product and is independent of the switch above.
