Implement a comprehensive, vendor-independent Threat Intelligence,
Vulnerability Management and Customer Impact Assessment platform
within clientst0r.

This is a major product feature and an extension of the existing
Customer 360 and Threat & Exposure Assessment functionality.

Implement the actual functionality, including database models,
migrations, background processing, integrations, UI, permissions,
documentation, automated tests and verification.

Do not stop after creating a roadmap or design document.

============================================================
1. EXISTING CODE REVIEW AND ARCHITECTURE
============================================================

Before implementing, review the current repository, especially:

- docs/ROADMAP.md
- docs/threat_exposure/ARCHITECTURE.md
- docs/threat_exposure/REQUIREMENTS.md
- docs/threat_exposure/CHECKLIST.md
- threat_exposure/
- threat_exposure/inputs.py
- threat_exposure/scoring/
- customer360/
- assets/models.py
- integrations/
- security_alerts/
- monitoring/
- netconfig/
- mdm/
- Existing event management
- Existing PSA ticketing and SLA management
- Existing notification and escalation systems
- Existing Agit8or Connect functionality
- Existing AI provider architecture
- Existing scheduled task infrastructure

Expand existing roadmap phases 118.24 and 118.25 and their
related dependencies.

Review the existing Vulnerability model, ThreatIntelMatch,
INTEL_SOURCES, ExternalService model and risk scoring engine.

Reuse existing functionality wherever practical.

Do not create unnecessary duplicate systems, databases, scoring
engines, permissions or customer records.

Maintain backward compatibility.

Do not remove or regress existing features.

============================================================
2. FUNDAMENTAL PRODUCT REQUIREMENT
============================================================

clientst0r must work independently of any specific RMM,
firewall management platform, EDR, security provider, monitoring
system, backup platform or other application.

An MSP may use any combination of products.

Examples:

MSP A:
- NinjaOne
- SentinelOne
- FortiManager
- Microsoft 365
- Veeam

MSP B:
- Datto RMM
- CrowdStrike
- SonicWall
- Google Workspace
- Datto Backup

MSP C:
- rem0te
- OPNMGR
- m0nitor
- Microsoft Defender
- Proxmox

MSP D:
- No RMM
- No firewall management integration
- Manually documented Customer 360 information
- Imported asset inventory

All four environments must be capable of using the threat
intelligence and customer impact assessment functionality.

Different customers belonging to the same MSP may also use
completely different technology stacks.

Do not require any Agit8or product.

Support rem0te, OPNMGR, m0nitor and Agit8or Connect as optional
first-class integrations using the same normalized data model
and capability requirements as third-party integrations.

The system must automatically consume relevant information
from ALL enabled, authorized and available sources.

============================================================
3. UNIVERSAL INTEGRATION AND DATA SOURCE ENGINE
============================================================

Implement a standardized, extensible integration adapter
architecture.

Every integration must declare its actual capabilities.

Examples of capabilities:

- Customer inventory
- Device inventory
- Hardware inventory
- Operating system inventory
- Installed software
- Software versions
- Firmware versions
- Patch status
- Missing security updates
- Installed security updates
- Vulnerability findings
- External service inventory
- Firewall inventory
- Firewall configuration observations
- Network security controls
- VPN configuration observations
- Endpoint protection status
- Identity protection
- MFA coverage
- Backup protection
- Security alerts
- Active incidents
- DNS filtering
- Web filtering
- Email protection
- Cloud applications
- Device compliance
- Certificate inventory
- End-of-life information

Do not assume every provider supplies every capability.

Automatically discover and reuse existing enabled clientst0r
connections and locally synchronized information.

Avoid requiring administrators to enter the same credentials
or configure the same integration multiple times.

Create a central integration capability registry.

Allow additional adapters to be added without rewriting
the threat assessment or intelligence engine.

Support multiple providers simultaneously for the same customer.

Support multiple connections to the same provider.

Support both MSP-wide and customer-specific connections.

Support automatic synchronization, manual refresh, incremental
updates and scheduled synchronization.

Include a standardized interface for:

- Connection validation
- Supported capabilities
- Customer mapping
- Asset mapping
- Data retrieval
- Normalization
- Error handling
- Synchronization health
- Evidence collection
- Rate limiting
- Pagination
- Retry handling
- Connection status

All integrations must be read-only by default for this module.

Do not perform configuration changes, install software, execute
endpoint commands or modify third-party systems as part of
intelligence collection.

