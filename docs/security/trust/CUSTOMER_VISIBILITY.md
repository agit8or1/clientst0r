# Who sees what: customer data by surface

What a customer user, a co-managed IT user and a technician get of each kind of
data, on each way out of Clientst0r, and the function that decides it. The page
describes the code it ships with, reviewed on 2026-12-29. Tests are named so you
can run them yourself; they use invented customers and mock providers.

A **customer user** is an account whose User Type isn't Staff and that isn't a
superuser. Django's admin-site flag doesn't change that. A **portal user** is a
customer user whose customer has the portal switched on: outside the portal
they're sent back to it, and the mobile API gives them a short list of endpoints.
A **co-managed IT user** is a customer user with the built-in *Co-managed IT*
role at a customer where co-managed access is on (off by default).

## Matrix for customer users

"Not offered" means the surface has no such data for anyone. "Refused" means the
request is answered with 403, 404 or a redirect.

| Data | Portal | Staff pages (customer without the portal) | REST API | Mobile API | GraphQL | Exports and files | Outgoing e-mail |
|---|---|---|---|---|---|---|---|
| Tickets | Shared tickets: own, or the organization's with *view organization tickets*. `customer_ticket_q`, narrowed by `restrict_tickets` when a member is limited to locations | Same rule: `_scoped_ticket_qs` | Not offered | Same rule: `customer_visible_tickets` | Not offered | Reports refused: `SectionPermissionMiddleware` | To the requester and Cc addresses of the ticket; watchers are checked again per message: `user_can_view_ticket` |
| Internal notes | Left out: `build_conversation(include_internal=False)` | Left out: `visible_comments` | Not offered | Left out: `visible_comments` | Not offered | Service report doesn't read comments: `presentation.build` | Not sent to customers: `user_can_see_comment`, `ticket_reply` |
| Time entries | Not shown | Blank: `STAFF_ONLY_TICKET_CONTEXT` | Not offered | Time endpoint refused, totals 0, no contract: `_serialize_ticket` | Not offered | Payroll export refused; see *billed work* below | Not included |
| Expenses and receipts | Not shown | Blank: `STAFF_ONLY_TICKET_CONTEXT` | Not offered | Billing endpoint refused | Not offered | Receipt file refused: `_ticket_expense_receipt` | Not included |
| Attachments | Public ones: `customer_visible_attachments` | Public ones: `visible_attachments` | Not offered | Not offered | Not offered | `/media/` refuses internal files, files on internal notes and other customers' files: `_ticket_attachment` | Only files the technician attaches to that reply: `send_threaded_reply` |
| Search | No ticket search; articles follow `portal_kb_queryset` | Subject, number and description of readable tickets; comments aren't searched: `global_search` | Documents match the text the reader may see: `ReaderTextSearchFilter` | Same ticket rule and fields | Lists are scoped: `_scoped` | Not applicable | Not applicable |
| AI notes (OPTIONAL AI) | Not shown | Blank; needs staff plus AI access at the customer: `has_capability` | Not offered | Checklist and AI endpoints refused | Not offered | Sentiment and AI reports refused | Not included. A draft is sent only as the reply a technician posts |
| RMM details | Not shown, also not to co-managed users: `ASSET_VIEW_FIELDS` | RMM pages refused: `STAFF_ONLY_PREFIXES`; not on asset pages or in search | Not offered | Not offered to portal users | Not offered | RMM exports refused | Not included |

## Tests per row

| Data | Tests |
|---|---|
| Tickets | `psa/tests/test_customer_visibility_matrix.py` (`PortalTests`, `MobileTests`), `portal/tests_authz.py` (`PortalTicketAudienceTests`), `portal/tests_portal_access.py` (`PortalRoleMatrixTests`), `portal/tests_dashboard_locations.py` |
| Internal notes | `portal/tests.py` (`PortalConversationPrivacyTests`), `psa/tests/test_internal_ticket_visibility.py`, `psa/tests/test_authz_ops.py` (watcher e-mail), `psa/tests/test_ticket_cc_secure.py`, matrix file (`OutgoingMailTests`, `InvoiceTests`) |
| Time, expenses | `psa/tests/test_customer_on_staff_ticket_page.py`, `api_mobile/tests_authz_tech.py`, matrix file (`MobileTests`, `StoredFileTests`, `StaffPageTests`) |
| Attachments | `portal/tests.py` (`PortalConversationPrivacyTests`), matrix file (`StoredFileTests`) |
| Search | `core/tests/test_search_fulltext.py` (`PermissionTests`), `core/tests/test_search_permissions.py`, `api/tests_document_search.py`, matrix file (`StaffPageTests`, `MobileTests`) |
| AI notes | Matrix file: a stored AI suggestion and a sentiment result are absent from each customer page it opens |
| RMM details | `integrations/tests_rmm_scope.py`, `integrations/tests_rmm_association.py`, matrix file (`PortalTests`) |
| REST and GraphQL offer no such data | Matrix file (`ApiSurfaceTests`), `api/tests_graphql_tenancy.py` |
| Co-managed IT | `portal/tests_comanaged.py`, matrix file |

## Staff

| Reader | Reach |
|---|---|
| Superuser | Every customer |
| Technician with a global role | The customers in their client scope, with that role's permissions |
| Technician with memberships | The customers of those memberships, each with its own role |
| Technician in an access group | The group's customers, with the group's role |
| Staff account without any grant | No customer data |

The web uses `filter_by_org_perm` with *view tickets*; the mobile app applies the
same limit through `ticket_reach` and shows no more than the web does. Internal
notes need *view internal notes* at the ticket's customer: `can_see_internal`.
Ticket AI and RMM actions also need a technician access assignment there.
`ApiSurfaceTests`, `StaffPageTests` and `MobileTests` cover a technician limited to
one customer by client scope and one limited by membership.

## Exceptions to know

- **Closing a ticket publishes its resolution.** The resolution summary is posted as
  a public comment, so write it for the customer.
- **Billed work carries the time note.** The text of an automatic time line on an
  invoice is the technician's time note (`psa/billing/invoicing.py`). The customer's
  billing contacts, anyone the invoice is e-mailed to and anyone holding its link can
  read it. Edit the line before sending if needed. Notes on time that isn't invoiced
  stay with staff.
- **An invoiced ticket that isn't shared** appears on the invoice by number and
  hours, without its subject.
- **Links.** Quote, invoice, contract, secure-message and document share links open
  for whoever holds the link, within the limits set on each.
- **Change orders** in the portal, with their prices, are visible to the customer's
  portal members, not only billing contacts. Cost and margin aren't included.
- **REST API keys.** A customer user whose role holds *API access* gets assets,
  contacts, documents and hardware records of their own customer through a key,
  including the notes and custom fields on assets and contacts. Customer 360
  records refuse customer users. Leave that permission off unless you want it.
- **GraphQL** shows the members of the caller's own customers: name, e-mail and last
  sign-in.
- **Audit log.** A customer administrator without the portal can open their own
  customer's audit log: who did what and when, with names of records but without
  what was typed into forms.
- **Outsourcing partners.** A ticket shared with an accepted partner sends that
  partner its public comments; internal notes are skipped.
- **Push notifications** go to the assigned technician through Expo's relay and hold
  up to 160 characters of the comment, internal ones included.
- **Host administrators** with the database and its keys, and anyone holding a
  backup and its key, are outside every rule on this page.

## Not covered

No test drives a real mail server, a real RMM or a live AI provider, and none reads
the text of a rendered PDF: the invoice check reads the data the PDF is built from.
Custom roles can grant a customer user more than the built-in ones; review them
under **Administration → Users & Access → Roles**.
