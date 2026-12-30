# Frequently Asked Questions

## General

**Is Clientst0r open source?**
Yes. Clientst0r is MIT-licensed. Every first-party feature works on a self-hosted install
with no paid tier, seat limit or licence key.

**Is Clientst0r self-hosted?**
Yes. Clientst0r is self-hosted software that you run on infrastructure you control. There
is no public demo instance. Optional managed hosting and commercial support are offered
separately by [MSP Reboot](https://mspreboot.com) for teams that would rather not run it
themselves; they are not required to use any feature.

**Who should use Clientst0r?**
Managed service providers and IT teams who want client documentation, credentials,
assets and a service desk in one system, on their own server.

**Can I move my data from IT Glue or Hudu?**
Partly. The built-in importers (**Administration → Maintenance → Data Import**, `/imports/`) connect to the IT Glue or Hudu API
and bring over assets, passwords and documents, each into the client its source record
belongs to. Contacts, locations and networks are not imported yet (CSV import covers
contacts). A dry run is on by default and writes nothing; a job reports "Completed" only
when nothing failed, and rollback keeps anything edited since the import. Review the result
before switching over. See [Importing from IT Glue](importing-from-it-glue.md)
and [Importing from Hudu](importing-from-hudu.md).

## Installation

**What are the system requirements?**
Either Docker Engine 24.0+ with the Compose v2 plugin, or Ubuntu 20.04+ / Debian 11+ with
2 GB RAM (4 GB recommended) and 10 GB free disk for the native installer, which sets up
Python 3.12, MariaDB, Gunicorn and the systemd units.

**How do I install Clientst0r?**

Docker:
```bash
git clone https://github.com/agit8or1/clientst0r.git
cd clientst0r
cp .env.example .env   # set SECRET_KEY, DB_PASSWORD, DB_ROOT_PASSWORD, APP_MASTER_KEY
docker compose up -d
```

Native install on Ubuntu or Debian:
```bash
git clone https://github.com/agit8or1/clientst0r.git && cd clientst0r && bash install.sh
```

See the [README](../README.md#quick-start), [INSTALL.md](../INSTALL.md) and
[docker.md](docker.md).

**Can I update without SSH?**
Yes, on native installs. Go to **Administration → System → System Updates** (`/core/settings/updates/`), click
*Check now*, then the *Install* button beside the version on offer; you review the version before it installs.
The release channel (Official release, or Preview / testing for the newest commit on main) decides what is
recommended; saving the channel never installs anything. The web service is reloaded gracefully. Docker installs
update with `docker compose pull && docker compose up -d`. The page also keeps pre-upgrade backups under *Backups and rollback*; a rollback restores the database, files and code
of a backup, and everything changed since is lost. Take your own backup first. The numbers in the screenshot match the list under it. Every screenshot is a capture of the
application against a demo database; the customers and people in it are invented.

<!-- guide-figure: guide-x1-faq-updates -->
![System Updates: the installed version, the release channel, Check now and the list of available versions](images/guides/guide-x1-faq-updates.png "Administration, System, System Updates.")

1. The release channel: Official release (signed, published releases) or Preview / testing (newest commit on main). Saving never installs anything.
2. Whether you are up to date, when it last checked, and Check now.
3. Available Versions: expand Show all versions to review and install any release or the head of main.
<!-- /guide-figure -->

**Do I need to set up cron jobs?**
No. Since v3.17.599 every periodic job (recurring invoices, email-to-ticket polling,
recurring tickets, contract renewals, SLA checks, reminders and the rest) runs from the
built-in scheduler. You can see each job's last run and last error, and turn jobs on or
off, at **Administration → Automation → Task Scheduler** (`/core/settings/scheduler/`). Native installs drive it with
`clientst0r-scheduler.timer`; Docker installs run a `scheduler` service.

## Users and access

**What is the difference between MSP staff and customer users?**
MSP staff are superusers or users whose **User Type** is *Staff* (Administration → Users & Access →
Users → Edit). They work across every customer. Everyone else is a customer user: they
see only the customers they are a member of, only tickets marked as visible to the client,
and no internal notes or internal attachments. If your technicians were set up as ordinary
members of customer organizations, change their User Type to Staff. Staff users can be
assigned tickets, projects and recurring work for any customer.

**Do role permissions control what people can see?**
Yes. **View passwords**, **View documents** and **View assets** (contacts follow View
assets) are enforced everywhere those records appear, including search, the APIs, the
mobile app and the browser extension. **View files** (attachments and their downloads),
**View monitors** (everything under Monitoring: website and WAN monitors, expirations,
racks, IPAM, VLANs, closets, patch panels) and **View integrations** (every connection
page, RMM devices, alerts and software, synced PSA companies and contacts) are enforced
the same way since v3.17.664. On upgrade, every existing role gets View
monitors and View integrations switched on, because before they were enforced every role
could open those pages; untick them afterwards to restrict a role.

## Features

**Does Clientst0r support multiple organizations?**
Yes. Every asset, document, credential, location and ticket belongs to an organization,
and customer users are limited to their own organizations.

**Does Clientst0r support SSO?**
Azure AD / Microsoft Entra ID single sign-on is supported, and so is LDAP / Active Directory
sign-in (Administration → Users & Access → Directory Services, with a Test connection button). LDAP needs the optional
`django-auth-ldap` and `python-ldap` packages from `requirements-optional.txt`. Local
accounts keep working alongside it. OIDC sign-in for MSP staff is
available and was checked live with Keycloak: see [OIDC_SSO.md](OIDC_SSO.md). SAML is not available.

**Is 2FA supported?**
Yes. TOTP 2FA is enforced for every account by default. It is set install-wide with
**Require 2FA** in Administration → Security → Security Settings; a `REQUIRE_2FA` environment variable, if set,
overrides that and locks the field. LDAP users follow the same rule. Users who sign in
through Azure AD / Entra ID SSO skip the local 2FA prompt, so enforce MFA in Entra ID for
them.

**Where do session, lockout and password-policy settings come from?**
Administration → Security → Security Settings, since v3.17.610. An environment variable such as
`SESSION_IDLE_TIMEOUT`, `AXES_COOLOFF_TIME` or `PASSWORD_MIN_LENGTH` wins when it is set,
and the field then shows "set by environment".

**Are stored credentials encrypted?**
Yes. Vault entries and every other stored secret (integration, SMTP/SMS, directory and
webhook credentials and the like) are encrypted with AES-256-GCM; tokens the app only
compares are stored as hashes. `python manage.py rotate_encryption_key` rotates the master
key and `python manage.py check_secrets_storage` reports anything stored unprotected. See
[SECURITY.md](../SECURITY.md#secrets-management).

**What PSA integrations are available?**
ConnectWise Manage, Autotask, HaloPSA, Kaseya BMS, Syncro, Freshservice, Zendesk and
ITFlow. Clientst0r also has its own built-in service desk (off until an administrator turns
on `psa_enabled`).

**Where does a technician start the day?**
**My Work** (`/psa/my-work/`, first item in the sidebar's My Work section): open tickets in SLA order,
running timers, tickets where the customer replied, waiting queues, pending approvals and
appointments.

**Can customers request services themselves?**
Yes. Portal users get **Request a service**: they pick an item from the service catalog,
answer a guided form, see knowledge-base articles that might already help, and submit. The
request becomes a ticket routed to the right queue, and can ask the customer's admin for
approval. Mark catalog items as visible in the portal to offer them.

**Does Clientst0r alert me when a website goes down?**
Yes. With "notify on down" on, a monitor emails superusers and the customer's admins once
after two failed checks in a row and once when it recovers, and fires `monitor.down` /
`monitor.up` webhooks.

**Are AI features required?**
No. AI-assisted features are optional. Nothing calls an AI provider until you configure
one. Documentation AI and receipt scanning can use Anthropic, OpenAI, Moonshot, MiniMax or
a local Ollama model; Ticket AI Assist (OPTIONAL AI) uses Anthropic, OpenAI or an approved
on-premises Ollama, through model profiles under **Administration → AI Configuration → Ticket AI models**. The
service desk AI, documentation AI and vehicle receipt scanning are additionally gated by
`psa_ai_enabled`, which is off by default, and ticket AI also needs a technician access
preset at each customer. See [TECHNICIAN_ACCESS.md](TECHNICIAN_ACCESS.md).

**How do I send a customer a password without leaving it in the ticket?**
Tick *Email this reply*, open **Add a secure message** and type it. It is stored encrypted
and e-mailed to the requester as a one-time link (expiring after 1, 3 or 7 days); the ticket
only shows whether it was opened. It can't be combined with Cc. See
[CLIENT_DATA_PROTECTION.md](CLIENT_DATA_PROTECTION.md#a-secret-sent-with-a-ticket-reply).

**Can I copy other people on ticket replies?**
Yes. The ticket's *Copied on replies (Cc)* card holds the list; people the customer copied
on their e-mail are added automatically, and the reply box shows the Cc field whenever
*Email this reply* is ticked. On an existing ticket this counts only when the sender
is already on it: the requester, the contact, someone copied, or an account that may open the ticket.

**Does Clientst0r work with my RMM from a ticket?**
The ticket's Asset card shows what each connected RMM last reported about the ticket's
asset (technicians only), with a link to the device in the RMM's console where the
connection has one. From v3.17.658, an RMM that implements the ticket-rmm-v1 contract can
also be paired to a single-customer connection; technicians whose access preset allows it
can then send the RMM a redacted handoff, run a read-only diagnostic it offers, launch a
view or control session, or refer a fix for the RMM to approve and run. Clientst0r never
sends commands to devices itself. See
[CLIENT_DATA_PROTECTION.md](CLIENT_DATA_PROTECTION.md#rmm-pairing-and-ticket-actions).

**Can one administrator make someone a superuser alone?**
Not if **Administration → Security → Superuser Approval** is on: a second administrator has to
approve each grant. It is off by default and needs two eligible administrators to turn on.
Grants made from the server's shell are recorded and announced. See
[CLIENT_DATA_PROTECTION.md](CLIENT_DATA_PROTECTION.md#granting-superuser).