============================================================
4. DATA SOURCES AND PRODUCT COVERAGE
============================================================

Audit every existing integration in clientst0r and consume all
relevant data that is actually available.

Implement support through native adapters, existing integrations,
documented APIs, standardized imports or generic connectors.

RMM PLATFORMS

- NinjaOne
- Datto RMM
- ConnectWise Automate
- ConnectWise RMM
- Atera
- Syncro
- N-able N-central
- N-able N-sight
- Tactical RMM
- Kaseya VSA
- Pulseway
- Action1
- ManageEngine Endpoint Central
- Level.io
- rem0te
- Other RMM platforms

FIREWALLS AND NETWORK MANAGEMENT

- Fortinet FortiGate and FortiManager
- SonicWall and NSM
- Sophos Firewall and Sophos Central
- Palo Alto and Panorama
- WatchGuard
- Cisco Meraki
- Cisco security platforms
- Check Point
- Ubiquiti UniFi
- TP-Link Omada
- MikroTik
- pfSense
- OPNsense
- OPNMGR
- Other firewall and network management platforms

ENDPOINT SECURITY

- SentinelOne
- Microsoft Defender
- CrowdStrike
- Huntress
- ThreatLocker
- Sophos
- Bitdefender
- ESET
- Malwarebytes
- Webroot
- Other EDR, MDR, XDR and antivirus platforms

IDENTITY, CLOUD AND DEVICE MANAGEMENT

- Microsoft 365
- Microsoft Entra
- Microsoft Intune
- Microsoft Defender for Cloud
- Google Workspace
- Okta
- Duo
- JumpCloud
- Other identity and MDM providers

BACKUP AND DISASTER RECOVERY

- Veeam
- Datto
- Acronis
- Cove
- Dropsuite
- Synology
- Other backup providers

EMAIL, DNS AND WEB SECURITY

- Check Point
- Microsoft Defender for Office 365
- Proofpoint
- Mimecast
- Barracuda
- Cloudflare
- Cisco Umbrella
- DNSFilter
- dope.security
- Other SWG, DNS, email and DLP providers

VULNERABILITY AND SECURITY MANAGEMENT

- Tenable
- Qualys
- Rapid7
- Greenbone
- Microsoft Defender Vulnerability Management
- Existing SIEM and SOC integrations
- Existing security vendor webhook integrations
- Other authorized vulnerability assessment providers

INFRASTRUCTURE AND MONITORING

- VMware
- Proxmox
- Hyper-V
- Synology
- QNAP
- Zabbix
- PRTG
- m0nitor
- Other monitoring and infrastructure platforms

These lists are coverage targets, not an exhaustive list
or an assumption that every vendor offers an accessible API.

Verify actual API support, authentication requirements,
licensing dependencies and permissions using current official
vendor documentation.

Implement existing and accessible integrations first.

Do not fabricate API endpoints, credentials, successful
connections, observations or integration support.

Maintain a provider capability matrix identifying:

- Fully implemented
- Partially implemented
- Import supported
- Generic connector supported
- Fixture tested
- Live tested
- Requires additional licensing
- Planned
- Unsupported

Continue independent implementation when live vendor
credentials are unavailable.

============================================================
5. GENERIC CONNECTOR AND IMPORT BUILDER
============================================================

This is a critical requirement.

Administrators must have a way to integrate products that
clientst0r does not have a native adapter for.

Create a user-friendly generic integration builder supporting:

- Read-only REST APIs
- JSON imports
- CSV imports
- XLSX imports
- XML imports
- Authenticated webhooks
- Existing SIEM ingestion
- Scheduled imports
- RSS and Atom feeds
- STIX/TAXII where supported
- Existing integration framework capabilities

Support common authentication options using the existing
secure credential storage architecture.

Provide a visual field mapping wizard.

Example:

Third-party field         clientst0r field
------------------------------------------------
customer_name             Customer
device_hostname           Asset hostname
manufacturer              Manufacturer
product_model             Hardware model
firmware                  Firmware version
operating_system          Operating system
build_number              OS build
installed_apps            Software inventory
patch_status              Patch status
security_status           Endpoint protection

Provide:

- Connection test
- Sample data preview
- Automatic field mapping suggestions
- Customer mapping
- Asset mapping
- Data transformation using safe predefined operations
- Validation
- Duplicate detection
- Dry run
- Import results
- Error reporting
- Reusable mapping templates
- Scheduled synchronization
- Import history

Do not allow arbitrary executable code in field mappings.

