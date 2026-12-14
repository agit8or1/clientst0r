# Phase 119 — threat intelligence source matrix

Checked 2026-12-12 from this host. Each fact carries how it was confirmed:
- **[live]**: a real request from this host returned the stated response.
- **[doc]**: read on the official page cited.
- **[search]**: a search result quoting an official page that could not be loaded directly.
- **unverified**: not confirmed. Agents must re-check these before relying on them.

Nothing here has been built yet. 118.25 downloads nothing (AUDIT section B). Each source gets one fetcher in
`threat_exposure/feeds/` (119.6, 119.7, 119.8) behind `IntelSource.enabled`, which defaults to off. Turning a
source on is the administrator's consent to that outbound traffic.

## Rules every fetcher follows

- **Shared client.** Use the safe outbound client from 119.4: bounded timeout, at most 3 retries with exponential
  backoff and jitter, `Retry-After` honoured, a per-source rate limit, redirects re-checked against the allowed
  host, and no calls while a page renders.
- **Clear errors.** Some sites answer automated clients with 403 (cisa.gov except the KEV JSON, cisco.com, Talos)
  or time out (sophos.com). A fetch that fails records the HTTP status and error on `IntelFetchRun` and on the
  source health line. It never retries hard.
- **Configurable User-Agent.** The default is `Clientst0r/<version> (+self-hosted)` with no user or company
  details. SANS ISC asks for contact details in the User-Agent. The administrator may enter them on that source;
  they are never hard-coded and never filled from user data.
- **Checkpoint.** Each source stores its own incremental cursor (last-modified, delta position, ETag) in
  `IntelSource.checkpoint`. A run is idempotent: running it twice adds nothing.
- **Attribution.** Each source's attribution text is shown on the Intelligence Sources page and on every advisory
  that source supplied. NVD's notice is mandatory (below).
- **News is metadata only.** Store the headline, the feed's own excerpt (sanitized, at most 500 characters), the
  publication and update times, the link and the source. No full article. The link always goes to the original.
  Every news source checked is all-rights-reserved or non-commercial, so this is the safe minimum.

## Core vulnerability sources (free; no paid subscription needed)

