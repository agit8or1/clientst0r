# Demo instance for documentation media

Everything in this directory exists to produce the screenshots in
[`docs/screenshots.md`](../../docs/screenshots.md) and the walkthrough video,
against a **real running Clientst0r** that contains only invented data.

Nothing here is imported by the application at runtime. No app, no settings
module and no management command references it; it only runs when you invoke it.

## What it guarantees

- The database is a throwaway SQLite file under `$DEMO_DIR` — never the
  configured MariaDB.
- The deployment's `.env` is never read: `demo_settings.py` disables
  `load_dotenv()` before importing the project settings and supplies throwaway
  values for `SECRET_KEY`, `API_KEY_SECRET` and `APP_MASTER_KEY`, so no real
  database credential, encryption key or AI provider key reaches the demo.
- `MEDIA_ROOT`, `STATIC_ROOT` and `UPLOAD_ROOT` are under `$DEMO_DIR`, so
  nothing writes into a deployed tree, and logging goes to the console instead
  of `/var/log/itdocs`.
- Email uses the in-memory backend, so seeding cannot send anything.
- The AI gateway key pair lives in `$DEMO_DIR/ai-gateway/` (`AI_GATEWAY_KEY_DIR`),
  not the deployment's `~/.config/clientst0r/ai-gateway/`. The demo's model
  profiles hold sealed placeholder strings, never a provider key, and nothing
  calls a model.