Protect generic connectors against SSRF, unsafe redirects,
credential leakage, malicious files and untrusted content.

Support explicitly authorized private management endpoints
through the existing network access policies.

Document a stable, versioned ingestion API and adapter SDK
with working examples for third-party developers.

============================================================
6. CUSTOMER 360 AND INTERNAL DATA COLLECTION
============================================================

Automatically use all relevant existing clientst0r records.

Include:

- Customer 360 profiles
- Customer industry
- Business type
- Customer size
- Locations
- Assets
- Hardware
- Software
- Flexible assets
- Infrastructure
- Servers
- Workstations
- Operating systems
- Firmware
- Network equipment
- Firewalls
- VPNs
- Domains
- DNS information
- Hosting providers
- Website monitors
- Certificates
- External services
- Internet-facing applications
- Internal applications
- Cloud services
- Business applications
- Vendors
- Software licenses
- Backup infrastructure
- Hypervisors
- Email systems
- Phone systems
- Security controls
- Existing risk assessments
- Security exceptions
- Existing vulnerabilities
- Existing security alerts
- Incident history
- Relevant remediation tickets
- End-of-life information
- Authorized integration observations
- Documented network dependencies

The feature must remain useful when no external integrations
are configured.

Manual documentation must be a supported first-class source.

Allow technicians to add missing information directly from
a threat assessment or advisory screen.

============================================================
7. NORMALIZATION AND EVIDENCE MANAGEMENT
============================================================

Build a unified normalized technology inventory.

Different providers may describe the same product differently.

Examples:

Windows Server 2016
Microsoft Windows Server 2016 Standard
Windows Server 2016 Datacenter
Microsoft Windows NT 10.0.14393

Normalize product identity while preserving editions, builds
and version-specific differences.

Support:

- Manufacturer aliases
- Product aliases
- CPE identifiers
- Package URLs where applicable
- Product families
- Hardware models
- Editions
- Version ranges
- Build numbers
- Firmware versions
- Installed components
- Configuration prerequisites
- Vendor-specific version comparison
- Patch supersedence
- Backported security fixes
- Product lifecycle

Maintain an administrator-editable product mapping catalog.

Provide a review queue for unidentified and ambiguous products.

Every observation must include:

- MSP tenant
- Customer
- Associated asset or service
- Source integration
- Source record identifier
- Original value where safe
- Normalized value
- Observation timestamp
- Last successful synchronization
- Evidence reference
- Confidence
- Freshness period
- Verification status

When multiple sources report the same asset, consolidate
the asset without losing the individual source evidence.

Do not merge assets across customers.

Do not identify assets solely by IP address or hostname.

Respect existing customer ownership and device mapping rules.

Unresolved ownership must enter a review queue.

When sources disagree, display both observations, explain
the conflict and create a verification task where appropriate.

A disconnected integration must never erase historical
evidence or silently indicate a secure condition.

============================================================
8. GLOBAL THREAT INTELLIGENCE AND NEWSFEEDS
============================================================

Implement an extensible threat intelligence source registry.

Support all relevant publicly accessible and appropriately
licensed sources, including additional administrator-defined
sources.

Prioritize free and open intelligence sources.

CORE VULNERABILITY SOURCES

- CISA Known Exploited Vulnerabilities
- NIST National Vulnerability Database
- Official CVE List
- FIRST EPSS
- CISA Vulnrichment
- Microsoft Security Response Center
- CERT-EU
- CERT/CC
- OSV
- GitHub Security Advisories
- Vendor-issued security advisories
- CSAF and VEX documents where available

VENDOR SECURITY ADVISORIES

Include available advisories for all supported hardware,
software, security, cloud, RMM, firewall, backup and
infrastructure vendors.

Prioritize vendors represented in customer inventories.

SECURITY NEWS AND EMERGING THREATS

Support appropriate feeds from:

- BleepingComputer
- The Hacker News
- SecurityWeek
- KrebsOnSecurity
- SANS Internet Storm Center
- Microsoft Threat Intelligence
- Google Threat Intelligence
- Cisco Talos
- Palo Alto Unit 42
- FortiGuard Labs
- Sophos X-Ops
- SentinelLabs
- CrowdStrike
- Mandiant
- CERT organizations
- Other reputable security publications

Support custom feeds and optional authenticated intelligence
providers.

Verify current source availability and usage terms.

Respect licensing, attribution, rate limits and redistribution
restrictions.