| # | Source | Endpoint and type | Licence / terms | Auth | Rate limit | Incremental mechanism | Stores | Id |
|---|---|---|---|---|---|---|---|---|
| 1 | CISA Known Exploited Vulnerabilities | JSON `https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json` [live: 200, catalogVersion 2026.12.11, 1826 entries]; CSV `.../csv/known_exploited_vulnerabilities.csv`; schema `.../feeds/known_exploited_vulnerabilities_schema.json` [doc https://www.cisa.gov/known-exploited-vulnerabilities-catalog] | CC0 1.0. CISA logo and DHS seal not to be used and no endorsement implied [doc https://www.cisa.gov/sites/default/files/licenses/kev/license.txt] | none | none published | None. Download the whole file; compare `catalogVersion` / `dateReleased`; per entry `dateAdded`. Poll every 6 h. | `Threat` KEV fields: listed, dateAdded, dueDate, knownRansomwareCampaignUse, required action, notes | 119.6 |
| 2 | NIST NVD CVE API 2.0 | `https://services.nvd.nist.gov/rest/json/cves/2.0` [live]; change history `https://services.nvd.nist.gov/rest/json/cvehistory/2.0` [live] | Applications must show prominently: *"This product uses data from the NVD API but is not endorsed or certified by the NVD."* Do not imply endorsement; do not attribute modified data to NVD [search, citing https://nvd.nist.gov/developers/terms-of-use] | Optional free API key (https://nvd.nist.gov/developers/request-an-api-key). The header name `apiKey` is unverified on the official page. | 5 requests / rolling 30 s without a key, 50 with a key [search, citing https://nvd.nist.gov/developers/start-here]; `resultsPerPage` at most 2000 (history 5000) [live] | `lastModStartDate` + `lastModEndDate` (sent as a pair, range at most 120 days [live]); `startIndex` paging; poll no more than every 2 h [search] | Advisory (source nvd): CVSS v2 / v3.x / v4 with vectors, CWE, CPE configurations into `AdvisoryAffected`, references, published / lastModified, vulnStatus (Rejected → withdrawn) | 119.6 |
| 3 | CVE List (CVEProject/cvelistV5) | `https://github.com/CVEProject/cvelistV5`: CVE JSON 5.x. Daily baseline release zip `YYYY-MM-DD_all_CVEs_at_midnight.zip`, hourly `..._delta_CVEs_at_HH00Z.zip`, `cves/deltaLog.json` (30 days) [doc] | CVE Program Terms of Use: perpetual, royalty-free, reproduce MITRE's copyright notice, do not modify CVE itself [search https://spdx.org/licenses/cve-tou.html; the live https://www.cve.org/Legal/TermsOfUse needs JavaScript: unverified] | none (GitHub release downloads) | GitHub's limits for unauthenticated release downloads: unverified | Hourly delta zips or `deltaLog.json`. Optional: NVD already republishes the CVE records; enable for CNA data and ADP containers without NVD's delay. | Advisory (source cve): CNA affected product/version data, ADP containers (CISA Vulnrichment arrives here too), rejected state | 119.6 |
| 4 | FIRST EPSS | API `https://api.first.org/data/v1/epss` (JSON; `cve`, `date`, `days`, `epss-gt`, `percentile-gt`, `scope=time-series`, `limit`/`offset`; a page is capped at 10,000 [live]) [doc https://api.first.org/epss/]. Daily bulk CSV `https://epss.empiricalsecurity.com/epss_scores-current.csv.gz` (302 to dated file; first line `#model_version:...,score_date:...`) [live; doc https://www.first.org/epss/data] | No formal licence; "published freely", attribution requested [doc https://www.first.org/epss/faq]. Commercial use is not addressed (unverified). | none | not published (unverified). FIRST says the API is for single or small-batch lookups, so use the CSV for sync. | Daily CSV after about 13:30 UTC [doc faq]; store model version and score date | `Threat.epss_probability`, `epss_percentile`, `epss_date`, plus a material-change rule (119.12: an EPSS change above a configured threshold triggers reassessment) | 119.6 |
| 5 | CISA Vulnrichment | `https://github.com/cisagov/vulnrichment` JSON files `YYYY/NNxxx/CVE-….json`; the same data also sits in the cvelistV5 ADP container [doc] | CC0-1.0 [doc] | none | git / GitHub limits | git pull, or read the ADP container from cvelistV5 (source 3) to avoid a second sync | SSVC decision points (Exploitation, Automatable, Technical Impact), KEV block, CWE and CVSS where the CNA gave none. CPE added only until 2024-12-10. A CNA value takes precedence over CISA's. | 119.6 |
| 6 | OSV.dev | API `https://api.osv.dev/v1/` (`/query`, `/querybatch`, `/vulns/{id}`) [live; doc https://google.github.io/osv.dev/api/]. Bulk `https://storage.googleapis.com/osv-vulnerabilities/all.zip`, `<ECOSYSTEM>/all.zip`, `ecosystems.txt` [doc https://google.github.io/osv.dev/data/] | **Per source** [doc]: CC-BY 4.0 (GHSA, PyPI, Go, Debian, Red Hat, SUSE, Android, NVD-derived), CC0 (RustSec and others), MIT, Apache-2.0, CC-BY-SA 4.0 (Ubuntu, Alpine). **Chainguard/Wolfi is CC-BY-NC-ND 4.0: excluded by default.** | none | "no limits on the API"; 32 MiB per response on HTTP/1.1 [doc] | `modified_id.csv` (top level and per ecosystem, newest first) [doc]. **Use bulk download, never `/query` with customer package lists** (no inventory leaves the install). | Advisory (source osv): purl-based affected ranges (introduced / fixed / last_affected) in `AdvisoryAffected`, aliases (CVE ↔ GHSA), ecosystem; licence of each record stored with it | 119.7 |
| 7 | GitHub Advisory Database | REST `GET https://api.github.com/advisories` (filters `type`, `ecosystem`, `cve_id`, `modified`, `is_withdrawn`, `sort=updated`; `per_page` up to 100, cursor paging) [doc https://docs.github.com/en/rest/security-advisories/global-advisories]; repo `https://github.com/github/advisory-database` (OSV format) [doc] | CC-BY 4.0 (repo) [doc] | Optional token | 60 requests / h per IP without auth [live `x-ratelimit-limit: 60`], 5000 / h with a token [doc https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api] | Without a token, use the repo (git pull) or the OSV bulk export, which already contains GHSA. REST only with a token, `modified` cursor. | Advisory (source ghsa): reviewed advisories, withdrawn flag, CWE, EPSS fields, package ranges | 119.7 |
| 8 | Microsoft Security Response Center | CVRF v3: list `https://api.msrc.microsoft.com/cvrf/v3.0/updates`, documents `.../cvrf/v3.0/cvrf/{YYYY-Mon}` (XML or JSON) [live: 200 without a key]. CSAF: `https://msrc.microsoft.com/csaf/provider-metadata.json` (role csaf_provider), `/csaf/advisories`, `/csaf/vex`, each with `index.txt` and `changes.csv`; OpenPGP-signed, fingerprint 7BF8E0B9678F6599A6D0299F6332930CE9D13EF9 [live]. RSS `https://api.msrc.microsoft.com/update-guide/rss` [live] | API terms: unverified (SDK repo code is MIT) | none | unverified | CSAF `changes.csv` (newest first); CVRF monthly documents by `CurrentReleaseDate` | Advisory (source msrc): products, KB articles and **supersedence** into `PatchSupersedence`, fixed builds, exploitation flags ("Exploited: Yes"), VEX status (known_not_affected, fixed) | 119.7 |
| 9 | CERT-EU security advisories | RSS `https://cert.europa.eu/publications/security-advisories-rss` [live, text/xml]; a PDF per advisory; no JSON API [doc https://cert.europa.eu/publications/security-advisories] | CC BY 4.0 unless stated otherwise; credit CERT-EU and show changes; logos excluded [doc https://cert.europa.eu/legal-notice] | none | unverified | RSS guid / pubDate | Advisory (source cert_eu): title, summary, CVE ids parsed from the item, link (metadata; vendor details come from the vendor and NVD records) | 119.7 |
| 10 | CERT/CC Vulnerability Notes | JSON `https://www.kb.cert.org/vuls/api/{year}/summary/`, `/{year}/{month}/summary/`, `/{vuid}/`, `/{vuid}/csaf/` [live 200 without auth]; Atom `https://kb.cert.org/vuls/atomfeed/` [live] | unverified | none (the separate VINCE participant API needs a login and is not used) | unverified | Monthly summary, then fetch new or changed VU# notes; Atom for change signals | Advisory (source certcc): vendor status per note (affected / not affected / unknown), CVE ids, CSAF form | 119.7 |
| 11 | CSAF 2.0 / VEX providers (vendor advisories) | Discovery per OASIS CSAF 2.0 §7.3.1: the `CSAF:` line of security.txt, `https://<domain>/.well-known/csaf/provider-metadata.json`, or `csaf.data.security.<domain>`; distributions are directories (`index.txt`, `changes.csv`) or ROLIE feeds [doc https://docs.oasis-open.org/csaf/csaf/v2.0/os/csaf-v2.0-os.html]. Verified providers: Red Hat `https://security.access.redhat.com/data/csaf/v2/provider-metadata.json` [live], Siemens `https://cert-portal.siemens.com/productcert/csaf/provider-metadata.json` (ROLIE) [live], Cisco `https://www.cisco.com/.well-known/csaf/provider-metadata.json` (csaf_trusted_provider; curl 403, WebFetch works) [live], Microsoft (row 8). Aggregator: BSI lister `https://wid.cert-bund.de/.well-known/csaf-aggregator/aggregator.json` [live] | Per provider. Red Hat CC-BY 4.0 (via OSV's table); Siemens and Cisco unverified | none | per provider, unverified | `changes.csv` newest first, or ROLIE `updated` | Advisory per CSAF document, product tree into `AdvisoryAffected`, VEX product status, remediations (vendor fix, mitigation, workaround), revision history into `AdvisoryRevision`; OpenPGP signature checked when the provider publishes a key | 119.7 |
| 12 | Vendor PSIRT feeds without CSAF | Example verified: FortiGuard PSIRT RSS `https://filestore.fortinet.com/fortiguard/rss/ir.xml` [live 200]. Others are added per vendor in the inventory, each verified before it is added. | per vendor, unverified | per vendor | per vendor | RSS / Atom | Advisory (metadata plus CVE ids). Affected versions come from NVD / CSAF for the same CVE. Never parsed from free text into a confirmed range. | 119.7 |
| 13 | endoflife.date (product lifecycle) | API v1 `https://endoflife.date/api/v1/` (`/products`, `/products/{name}`, `/categories`, `/tags`) [live 200, schema 1.2.1]; README says "currently in Beta, breaking changes can happen" | MIT; product descriptions from Wikipedia under CC BY-SA 3.0 [doc https://github.com/endoflife-date/endoflife.date] | none observed | unverified | Full refresh daily (small) | `Product` lifecycle dates (release, active support, security support, EOL) via the catalog mapping (119.3). The beta API is pinned to v1, and a schema change fails the run visibly. | 119.7 |
| 14 | CISA advisories RSS (ICS and general) | `https://www.cisa.gov/cybersecurity-advisories/all.xml`, `.../ics-advisories.xml`, `.../ics-medical-advisories.xml` [doc https://www.cisa.gov/about/contact-us/subscribe-updates-cisa]; plain curl from this host got 403 (Akamai) | US government work (terms page not checked: unverified) | none | unverified | RSS | Advisory metadata, CVE ids | 119.7 |

## Security news and emerging threats (metadata only; 119.8)

Every feed URL below was reached on 2026-12-12 unless noted. Default trust "news" (lower than vendor or
government). Default polling is every 30 minutes, and never more often than the feed's `ttl`.

| Source | Feed URL | Check | Terms found |
|---|---|---|---|
| BleepingComputer | `https://www.bleepingcomputer.com/feed/` | 200 | terms page 403: unverified |
| The Hacker News | `https://feeds.feedburner.com/TheHackersNews` | 200 (linked from the site footer) | "All Rights Reserved"; no RSS terms [doc] |
| SecurityWeek | `https://www.securityweek.com/feed/` | 200 | terms URL 404: unverified |
| KrebsOnSecurity | `https://krebsonsecurity.com/feed/` | 200 | unverified |
| SANS Internet Storm Center | `https://isc.sans.edu/rssfeed.xml` (and `rssfeed_full.xml`, not used) | 200 | ISC data is CC BY-NC-SA 4.0; use to protect your own network is allowed, resale is not; a custom User-Agent with contact details is required; on 429 wait 5 minutes or honour Retry-After [doc https://isc.sans.edu/api/]. **Shipped disabled with a note**: the administrator enters the contact and accepts the terms. |
| Microsoft Security blog | `https://www.microsoft.com/en-us/security/blog/feed/` | 200 | site terms: "personal and non-commercial use"; nothing on RSS [doc https://www.microsoft.com/en-us/legal/terms-of-use] |
| Microsoft Threat Intelligence | `https://www.microsoft.com/en-us/security/blog/topic/threat-intelligence/feed/` | 200 | as above |
| Google Threat Intelligence / Mandiant | `https://feeds.feedburner.com/threatintelligence/pvexyqv7v0v` (the feed linked from cloud.google.com/blog/topics/threat-intelligence) | 200 | unverified |
| Cisco Talos | `https://blog.talosintelligence.com/rss/` | WebFetch ok; curl 403 (Cloudflare) | unverified |
| Palo Alto Unit 42 | `https://unit42.paloaltonetworks.com/feed/` | 200 | "personal and non-commercial internal use"; bots prohibited by the community rules; nothing on RSS [doc https://www.paloaltonetworks.com/legal-notices/terms-of-use] |
| FortiGuard Labs research | `https://feeds.fortinet.com/fortinet/blog/threat-research` | 200 | unverified |
| FortiGuard Threat Signal | `https://filestore.fortinet.com/fortiguard/rss/threatsignal.xml` | 200 | unverified |
| FortiGuard Outbreak Alerts | `https://filestore.fortinet.com/fortiguard/rss/outbreakalert.xml` | 200 | unverified |
| Sophos X-Ops / Sophos blog | `https://www.sophos.com/en-us/blog/feed` (the old news.sophos.com feed redirects here) | WebFetch ok; curl timed out | unverified |
| SentinelLabs | `https://www.sentinelone.com/labs/feed/` | 200 | unverified |
| CrowdStrike blog | `https://www.crowdstrike.com/en-us/blog/feed` | 200 | unverified |
| CERT organizations | CERT-EU (row 9), CERT/CC Atom (row 10), CISA RSS (row 14) | see above | see above |
| Custom feeds | any RSS / Atom URL an administrator adds (`threat_manage_intel_sources`), through the safe client and SSRF policy | — | the administrator is responsible for the terms |

**Built-in default state.** The vulnerability sources in rows 1, 2, 4, 5, 6 (bulk), 8 and 13 are proposed as the
"recommended" set, and the source settings page offers to enable them in one step. News feeds are listed and
disabled. Nothing downloads until an administrator enables a source.

## Optional and authenticated providers

| Provider | Status | Notes |
|---|---|---|
| STIX / TAXII 2.1 (generic) | planned (119.8, generic client) | No core source needs it. Administrator-configured collection URL plus credential; only Indicator / Vulnerability / Report objects with a CVE or product reference are kept, as metadata. |
| CISA AIS (TAXII) | Backlog / not verifiable | Free, but non-federal participants must sign the AIS Terms of Use and an Interconnection Agreement [search https://www.cisa.gov/ais]. Not a zero-setup default. |
| Cisco openVuln API | Backlog (requires API Console key) | OAuth tokens last 1 hour; about 30 requests per minute [search https://developer.cisco.com/docs/psirt/authentication/]. Cisco's public CSAF directory (row 11) covers the same advisories without a key, so it is used instead. |
| GitHub GraphQL advisories | not needed | REST and the repo cover it; GraphQL needs a token (unverified in docs). |
| Paid intelligence platforms | Backlog: credentials and licensing | Only as administrator-defined custom sources through the generic connector (119.21). Never required. |

## What is stored, by kind

| Kind | Stored | Never stored |
|---|---|---|
| Vulnerability records (NVD, CVE, OSV, GHSA, CSAF, MSRC, CERT) | identifiers, title, description (sanitized text), affected products and ranges, CVSS / EPSS / KEV / SSVC, dates, references (URLs), revision, licence of the record, attribution | binary attachments, PDFs (link only), any customer data sent outward |
| News | headline, feed excerpt up to 500 characters (sanitized), published / updated, link, source, CVE ids and product tags extracted locally | full article bodies, images, author personal data beyond the byline in the feed |
| Lifecycle | product, cycle, dates, link | Wikipedia descriptions |

## Still unverified (re-check before building)

- Rate limits of EPSS, endoflife.date, CERT-EU, CERT/CC and MSRC.
- The live text of the CVE Program Terms of Use (only the SPDX and archived copies were read).
- Licences or terms of MSRC data, CERT/CC, Siemens CSAF, Cisco CSAF and CISA RSS.
- The NVD API key header name on the official page.
- Whether CSAF 2.1 has been published.
- The terms of most news sites (BleepingComputer, SecurityWeek, Krebs, Talos, Google, Fortinet, Sophos, SentinelOne,
  CrowdStrike).