- The demo RMM connection and its ticket-rmm-v1 pairing are rows written
  directly: an invented `.example` host, placeholder secrets, sync off and a
  cached capabilities document. No step calls the RMM. Don't run the scheduler
  (`poll_analysis_jobs`) against the demo: it would try to re-check the
  pairing (and fail, since the host doesn't exist).
- `seed_operations` fills the operations pages: RMM alerts on the Ridgeline fixture,
  one website monitor down, backup monitoring (an inactive PBS connection and a
  restic push connection with jobs, runs, repositories and alerts), licensing
  subscriptions, a 'Service Desk' wallboard and API access rules with a trusted
  proxy (the global modes stay Unrestricted). Every connection is inactive with an
  invented `.example` host, so nothing polls. After seeding, `setup_demo.py` runs the
  app's own `compute_health_scores`, `run_advisor` and `events_tick` so the health,
  advisor and event pages have derived data.
- `setup_demo.py`, `seed_demo.py` and `seed_portal.py` require the SQLite database
  `$DEMO_DIR/demo.sqlite3` before migration or seeding. The database and
  `ai-gateway` entries must not be symbolic links. Use a private demo directory.
  `scripts/capture_screenshots.py` also checks that its database looks like a demo one.

## Requirements

The project's own Python environment, plus the `playwright` Python package and
its Chromium build for capturing (`pip install playwright && playwright install
chromium`, or a user-site install added to `PYTHONPATH`). Don't install it into
a production virtualenv.

## Regenerating the media

One command builds (with `--rebuild`), serves, captures every manifest entry
into `docs/images/github`, rebuilds `docs/screenshots.md` and stops the
server:

```bash
DEMO_DIR=/var/tmp/clientst0r-demo DEMO_PORT=8099 \
  bash scripts/demo/recapture.sh --rebuild            # everything, from scratch
DEMO_DIR=/var/tmp/clientst0r-demo DEMO_PORT=8099 \
  bash scripts/demo/recapture.sh ticket-queue-dark   # just these entries
```

`scripts/demo/recapture_dashboard.sh` (same `DEMO_DIR` / `DEMO_PORT`) retakes only the images that show the
dashboard, from both the gallery manifest and the guide manifest, and rebuilds `docs/screenshots.md` and the
guide figure blocks. It reuses a demo server already running on `DEMO_PORT`, or starts one for the run.

`PYTHON` picks the interpreter (default `venv/bin/python`) and
`PLAYWRIGHT_PYTHONPATH` adds a directory holding the `playwright` package when
it is not installed in that interpreter. `--walkthrough DIR` also records the
walkthrough and copies the GIF, poster, transcript and captions into place.
A rebuild takes a while (the migrations and the hardware catalog import);
copy `$DEMO_DIR/demo.sqlite3` aside afterwards if you will capture more than
once, because captures record recent pages and switch themes in it.

The steps it runs, by hand:

```bash
export DEMO_DIR=/var/tmp/clientst0r-demo     # start from an empty directory
export PYTHONPATH=scripts/demo:.

# 1. Build the isolated instance (schema + the whole fictitious dataset).
python scripts/demo/setup_demo.py

# 2. Serve it on a port nothing else uses. The two AXES_* variables make
#    Settings → Security show its "Set by environment" badges. DEMO_PORT
#    (default 8099) must match the port, for CSRF.
AXES_COOLOFF_TIME=1 AXES_FAILURE_LIMIT=5 \
  python manage.py runserver 127.0.0.1:8099 --settings=demo_settings --noreload

# 3. Capture. Themes are switched through the application's own toggle.
#    On another port: DEMO_PORT=8097 … --base http://127.0.0.1:8097
python scripts/capture_screenshots.py --out docs/images/github
python scripts/build_gallery.py

# 4. Record the walkthrough (writes MP4 + poster + transcript + captions).
python scripts/capture_walkthrough.py --out /var/tmp/clientst0r-media
```

Some dates in the dataset are relative to the moment it is built (SLA timers,
appointments, review dates), so build and capture in one sitting.

Manifest entries (`scripts/screenshot_manifest.json`) can also:

- capture **signed out** with `"user": ""` (the page a secure-message
  recipient sees);
- set **SystemSetting** fields for one pass with `"system_settings": {…}`
  (e.g. `latest_release_version` for the update badge); the old values are
  restored afterwards;
- crop to an element with `"selector"`, widen upwards with `"extend_up"`, cap
  the height with `"max_h"`, and with `"tight": true` crop horizontally to the
  element too (a narrow side card);
- run `"actions"` (fill, check, select, click, press, type, hover, wait_for)
  first; nothing is submitted. `"keep_open": true` keeps a menu, flyout or
  the palette an action opened, and `"viewport_only": true` photographs the
  window as it is (no crop);
- set `"width"` / `"height"` for the window (the phone views use 390 x 844)
  and `"local_storage"` for per-viewer preferences read on load, such as
  `{"appnav.rail": "1"}` for the icon rail.

- draw **numbered callouts** with `"annotate": [{"selector": …, "note": …}]`
  (Playwright selectors, so `:has-text()` works). The capture fails if a target
  is missing or falls outside the cropped image;
- rewrite visible text with `"text_replace": [[regex, replacement], …]`, e.g. the
  demo checkout's branch name on the version line.

### Annotated screenshots in the guides

`scripts/guide_screenshots.json` holds the annotated captures the guides embed
(in `docs/images/guides/`). Each guide marks a spot with
`<!-- guide-figure: NAME -->` … `<!-- /guide-figure -->`, and
`scripts/guide_figures.py` fills it with the image and a numbered legend taken
from the manifest's notes, so the numbers on the image and in the text always
match. `core.tests.test_guides` fails when a block is out of date.

```bash
python scripts/capture_screenshots.py --manifest scripts/guide_screenshots.json --out docs/images/guides
python scripts/guide_figures.py
```

Absolute links a page prints with the capture address (`http://127.0.0.1:<port>`)
are shown with the demo's documented host, `https://desk.beaconmanaged.example`.

Hardware artwork in `docs/images/hardware/` is the application's own SVG export
(`/hardware/devices/<id>/art/front.svg`, `/hardware/racks/<id>/front.svg`) from
this instance, with scripts, event handlers, links and external references
stripped.

`$DEMO_DIR` is deliberately outside the repository: raw captures, the SQLite
file and the browser profile must not be committed.

## The dataset

`setup_demo.py` runs the application's own seed commands (`seed_demo_data`,
`psa_seed_defaults`, `seed_pci_dss`, `seed_hipaa`, `readiness_seed_samples`,
`psa_seed_portal_requests`, `import_hardware_catalog`, `seed_hardware_demo`)
around `seed_demo.py` and `seed_compliance.py`. After the hardware demo it runs
`psa_seed_sample_conversations --org-map …` and `seed_module_samples
--customers … --msp … --techs … --owner …` pointed at this instance's own
customers (`CONVERSATION_ORG_MAP`, `MODULE_SAMPLE_OPTIONS` in `seed_demo.py`),
then the late steps listed below. `HARDWARE_CATALOG_SOURCE=<devicetype-library
checkout>` reuses an existing checkout instead of cloning; the catalog import
takes a while.