For news sources, store permitted metadata, headlines,
short summaries, publication dates and links to original
articles rather than unnecessarily copying entire articles.

Support configurable source categories, trust levels,
polling frequencies and source priority.

Allow administrators to enable or disable individual feeds.

Automatically deduplicate stories and advisories covering
the same vulnerability or threat while preserving all
supporting sources.

Do not require a paid subscription for the core functionality.

============================================================
9. INTELLIGENCE PROCESSING
============================================================

For every applicable advisory, collect and normalize:

- CVE identifier
- Other advisory identifiers
- Title
- Description
- Affected manufacturer
- Affected products
- Affected versions
- Affected components
- Affected configurations
- CVSS score and version
- EPSS probability and percentile
- Known exploitation status
- Known ransomware association
- Severity
- Publication date
- Last revision
- Exploitation disclosure date
- Patch availability
- Fixed versions
- Applicable security updates
- Vendor-recommended mitigations
- Vendor references
- Source references
- Source confidence
- Advisory revision history

Support multiple advisories referring to the same CVE.

Support one advisory describing multiple CVEs.

Process advisory updates, corrections, rejected CVEs,
withdrawn advisories and revised affected version ranges.

Never assume an advisory is complete solely because one
source has provided a record.

Maintain an auditable history of material changes.

============================================================
10. AUTOMATIC CUSTOMER IMPACT CORRELATION
============================================================

This is the primary product feature.

Whenever a threat or vulnerability is received, determine:

- Which customers use the affected product?
- Which customers could use the affected product?
- Which assets and services are associated with it?
- Which versions are installed?
- Which relevant configurations are documented?
- Is the service externally accessible?
- Is access restricted?
- Is a relevant security update installed?
- Is the product supported?
- Are applicable compensating controls documented?
- Is exploitation occurring in the wild?
- How important is the affected business service?
- Who is responsible for remediation?
- What information is missing?
- What should a technician verify?

Use authorized inventory, documentation and existing
integration evidence.

No unauthorized probing, exploit testing or active offensive
scanning.

Matching must support exact matches, product family matches,
version range matches, hardware matches, firmware matches,
component matches and configuration applicability.

Use deterministic matching for confirmation.

Fuzzy matching and AI suggestions may identify possible
matches but may not independently confirm vulnerability.

Use the existing threat intelligence status constants.

Support:

- Confirmed affected
- Potentially affected
- Version unknown
- Patch status unknown
- Requires verification
- Mitigated
- Remediated
- Not affected

Clearly distinguish insufficient evidence, conflicting
evidence and stale evidence.

A confirmed vulnerability does not establish compromise.

A firewall, WAF, geographic restriction or endpoint security
product does not automatically establish remediation.

Every match must include a human-readable explanation.

Example:

ABC Law

Threat: Critical Microsoft IIS vulnerability

Matching evidence:
- Microsoft Windows Server documented.
- IIS documented as an external service.
- Internet-facing access documented.
- Applicable security update could not be verified.
- No verified WAF protection recorded.
- Most recent inventory synchronization was three hours ago.

Assessment:
Potentially affected.

Recommended action:
Verify the applicable operating system build, component
requirements and vendor security update status.

Show links to all underlying evidence and source records.

============================================================
11. NON-CVE THREATS
============================================================

Do not limit intelligence to CVEs.

Support correlation for:

- Emerging ransomware campaigns
- Phishing campaigns
- Business email compromise
- MFA fatigue campaigns
- Identity attacks
- Supply-chain compromises
- Compromised software vendors
- Compromised RMM providers
- Cloud platform security incidents
- Data breaches affecting customer vendors
- Authentication provider incidents
- Malicious browser extensions
- End-of-life announcements
- Security update withdrawals
- Defective security updates
- Vendor security configuration recommendations
- Industry-specific threats
- Regional threats
- Critical service provider outages

Example:

A significant Microsoft 365 phishing campaign is reported.

Identify customers using Microsoft 365.

Determine documented MFA coverage, conditional access,
email security and other relevant safeguards where known.

Recommend appropriate verification or awareness actions.

Do not imply that a customer has been compromised simply
because they use a targeted product.

============================================================
12. GLOBAL SECURITY DASHBOARD
============================================================

Add a polished Threat Intelligence area under Security.

Include:

- Threat Intelligence Overview
- Live Threat Newsfeed
- CVE Explorer
- Customer Impact
- Affected Assets
- Active Exploitation
- Remediation Campaigns
- Verification Queue
- Documentation Gaps
- Watchlists
- Intelligence Sources
- Integration Health
- Reports
- Settings

Display compact KPI cards for:

- New critical threats
- New high-severity threats
- Known exploited vulnerabilities
- Potentially affected customers
- Confirmed affected customers
- Affected assets
- Internet-facing affected services
- Missing critical patches
- Unverified assets
- Overdue remediation
- Remediated threats
- Customers with insufficient information
- Failed intelligence feeds
- Stale integrations

Make every KPI clickable and drillable.

Default view should prioritize threats relevant to the MSP's
customers.

Provide an option to view all intelligence.

Support filtering by:

- Customer
- Vendor
- Product
- Hardware
- Software
- Severity
- Exploitation status
- CVSS
- EPSS
- Industry
- Internet exposure
- Confidence
- Assigned technician
- SLA status
- Publication date
- Remediation status
- Integration source

Support saved views, persistent filters, sorting, search,
pagination and exports.

============================================================
13. LIVE THREAT NEWSFEED
============================================================

Create a professional, compact, continuously updated
security intelligence feed.

Each entry should display:

- Headline
- Severity
- Publication date and time
- Last update
- Source
- CVE identifiers
- Known exploitation badge
- Ransomware association
- Affected products
- Number of potentially affected customers
- Number of confirmed affected customers
- Number of affected assets
- Number of unresolved verification items
- Remediation progress
- Assigned technician
- Quick actions

Clicking an entry must open a detailed advisory view.

Include tabs for:

- Overview
- Customer Impact
- Affected Assets
- Exposure and Safeguards
- Remediation
- Tickets
- Timeline
- Evidence
- Sources

Allow technicians to follow, acknowledge, assign, investigate,
bookmark and dismiss advisories with appropriate permissions.

Dismissals must be audited, scoped and reviewable.

A newly revised advisory or material change in exploitation
status must be capable of reopening the review.

============================================================
14. CUSTOMER 360 INTEGRATION
============================================================

Integrate threat intelligence directly into Customer 360.

Add a compact summary to each customer's main overview
and a dedicated Threat Intelligence section integrated
with Threat & Exposure.

Display:

- Current risk score
- Previous risk score
- Risk trend
- Relevant new threats
- Confirmed vulnerabilities
- Potential vulnerabilities
- Known exploited vulnerabilities
- Affected external services
- Affected assets
- Missing critical patches
- Missing inventory information
- Open remediation tickets
- Overdue remediation
- Intelligence coverage
- Evidence freshness
- Last assessment date

Provide drill-downs into affected hardware, software,
services, locations and vendors.

Every relevant asset, external service and application
detail page should show associated threat intelligence.

Add customer-specific intelligence timelines.

Allow a technician to see exactly why a customer was
flagged and why their risk score changed.

============================================================
15. DYNAMIC RISK SCORING
============================================================

Integrate with the existing Threat & Exposure Assessment
scoring engine.

Higher score means higher risk.

0 = minimal assessed risk
100 = maximum assessed risk

Insufficient information must never be presented as zero risk.

Consider:

- Vulnerability severity
- Exploitation probability
- Known active exploitation
- Ransomware association
- External accessibility
- Authentication requirements
- Business criticality
- Sensitive information
- Applicable security controls
- Verified mitigation
- Patch availability
- Patch age
- Evidence confidence
- Evidence freshness
- Number and importance of affected assets
- Existing security incidents

Avoid double-counting the same threat from multiple feeds,
integrations, findings and tickets.

Do not allow duplicate news stories to increase risk.

Maintain separate measures for:

- Inherent risk
- Residual risk
- Assessment completeness
- Evidence confidence
- Threat intelligence coverage

Preserve the existing distinction between customer health
and security risk.

Provide a detailed "Why this score?" explanation.

Store historical snapshots and meaningful changes.

AI must not independently calculate or determine the
authoritative risk score.

============================================================
16. AUTOMATIC REASSESSMENT
============================================================

Automatically reassess relevant customers when:

- A new advisory is received
- An advisory is revised
- Exploitation becomes known
- EPSS changes materially
- A vendor publishes a fix
- A new customer is onboarded
- An asset is added
- Software is installed or removed
- Firmware changes
- A security update is installed
- A new external service is documented
- A firewall observation changes
- A security control changes
- An integration synchronizes
- Evidence becomes stale
- An integration disconnects
- A remediation ticket is resolved
- A technician records new verification evidence

Use incremental background processing.