`seed_demo.py` creates one MSP tenant (**Beacon Managed IT**) and four client
tenants — Northwind Logistics, Ridgeline Dental Group, Harbor Point Credit Union
and Cascade Manufacturing — with assets, documentation, runbooks, credentials,
tickets with time and SLA state, contracts, quotes, invoices, a project plan
with dependencies, a rack elevation, IPAM and monitors. It also fills the newer
screens: a technician's My Work queues (running timer, customer replies,
waiting queues, a pending approval, an internal-note draft), document version
history, drafts, an archived page, template drift and zero-result searches for
KB analytics, two readiness standards with a mix of met and unmet requirements
and an audited exception, a portal customer user with a submitted guided
request, and run history for the built-in scheduler. Individual steps can be
re-run by name: `python scripts/demo/seed_demo.py seed_my_work`.

The late steps fill the 3.17.646–658 screens: `seed_rack_artwork` (Rack A from
catalog artwork), `seed_named_approvers` (named approvers on two portal
request types and a submitted access request waiting for one),
`seed_readiness_custom_fields` (asset custom fields used as a readiness
requirement), `seed_secure_link` (a secure-message link with a fixed,
documented token for the signed-out shot), `seed_ticket_ai` (OPTIONAL AI:
two model profiles with sealed placeholders, a Northwind AI policy and
L1/L2 technician access), `seed_superuser_approval` (a second superuser, the
policy on and one grant waiting), `seed_rmm_fixture` (a Tactical RMM connection
for Ridgeline that never syncs, with the server it reports) and `seed_rmm_pairing`
(that connection paired for ticket-rmm-v1 with cached capabilities, L2 access
for demo.tech at Ridgeline, and a workstation ticket with a sent handoff, a
completed read-only diagnostic and a fix referral approved in the RMM), then
`seed_navigation` (five starred pages and a recent-pages trail for demo.tech,
for the top bar's Favorites and Recent menus).

`seed_compliance.py` enrols two clients in the compliance frameworks and answers
the controls in a weighted spread.

`seed_c360.py` fills Northwind Logistics' Customer 360 tabs for the
`guide-c360-*` figures: profile and contact roles, a support policy with two
versions, critical instructions and a checklist rule, a ticket from a
non-authorized requester, a facility, vendor accounts, a domain with discovery
observations produced by in-process fakes (nothing is looked up), a cloud
service, security controls, backup and DR plans with a restore test, an
unsupported server and roadmap items with budget lines. It is idempotent and
runs only against the demo database. `demo_settings.py` stops treating
`.example` as an internal name so the demo domain reads like a public one.

`seed_si.py` (after `seed_c360.py`) adds what `scripts/ux/si_acceptance.py`
checks: communication rules and preferences, a ticket with a branching
checklist, a laptop standard with a conflicting quote and requisition, and a
technician (demo.cmorgan) whose client scope is two customers. Idempotent,
demo database only.

`seed_service_quality.py` (after `seed_si.py`) adds closure requirements, a few
weeks of reply checks and built-in (non-AI) response reviews for the
communication quality report, and a prepared onsite visit. `seed_ai_fixture.py`
(last) turns on the Service Intelligence AI switches for Northwind and writes
the AI outputs shown in the README through the real pipeline with the provider
call replaced by a fixed answer: every output names itself "Demo fixture (no
model called)" and no AI provider is contacted. Both are idempotent and refuse
to run outside the demo database.

`seed_tea.py` (in the late list) turns Threat & Exposure on and gives the four client customers control
answers at three points in time, scored by the app's own engine, plus internet-facing services, assessments, an
accepted risk and the findings the app generates from them, for the `guide-tea-dashboard` figure. Cascade
Manufacturing keeps too few answers and shows "Insufficient data". Idempotent, demo database only.

The feature demonstrations are recorded from the beat files in
`feature_videos/`:

    python scripts/capture_walkthrough.py --script scripts/demo/feature_videos/ai-assist.json \
        --name clientst0r-demo-ai-assist --out _media_out/videos

Every organization, person, hostname, address, IP and credential in it is
invented. Domains use the reserved `.example` TLD (the sample records from
`seed_demo_data`, kept in the Beacon tenant, use `.demo`) and addresses are
RFC 1918. Vault entries hold placeholder strings — and the application never renders a
secret into a list or a ticket in any case, so no screenshot needs masking.