Avoid performing full portfolio assessments during
interactive page requests.

Also support scheduled reconciliation to detect missed
events and stale observations.

============================================================
17. INTELLIGENT ALERTING AND ESCALATION
============================================================

Integrate with existing alerts, events, notifications,
on-call scheduling and escalation functionality.

Support configurable rules.

Examples:

- Known exploited vulnerability affecting an internet-facing
  customer service.
- Critical vulnerability affecting multiple customers.
- Security update missing after its remediation deadline.
- Newly reported compromise of a customer vendor.
- Affected asset with no assigned technician.
- Critical inventory information unavailable.
- Failed integration synchronization.
- Threat intelligence source unavailable.

Support existing notification providers and expandable
notification adapters.

Include:

- In-application notifications
- Email
- Microsoft Teams
- Slack
- Webhooks
- Other configured notification channels

Implement:

- Acknowledgement
- Escalation
- Deduplication
- Cooldowns
- Maintenance windows
- Suppression rules
- Quiet hours
- Emergency overrides
- Notification history
- Delivery failure monitoring

Prevent alert storms.

Do not automatically send external customer notifications
unless explicitly configured and authorized.

============================================================
18. REMEDIATION CAMPAIGNS AND TICKETING
============================================================

Implement an MSP-wide remediation campaign system.

Example:

A critical vulnerability affects 14 customers and 42 assets.

A technician should be able to create a single remediation
campaign and generate separate customer-specific tickets.

Each campaign must support:

- Advisory association
- Affected customers
- Affected assets
- Assigned technicians
- Priority
- Deadlines
- Remediation instructions
- Verification checklists
- Customer communication drafts
- Progress tracking
- Exceptions
- Escalations
- Completion evidence

Reuse existing PSA ticketing and project functionality.

Prevent duplicate tickets for the same active issue.

Verify customer isolation throughout the existing vulnerability
ticket creation process.

Never include another customer's names, assets or evidence
in a customer-specific ticket.

Closing a ticket alone must not automatically confirm
technical remediation.

Require appropriate evidence for verified resolution.

Track:

- First disclosure
- First detection
- First notification
- Acknowledgement
- Remediation started
- Remediation completed
- Verification completed
- Total potential exposure duration
- SLA performance

============================================================
19. DOCUMENTATION AND COVERAGE GAPS
============================================================

Automatically identify missing information that prevents
accurate threat assessments.

Examples:

- Firewall model documented without firmware version.
- Windows Server documented without OS build.
- IIS documented without patch information.
- Application documented without version.
- Unknown endpoint protection.
- Missing RMM device association.
- Missing customer-to-provider mapping.
- Stale inventory.
- Unverified external exposure.
- Conflicting security control information.
- Unknown backup software version.
- Missing responsible technician.

Create a Documentation Gaps dashboard.

Allow technicians to resolve gaps inline or create
documentation tasks.

Show the effect of missing information on threat assessment
coverage and confidence.

A customer with incomplete information must not appear
safer than a well-documented customer.

============================================================
20. OPTIONAL AI THREAT INTELLIGENCE
============================================================

Integrate with the existing clientst0r AI provider architecture.

All AI functionality must be optional.

Support:

- Threat summaries
- Plain-English explanations
- Technical explanations
- Customer-specific impact summaries
- Suggested product mappings
- Suggested advisory categorization
- Suggested remediation checklists
- Suggested verification procedures
- Missing information identification
- Customer notification drafts
- Executive summaries
- Weekly threat briefings
- Related advisory identification

Allow administrators to select configured AI providers.

Use existing AI permissions, privacy controls, redaction,
customer isolation and usage tracking.

Do not transmit private customer inventories or configuration
information to external providers by default.

Treat external advisory text, RSS articles, imported data
and AI responses as untrusted content.

Prevent prompt injection from influencing system actions.

AI may suggest matches and recommendations.

AI may not independently confirm vulnerabilities, close
findings, execute changes or override authoritative evidence.

Everything essential must continue working without AI.

============================================================
21. WATCHLISTS AND SUBSCRIPTIONS
============================================================

Allow administrators and authorized technicians to create
watchlists for:

- Vendors
- Products
- Operating systems
- Hardware models
- CVE identifiers
- Industries
- Threat categories
- Customer groups
- Critical business services
- Specific technology stacks

Automatically create suggested watchlists based on the
MSP's current customer inventory.

Support notifications for watched products even when
customer inventory is incomplete.

Support daily, weekly and immediate threat briefings.

============================================================
22. REPORTING
============================================================

Create professional reports for:

- MSP-wide threat intelligence
- Customer-specific threat intelligence
- Known exploited vulnerabilities
- Internet-facing exposure
- Outstanding critical patches
- Remediation campaigns
- Vulnerability aging
- SLA performance
- Historical exposure
- Vendor risk
- Inventory completeness
- Integration coverage
- Documentation gaps
- Risk improvement

Integrate into existing customer reports and quarterly
business reviews.

Include charts, trends, remediation timelines and
before-and-after comparisons.

Provide appropriate PDF, CSV and spreadsheet exports.

Separate technical reports from customer-facing executive
reports.

Never expose another customer's information or restricted
internal technical evidence.

============================================================
23. ADMINISTRATION AND PERMISSIONS
============================================================

Make the feature configurable through Settings.

Provide independent switches for:

- Threat intelligence module
- Vulnerability feeds
- Security newsfeeds
- Individual intelligence providers
- Individual integration adapters
- Customer impact assessment
- Automatic reassessment
- Risk score contribution
- Automatic ticket generation
- Remediation campaigns
- Emergency notifications
- AI processing
- Customer-facing reports
- Customer portal visibility

Follow the existing module enable/disable architecture.

Disabling functionality must stop associated jobs and
hide unavailable UI without deleting historical data.

Implement granular permissions for:

- View intelligence
- View customer impact
- View restricted technical evidence
- Manage intelligence sources
- Manage integrations
- Manage product mappings
- Manage watchlists
- Confirm applicability
- Mark not affected
- Verify remediation
- Create tickets
- Create campaigns
- Manage exceptions
- Configure alerts
- Run synchronization
- Generate reports
- Export information
- Use AI
- Manage module settings

Enforce permissions server-side.

Respect existing customer access restrictions and
integration-specific visibility rules.

Do not leak customer counts, names or asset information
through aggregate dashboards, searches, APIs, exports,
notifications or UI elements.

============================================================
24. PERFORMANCE AND RELIABILITY
============================================================

Design this for small MSPs through large MSPs with thousands
of customers and hundreds of thousands of assets.

Use:

- Indexed normalized product identifiers
- Incremental intelligence updates
- Background workers
- Batched correlation
- Cached dashboard results
- Efficient database queries
- Idempotent processing
- Deduplication
- Configurable concurrency
- API rate limiting
- Retry with exponential backoff
- Checkpointed imports
- Scheduled reconciliation
- Configurable retention
- Source-specific synchronization schedules

Do not download the entire vulnerability database for
every customer.

Maintain shared public intelligence records and isolated
customer-specific matching evidence.

Download intelligence locally and perform customer matching
locally wherever possible.

Avoid sending customer inventories to public intelligence
providers.

Include an intelligence health dashboard showing:

- Last successful update
- Last attempted update
- Records imported
- Records updated
- Failed records
- API errors
- Rate limit status
- Stale sources
- Processing backlog
- Integration failures
- Unmatched product count

A failed source must never silently imply a secure customer
environment.

============================================================
25. SECURITY AND PRIVACY
============================================================

Apply the existing security architecture and best practices.

Include:

- Encrypted credentials
- Least-privilege integration access
- Strict tenant isolation
- Credential redaction
- Safe URL validation
- SSRF protection
- Secure webhook authentication
- Replay protection where supported
- Import validation
- File size limits
- Safe XML parsing
- HTML sanitization
- Secure outbound requests
- Audit logging
- Data retention controls
- Secrets excluded from logs
- Protection against malicious feed content
- Protection against spreadsheet formula injection

Do not introduce external telemetry or mandatory cloud
dependencies.

Use authorized, read-only information sources.

============================================================
26. USER INTERFACE REQUIREMENTS
============================================================

The interface needs to look professional and polished.

Target a 9/10 or 10/10 enterprise MSP security dashboard.

Follow the existing clientst0r design system.

Requirements:

- Excellent dark mode
- Excellent light mode
- Compact desktop layout
- Responsive mobile layout
- Consistent typography
- Useful charts
- Clear risk indicators
- Clickable KPI cards
- Expandable evidence
- Clear confidence indicators
- Accessible status labels
- Compact actionable tables
- Minimal unnecessary whitespace
- No excessive vertical scrolling for main summaries
- No unnecessary oversized cards
- No cluttered or gimmicky AI-generated appearance

Make common technician actions available in one or two
clicks wherever practical.

Prioritize answering:

1. What just happened?
2. Which customers could be affected?
3. Why were they flagged?
4. How confident are we?
5. What protects them?
6. What information is missing?
7. What do we need to do?
8. Who is responsible?
9. Has remediation been verified?

============================================================
27. TESTING AND ACCEPTANCE CRITERIA
============================================================

Create automated tests and realistic synthetic demonstration
data.

Test at minimum:

- Customer with no integrations.
- Customer with manual documentation only.
- Customer with NinjaOne and Fortinet.
- Customer with Datto RMM and SonicWall.
- Customer with rem0te and OPNMGR data.
- Customer using generic imported inventory.
- Multiple RMM providers for one customer.
- Different providers across customers.
- Duplicate devices reported by multiple providers.
- Conflicting software versions.
- Missing firmware information.
- Missing patch information.
- Stale RMM data.
- Disconnected firewall management.
- Failed intelligence feeds.
- Duplicate CVE advisories.
- Revised advisories.
- Withdrawn vulnerabilities.
- Known exploited vulnerability.
- Product present but unaffected version.
- Product present with unknown version.
- Verified installed security update.
- Applicable superseding security update.
- Compensating control without confirmed remediation.
- New customer onboarding against existing intelligence.
- Ransomware campaign targeting a specific industry.
- Vendor supply-chain incident.
- AI disabled.
- Restricted technician permissions.
- Cross-customer isolation.
- Unauthorized API access.
- Duplicate ticket prevention.
- Remediation verification.
- Module disabled.
- Large inventory performance.

Include an end-to-end mixed-vendor acceptance test.

Example:

Customer 1 has a manually documented external IIS service.
Customer 2 has relevant inventory through NinjaOne.
Customer 3 has relevant inventory through Datto RMM.
Customer 4 has relevant inventory through rem0te.
Customer 5 has relevant inventory through CSV import.
Customer 6 uses an unaffected product.
Customer 7 has insufficient information.

Import a synthetic advisory and demonstrate that all relevant
customers are identified regardless of data source, with
correct confidence levels, evidence and isolation.

Verify the actual UI with browser-based testing where
available.

Do not mark a feature complete solely because a database
model, placeholder page or provider dropdown exists.

Clearly distinguish automated fixture testing from verified
live integration testing.

============================================================
28. DOCUMENTATION AND DEVELOPMENT PROCESS
============================================================

Update:

- README
- Roadmap
- Implementation checklist
- Architecture documentation
- User documentation
- Administrator documentation
- Integration setup guides
- API documentation
- Developer adapter documentation
- Permissions documentation
- Scoring documentation
- Troubleshooting documentation
- Release notes
- Changelog
- Existing feature completion tracking

Provide an integration compatibility matrix and threat
intelligence source matrix.

Document how additional vendors and intelligence feeds
can be added.

Create realistic screenshots and walkthroughs using
synthetic demonstration data when the functionality is
implemented.

Include this as a major differentiating feature on the
GitHub project page once it is functional.

Use the existing project versioning and release process.

============================================================
29. EXECUTION
============================================================

Begin by reviewing the current implementation and roadmap.

Create a detailed implementation checklist with individual
trackable tasks.

Identify existing functionality, missing functionality,
dependencies and opportunities for reuse.

Then proceed directly into implementation.

Work in logical, independently testable phases.

Use parallel development where appropriate and supported,
without introducing conflicting changes.

At each major checkpoint provide concise progress updates
showing:

- Overall completion percentage
- Current phase
- Completed functionality
- Remaining functionality
- Tests passed and failed
- Newly discovered issues
- Actual integration capabilities
- Any genuine blockers

Calculate progress from completed, verified requirements.

Do not artificially inflate completion percentages.

Continue implementing, testing and correcting issues without
waiting for confirmation between routine development phases.

Do not stop after the architecture, database models,
initial dashboard or first integration.

Do not claim universal vendor support when specific
connectors remain incomplete.

Keep an accurate backlog of anything that cannot be
implemented or verified due to unavailable vendor APIs,
credentials or licensing.

The core platform must remain fully functional, self-hosted,
vendor-independent and usable without paid intelligence
subscriptions, external AI or any other Agit8or product.

The ultimate objective is that an MSP can install clientst0r,
connect their existing technology stack, document their
customers and immediately begin receiving meaningful,
customer-specific threat intelligence and actionable
remediation recommendations.

Begin implementation now.
