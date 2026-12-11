CLIENTST0R — COMPREHENSIVE THREAT, RISK & EXPOSURE ASSESSMENT

Add a major new feature to ClientSt0r called Threat & Exposure
Assessment, fully integrated into Customer 360, the customer
dashboard, customer reports, MSP dashboard, ticketing, projects,
quoting, documentation and existing security integrations.

This should become one of the flagship features of ClientSt0r.

The objective is to build a comprehensive, continuously maintained
security and exposure profile for every customer, identify potential
threats, evaluate existing safeguards, calculate risk, prioritize
remediation and demonstrate measurable security improvements over
time.

IMPORTANT SCORING DIRECTION

Higher score = HIGHER RISK.
Lower score = LOWER RISK.

0 = Minimal identified risk
100 = Maximum assessed risk

Maintain this direction consistently throughout every dashboard,
chart, gauge, report, API, export, notification and historical view.

Never invert the risk scoring direction.

Improvement means the risk score decreases.
Deterioration means the risk score increases.

============================================================
1. EXISTING ARCHITECTURE AND FUNCTIONALITY
============================================================

Before implementing anything:

- Review the existing Customer 360 implementation.
- Review existing customer health scoring.
- Review existing security controls and assessments.
- Review existing asset management.
- Review existing application and hosting documentation.
- Review existing domains, DNS and certificate functionality.
- Review existing network and firewall documentation.
- Review existing Microsoft 365 integrations.
- Review existing RMM and security integrations.
- Review existing backup and disaster recovery functionality.
- Review existing reporting and PDF generation.
- Review existing ticketing, projects and quoting.
- Review existing permissions and feature toggles.
- Review the existing UI design system and themes.

Reuse and extend existing functionality wherever possible.

Do not create duplicate records or require technicians to enter
information already stored elsewhere in ClientSt0r.

Preserve existing functionality, permissions, API compatibility,
customer boundaries, historical data and integrations.

Keep the threat risk score independent from the existing customer
health score.

Allow an optional, configurable contribution to the customer
health score, accounting for the opposite scoring directions.

Build this as a modular feature that can operate independently
without requiring any external integration or paid service.

============================================================
2. CUSTOMER 360 — RISK PROFILE
============================================================

Create a dedicated Threat & Exposure section within Customer 360.

Make the overall risk assessment immediately visible on the main
customer screen without requiring navigation through multiple tabs.

Provide the following sections:

- Executive Overview
- Business Risk Profile
- External Exposure
- Internal Network Security
- Identity and Authentication
- Endpoint and Server Security
- Remote Access
- Email Security
- Cloud and SaaS Security
- Data Protection
- Backup and Disaster Recovery
- Monitoring and Incident Response
- Physical Security
- Third-Party and Vendor Risk
- Human Risk and Security Awareness
- Governance and Compliance
- Threat Scenarios
- Findings and Recommendations
- Remediation Roadmap
- Risk Acceptance and Exceptions
- Assessment History
- Reports

Use organized secondary navigation, grouped sections or a
compact sidebar.

Avoid creating an excessively long horizontal row of tabs.

============================================================
3. CUSTOMER OVERVIEW — UI AND VISUAL PRESENTATION
============================================================

This needs to look exceptionally polished and professional.

Target a 9/10 or 10/10 enterprise-quality dashboard.

The customer should immediately understand their risk level,
what is contributing to it and what needs attention.

On the main customer screen, display a compact risk summary
containing:

- Overall residual risk score
- Risk classification
- Inherent risk score
- Previous risk score
- 30-day change
- 90-day change
- 12-month change
- Assessment completeness
- Evidence confidence
- Critical findings
- High-risk findings
- Overdue remediation
- Accepted risks
- Unknown or unverified controls
- Last assessment date
- Next assessment date
- Top three contributing risks

Example:

ACME CORPORATION

Overall Risk             78/100 HIGH
Inherent Risk            94/100 CRITICAL
Previous Risk            86/100
Improvement              8 points
Assessment Complete      92%
Evidence Confidence      84%

Critical Findings        4
High Findings            12
Overdue Actions          6
Accepted Risks           3

Top Risks

1. Internet-facing application missing critical updates
2. Incomplete administrative MFA enforcement
3. Missing outbound malicious IP reputation filtering

Provide clickable links to the underlying records.

VISUAL COMPONENTS

Implement:

- Professional risk gauge or segmented risk indicator
- Horizontal category risk bars
- Historical risk trend chart
- Risk distribution by severity
- Risk heatmap
- Protection coverage matrix
- Assessment completeness indicator
- Evidence freshness indicator
- Remediation progress
- Top risk contributors
- Projected risk after remediation
- Significant changes since last assessment

Use consistent risk colors:

0–19     Minimal      Green
20–34    Low          Light green
35–49    Moderate     Yellow
50–69    Elevated     Orange
70–84    High         Red
85–100   Critical     Dark red

Unknown = Neutral gray
Not applicable = Muted gray

Do not rely on color alone.
Include accessible text and severity labels.

A decreasing risk score should display as a positive improvement.
An increasing risk score should display as deterioration.

Design requirements:

- Excellent dark and light mode support.
- Consistent with existing ClientSt0r themes.
- Compact, information-dense desktop layout.
- Prioritize useful information above the fold.
- Responsive mobile and tablet layouts.
- No unnecessary oversized cards.
- No excessive whitespace.
- No decorative emoji.
- Consistent professional iconography.
- Accessible charts and tables.
- Expandable detail panels.
- Tooltips explaining calculations.
- Clickable findings and recommendations.
- Print-friendly presentation.
- No fabricated values or placeholder results in production.

The overview should be useful during a customer meeting without
requiring a technician to explain every component.

============================================================
4. BUSINESS AND CUSTOMER RISK PROFILE
============================================================

Build a comprehensive customer profile that establishes the
customer's inherent business risk.

Collect or link existing information for:

BUSINESS INFORMATION

- Industry
- Business type
- Number of employees
- Number of locations
- Number of remote employees
- Number of endpoints
- Number of servers
- Number of vendors
- Business operating hours
- After-hours requirements
- Geographic operating regions
- Countries requiring application access
- Countries requiring employee access
- International travel requirements
- Customer-facing technology
- Revenue dependency on technology
- Critical business processes
- Business continuity requirements
- Maximum tolerable downtime
- Estimated downtime cost
- Seasonal business requirements
- Internal IT resources
- MSP responsibilities
- Customer responsibilities
- Shared responsibilities
- Security budget
- Cyber insurance coverage
- Regulatory requirements

DATA CLASSIFICATION

- Public information
- Internal information
- Confidential information
- Personally identifiable information
- Protected health information
- Payment card information
- Financial information
- Legal and privileged information
- Intellectual property
- Government information
- Customer credentials
- Employee records
- Other regulated information

For each data classification identify:

- Where the information resides
- Which applications process it
- Where it is backed up
- Who has access
- External sharing
- Encryption
- Retention requirements
- Business impact of disclosure
- Business impact of destruction
- Business impact of unavailability

CRITICALITY

Allow classification of applications, systems, locations and
services as:

- Mission critical
- Business critical
- Important
- Standard
- Low impact

Identify dependencies between systems, applications, locations,
vendors and business processes.

Allow configurable industry-specific assessment templates.

Include initial templates for:

- Small business
- Professional services
- Legal
- Healthcare
- Financial services
- Manufacturing
- Retail
- Education
- Government
- Nonprofit
- Technology providers
- MSPs
- Custom

Allow administrators to customize templates and weights.

Industry templates must be treated as assessment starting points.
Do not automatically claim regulatory compliance.

============================================================
5. EXTERNAL EXPOSURE INVENTORY
============================================================

Create a complete inventory of externally accessible applications
and services.

Each external service must have a dedicated record linked to
existing Customer 360 documentation.

Application types should include:

- Public websites
- Customer portals
- Employee portals
- IIS applications
- Apache applications
- Nginx applications
- Exchange and OWA
- Remote Desktop
- RD Gateway
- Remote applications
- VPN
- ZTNA
- FTP
- SFTP
- APIs
- Web services
- Database services
- VoIP and PBX
- Cameras and NVRs
- Physical access control
- NAS and file sharing
- Hypervisor management
- Firewall management
- RMM and remote support
- Accounting applications
- Legal applications
- Medical applications
- ERP
- CRM
- Custom applications
- Vendor-hosted services
- Cloud applications
- Other configurable types

For every service document:

GENERAL

- Application name
- Description
- Business purpose
- Application type
- Business owner
- Technical owner
- Responsible vendor
- Responsible technician
- Business criticality
- Data classifications
- Number of users
- Customer-facing or employee-facing
- Public access required
- Reason public access is required
- Private access alternative available
- Approval for external exposure
- Last business justification review

HOSTING

- Customer office
- Specific customer location
- MSP data center
- Customer data center
- Colocation
- Public cloud
- Private cloud
- Vendor hosted
- Shared hosting
- SaaS
- Hosting provider
- Hosting region
- Associated server or appliance
- Virtualization platform
- Operating system
- Operating system version
- Application version
- Support status
- End-of-life date
- Patch responsibility
- Backup responsibility
- Security responsibility

NETWORK AND ACCESS DOCUMENTATION

- Associated domains
- Associated DNS records
- Public IP addresses
- Internal destination documentation
- Protocols and ports
- Associated firewall
- Associated firewall rules
- Associated NAT rules
- Associated network segment
- Associated reverse proxy
- Associated load balancer
- Associated WAF
- Associated certificate
- Required access countries
- Permitted access countries
- Approved source networks
- Approved user groups
- Approved devices
- Access schedules
- Vendor access requirements
- Associated exceptions
- Last rule review

EXTERNAL SAFEGUARDS

- Public exposure justified
- Source IP restrictions
- Geographic restrictions
- Geographic allowlisting
- Inbound IP reputation blocking
- Outbound IP reputation blocking
- Threat intelligence feeds
- Feed freshness
- Web application firewall
- IDS
- IPS
- Reverse proxy
- DDoS protection
- Rate limiting
- Authentication requirements
- MFA enforcement
- Conditional access
- Device trust
- Account lockout policies
- TLS configuration
- Certificate validity
- Current security patches
- Supported software
- Known exploited vulnerability status
- Application security review
- Endpoint protection
- Endpoint protection health
- Network isolation
- DMZ placement
- Least privilege
- Service account security
- Central logging
- Security alerting
- Incident response ownership
- Backup coverage
- Restore verification

Calculate an individual risk score for each external service.

Allow technicians to expand the score and see exactly which
conditions contributed to the result.

Provide an external exposure table with:

Application
Hosting location
Business criticality
Exposure type
Geo restrictions
IP reputation
WAF
MFA
Patch status
Monitoring
Risk score
Last verified

Support filtering, sorting and exporting.

A public website intended for worldwide access should not receive
the same geographic restriction penalty as an employee-only
application intended for US employees.

Make scoring context aware.

============================================================
6. INTERNAL NETWORK SECURITY
============================================================

Assess each customer location, network, VLAN, security zone and
remote workforce separately.

INTERNET AND CONTENT FILTERING

- DNS filtering
- Website category filtering
- Website content filtering
- Domain reputation filtering
- URL reputation filtering
- IP reputation filtering
- Inbound malicious IP blocking
- Outbound malicious IP blocking
- Newly registered domain filtering
- Known malicious domain filtering
- Phishing protection
- Malware download protection
- Application filtering
- File type restrictions
- Proxy and anonymizer restrictions
- Unauthorized VPN restrictions
- Encrypted traffic inspection coverage
- Safe search enforcement
- Off-network laptop protection
- Filtering exceptions
- Filtering policy ownership
- Filtering policy review dates
- Threat intelligence feed freshness

Allow documentation of website categories and their policies.

Examples:

- Malware
- Phishing
- Newly registered domains
- Gambling
- Adult content
- Piracy
- Unauthorized file sharing
- Unauthorized cloud storage
- Social media
- Streaming
- Generative AI
- Remote access software
- Personal email
- Cryptocurrency
- Other administrator-defined categories

Policy options:

- Allow
- Block
- Warn
- Monitor
- Restricted by group
- Restricted by schedule
- Not applicable
- Unknown

Do not automatically classify legitimate business usage of a
category as a security failure.

NETWORK INFRASTRUCTURE

- Firewall manufacturer
- Firewall model
- Firmware status
- Firmware support lifecycle
- Security subscription status
- Security subscription expiration
- Threat intelligence feeds
- IDS/IPS configuration and health
- Default inbound policy
- Default outbound policy
- Firewall rule review status
- Firewall logging
- Centralized management
- Configuration backups
- Configuration change monitoring
- High availability
- Internet redundancy

NETWORK SEGMENTATION

- Server isolation
- Workstation isolation
- Guest network isolation
- IoT isolation
- Camera isolation
- Voice network isolation
- Management network isolation
- Backup network isolation
- Inter-VLAN restrictions
- East-west traffic monitoring
- Network access control
- 802.1X
- Wireless encryption
- Guest wireless configuration
- Rogue device detection
- Unmanaged devices
- Administrative access restrictions
- Unused network port management

Create a visual protection coverage matrix.

Rows represent security controls.
Columns represent locations, security zones and remote workers.

Cell status:

- Verified effective
- Partially effective
- Monitoring only
- Missing
- Failed
- Unknown
- Stale
- Not applicable

Allow clicking any cell to review configuration, evidence,
exceptions and associated remediation.

============================================================
7. IDENTITY AND AUTHENTICATION
============================================================

Assess authentication by application, platform, account type
and user population.

Track actual coverage using numerator and denominator values.

Example:

Microsoft 365 MFA               48/50
Administrative MFA               4/5
VPN MFA                         22/22
Third-party application MFA      8/14
Phishing-resistant MFA           3/50
Managed device requirements     35/50

Assess:

- MFA availability
- MFA enrollment
- MFA enforcement
- MFA exceptions
- MFA method strength
- Phishing-resistant authentication
- Passkeys
- Hardware security keys
- Conditional access
- Device compliance
- Geographic access policies
- Sign-in risk policies
- Password policies
- Password manager adoption
- Single sign-on
- Legacy authentication
- Shared accounts
- Dormant accounts
- Former employee accounts
- Guest accounts
- External identities
- Service accounts
- Privileged accounts
- Separate administrator accounts
- Local administrator permissions
- Privileged access management
- Temporary elevation
- Emergency access accounts
- Administrative workstations
- Account monitoring
- Session controls
- Employee onboarding
- Employee offboarding
- Periodic access reviews
- External application permissions

Clearly distinguish between enrollment and enforcement.

MFA enrollment without enforcement must not receive full credit.

============================================================
8. ENDPOINT AND SERVER SECURITY
============================================================

Integrate existing asset data and RMM information.

Assess:

- EDR coverage
- Antivirus coverage
- Agent operational status
- Last successful agent communication
- Security intelligence update age
- Security engine update age
- Operating system security updates
- Third-party application updates
- Failed updates
- Stalled updates
- Pending reboots
- Patch policy compliance
- Unsupported operating systems
- Unsupported applications
- Known exploited vulnerabilities
- Active security detections
- Unresolved security incidents
- Disk encryption
- Secure Boot
- TPM
- Local firewall
- Application control
- Browser policies
- Browser extensions
- USB restrictions
- Removable storage exceptions
- Local administrator access
- Unauthorized software
- Unauthorized remote support tools
- Device management enrollment
- Device compliance
- Configuration baseline
- Configuration drift
- Missing or unmanaged devices
- Server hardening
- Security policy enforcement

Track independent protection states:

- Purchased
- Licensed
- Installed
- Running
- Reporting
- Updated
- Configured
- Enforced
- Verified effective
- Alert delivery validated

Installing a product alone must not provide full security credit.

Support configurable freshness thresholds and escalation periods.

A server with stale antivirus definitions, failed patches or an
unresponsive security agent should generate a finding even when
the security product is installed.

============================================================
9. REMOTE ACCESS
============================================================

Create an inventory of all remote access methods.

Include:

- Public Remote Desktop
- RD Gateway
- Remote applications
- VPN
- Zero Trust Network Access
- RMM platforms
- Remote support applications
- Unattended remote access
- Vendor remote access
- Administrative remote access
- Personal device access
- Cloud administrative access
- Third-party support access

For each method document:

- Business purpose
- Authorized users
- Authorized groups
- Authorized devices
- Authorized vendors
- Systems accessible
- Access privileges
- Public accessibility
- MFA enforcement
- Device trust
- Geographic restrictions
- Source restrictions
- Time restrictions
- Approval requirements
- Session logging
- Session recording
- Access expiration
- Last access review
- Responsible owner
- Associated exceptions

Identify unauthorized, redundant, abandoned and undocumented
remote access applications.

Support organization-specific approved software lists.

============================================================
10. EMAIL SECURITY
============================================================

Assess:

- Email provider
- Email security provider
- SPF
- DKIM
- DMARC
- DMARC enforcement
- Domain spoofing protection
- Impersonation protection
- Anti-phishing
- Anti-malware
- Attachment protection
- Link protection
- External sender identification
- External forwarding restrictions
- Suspicious mailbox rules
- Mailbox auditing
- Administrative permissions
- Shared mailbox access
- Legacy protocols
- OAuth application permissions
- Email encryption
- Email retention
- Email backup
- Compromised account monitoring
- Business email compromise procedures
- Payment change verification procedures

============================================================
11. CLOUD, SAAS AND DATA PROTECTION
============================================================

Assess:

- Microsoft 365
- Google Workspace
- Cloud infrastructure
- SaaS application inventory
- Unsanctioned applications
- Shadow IT
- External sharing
- Anonymous sharing links
- Guest accounts
- Administrative roles
- Application permissions
- OAuth grants
- Single sign-on
- Conditional access
- Managed device requirements
- Cloud configuration reviews
- Cloud audit logging
- Cloud backup
- Cloud security alerts
- Data residency
- Data retention
- Data classification
- DLP coverage
- Encryption at rest
- Encryption in transit
- USB controls
- Personal cloud storage
- Personal email restrictions
- Sensitive data locations
- Data access reviews
- Secure file sharing
- Secure disposal
- Generative AI data handling policies

Track Microsoft Secure Score separately.

Do not directly substitute Microsoft Secure Score for the
ClientSt0r risk score.

============================================================
12. BACKUP AND DISASTER RECOVERY
============================================================

Assess each critical system and application.

- Backup product
- Backup ownership
- Backup frequency
- Last successful backup
- Failed backups
- Backup monitoring
- Backup alert delivery
- Retention
- Encryption
- Immutable backups
- Offline backups
- Offsite backups
- Geographic separation
- Separate backup credentials
- Backup administrative MFA
- Backup network isolation
- Recovery point objective
- Recovery time objective
- Last restore test
- Restore test result
- Full disaster recovery test
- Documented recovery procedures
- Recovery dependencies
- Microsoft 365 backups
- SaaS backups
- Firewall configuration backups
- Network device backups
- Critical application coverage

Distinguish successful backup jobs from successful restore tests.

Document uncovered systems and recovery gaps.

============================================================
13. MONITORING AND INCIDENT RESPONSE
============================================================

Assess:

- Centralized logging
- SIEM
- SOC
- MDR
- EDR monitoring
- RMM monitoring
- Firewall monitoring
- Cloud monitoring
- Backup monitoring
- Log retention
- Log integrity
- Security alert routing
- Alert acknowledgement
- Emergency escalation
- After-hours coverage
- On-call contacts
- Ticket creation
- Alert delivery testing
- Monitoring failures
- Incident response procedures
- Incident response ownership
- Incident response exercises
- Evidence preservation procedures
- Customer notification procedures
- Cyber insurance notification procedures
- Recovery procedures
- Post-incident reviews

Allow incident records to link to affected applications, assets,
controls, findings, tickets and changes in risk.

Record incident timelines, including where available:

- Vulnerability announcement
- Vendor advisory publication
- Patch availability
- First observed suspicious activity
- First confirmed malicious activity
- Detection
- Alert generation
- Technician notification
- Acknowledgement
- Containment
- Remediation
- Verification
- Customer notification
- Incident closure

Maintain evidence sources and distinguish confirmed events from
estimates or unverified observations.

============================================================
14. ADDITIONAL ASSESSMENTS
============================================================

PHYSICAL SECURITY

- Server room access
- Network closet access
- Door access control
- Surveillance
- Visitor management
- Equipment security
- Environmental monitoring
- UPS
- Generator
- Fire protection
- Equipment disposal

THIRD-PARTY RISK

- Vendor inventory
- Vendor application access
- Vendor administrative access
- Vendor MFA
- Vendor remote access
- Security assessments
- Contractual responsibilities
- Data processing responsibilities
- Vendor incident notification
- Vendor access expiration
- Vendor offboarding
- Vendor dependencies
- Single points of failure

HUMAN RISK

- Security awareness training
- Training completion
- Phishing simulations
- Incident reporting
- Password practices
- Social engineering awareness
- Employee policies
- Acceptable use
- Personal device policies
- Remote work policies
- Onboarding and offboarding
- Policy acknowledgements

GOVERNANCE

- Cyber insurance
- Security policies
- Written procedures
- Regulatory requirements
- Risk assessments
- Change management
- Asset management
- Access reviews
- Incident response planning
- Business continuity planning
- Security review schedules
- Customer-approved exceptions

============================================================
15. SCORING ENGINE
============================================================

Build a transparent, deterministic, versioned and configurable
scoring engine.

Do not allow an LLM to independently determine numerical scores.

Maintain four independent measurements:

1. INHERENT RISK

Exposure and business impact before safeguards.

2. RESIDUAL RISK

Remaining risk after considering applicable and effective
safeguards.

This is the primary displayed risk score.

3. ASSESSMENT COMPLETENESS

Percentage of applicable assessment information completed.

Higher completeness is better.

4. EVIDENCE CONFIDENCE

Reliability, quality and freshness of supporting evidence.

Higher confidence is better.

Clearly distinguish risk scores from coverage and confidence
percentages.

INITIAL CATEGORY WEIGHTS

External exposure              18%
Identity and authentication    15%
Endpoint and server security   12%
Internal network               10%
Remote access                  10%
Backup and recovery            10%
Email security                  7%
Monitoring and response         6%
Cloud and SaaS                  4%
Data protection                 3%
Third-party risk                2%
Human risk                      2%
Physical security               1%

Total                         100%

Governance and business profile factors should influence applicable
controls, impact, assessment requirements and review frequency.

Allow administrators to customize weights, scoring thresholds,
criticality, control applicability and assessment templates.

Implement risk calculations that account for:

- Business impact
- Exposure
- Service criticality
- Data sensitivity
- Threat likelihood
- Applicable vulnerabilities
- Safeguard effectiveness
- Safeguard coverage
- Compensating controls
- Evidence freshness
- Unresolved incidents
- Dependency concentration
- Active threat intelligence

Use a documented scoring rubric.

Prevent double-counting identical findings across multiple
categories or integrations.

Prevent numerous low-risk assets from masking a critical system.

Normalize applicable category weights when categories are
legitimately not applicable.

Do not allow users to mark a category not applicable without
appropriate permissions and documented justification.

UNKNOWN INFORMATION

Unknown is not secure.
Unknown is not automatically a confirmed failure.

Maintain an uncertainty indicator and configurable conservative
treatment of missing evidence.

Do not display a misleading favorable rating when insufficient
information exists.

Support a provisional risk score where appropriate.

Display Insufficient Data when an assessment cannot reliably
be calculated.

Never present an empty assessment as zero risk.

CRITICAL OVERRIDES

Implement configurable minimum overall risk thresholds for
confirmed critical conditions.

Proposed starting defaults:

Active unresolved system compromise                 100
Applicable unmitigated known exploited
vulnerability on an internet-facing system           95
Unrestricted public RDP without MFA                  95
Unauthenticated public administrative interface      95
No recoverable backups for critical systems          85
Privileged cloud accounts without MFA                80
Unsupported internet-facing server without
effective compensating protections                   80

Store and display the triggering condition, asset, evidence,
reason and remediation requirement.

Do not silently suppress critical overrides through risk acceptance.

These are configurable product defaults requiring calibration,
not universal industry risk ratings.

CONTROL STATES

- Verified effective
- Enabled but unverified
- Partially implemented
- Monitoring only
- Missing
- Misconfigured
- Failed
- Unknown
- Stale
- Not applicable
- Compensating control
- Accepted risk

Preserve underlying control effectiveness independently from
exception and acceptance status.

Every score must be explainable.

Provide a "Why this score?" view containing:

- Category weight
- Applicable controls
- Individual control contributions
- Evidence
- Affected assets
- Effective safeguards
- Missing safeguards
- Critical overrides
- Confidence
- Applicable scoring model version
- Recommended improvements

============================================================
16. THREAT SCENARIO ENGINE
============================================================

Generate customer-specific threat scenarios based on documented
exposure, business impact and existing safeguards.

Include:

- Internet-facing application compromise
- Ransomware
- Business email compromise
- Credential theft
- Unauthorized remote access
- Data exfiltration
- Insider threats
- Vendor compromise
- Cloud account compromise
- Unauthorized file sharing
- Backup destruction
- Loss of critical infrastructure
- Physical equipment theft
- Business interruption
- Sensitive information disclosure
- Loss of critical vendor services

For each scenario display:

- Description in plain English
- Likelihood
- Business impact
- Inherent risk
- Residual risk
- Confidence
- Affected systems
- Affected applications
- Affected locations
- Affected business processes
- Relevant data classifications
- Existing safeguards
- Missing safeguards
- Recommended remediation
- Associated tickets
- Associated projects
- Estimated remediation cost
- Projected risk reduction

Provide a professional likelihood-versus-impact heatmap.

Avoid presenting estimated likelihood ratings as statistically
validated incident probabilities.

============================================================
17. THREAT INTELLIGENCE CORRELATION
============================================================

Support defensive correlation against trusted threat intelligence
and vendor advisories.

Potential sources:

- CISA Known Exploited Vulnerabilities
- NVD
- CVE records
- Microsoft security advisories
- Vendor security advisories
- Existing security integrations
- Existing vulnerability management platforms

Correlate published information with authorized, documented
customer inventory, versions and patch records.

Clearly distinguish:

- Confirmed affected
- Potentially affected
- Version unknown
- Patch status unknown
- Mitigated
- Remediated
- Not affected
- Requires verification

Provide an MSP-wide affected customer report.

Include:

- Advisory publication date
- Patch availability date
- Customer exposure
- Affected inventory
- Existing protections
- Responsible technician
- Remediation deadline
- Associated tickets
- Verification status

Use existing inventory and authorized integration data.

Do not introduce exploit testing, offensive scanning or
unauthorized probing as part of this feature.

============================================================
18. AUTOMATED ASSESSMENTS AND INTEGRATIONS
============================================================

Build an integration adapter architecture.

Support existing integrations first and provide extensibility for:

- rem0te
- OPNMGR
- m0nitor
- Microsoft 365
- Microsoft Entra
- Microsoft Intune
- Microsoft Defender
- SentinelOne
- NinjaOne
- Other RMM platforms
- Other EDR platforms
- Firewall management platforms
- DNS filtering platforms
- Secure web gateways
- Email security providers
- Backup platforms
- Vulnerability management platforms
- SIEM and SOC platforms
- Future WAF integrations

For each observation store:

- Customer
- Asset
- Control
- Source
- Observation timestamp
- Last successful synchronization
- Raw status
- Normalized status
- Evidence reference
- Confidence
- Expiration or freshness period

Allow manual documentation and verification when integrations
are unavailable.

Never fabricate integration support or successful observations.

Clearly label planned or unsupported adapters.

A disconnected integration must not silently mark a control
healthy or erase historical evidence.

Detect disagreements between manual documentation and observed
integration data.

Create review tasks when conflicting information exists.

Use read-only integrations by default.

============================================================
19. FINDINGS AND REMEDIATION
============================================================

Generate actionable findings.

Every finding should contain:

- Unique identifier
- Customer
- Title
- Description
- Category
- Severity
- Risk contribution
- Affected systems
- Business impact
- Supporting evidence
- Detection source
- First identified
- Last observed
- Responsible technician
- Responsible party
- Recommended remediation
- Estimated labor
- Estimated one-time cost
- Estimated recurring cost
- Target completion date
- Associated ticket
- Associated project
- Associated quote
- Status
- Resolution evidence
- Verification date

Statuses:

- New
- Under review
- Confirmed
- Assigned
- Scheduled
- In progress
- Awaiting customer
- Awaiting vendor
- Pending verification
- Remediated
- Accepted risk
- False positive
- Reopened

Provide actions:

- Create ticket
- Create project
- Create quote
- Assign technician
- Schedule review
- Request customer approval
- Document exception
- Accept risk
- Attach evidence
- Verify remediation
- Recalculate risk

Avoid duplicate findings and duplicate tickets.

Reopen previously resolved findings when evidence confirms
the condition has returned.

Ticket closure alone must not automatically prove remediation.

============================================================
20. WHAT-IF ANALYSIS AND REMEDIATION PLANNING
============================================================

Build an interactive risk reduction planner.

Allow technicians to select proposed improvements and display:

- Current risk
- Projected risk
- Projected risk reduction
- One-time costs
- Monthly recurring costs
- Annual recurring costs
- Estimated labor
- Implementation priority
- Dependencies
- Remaining critical findings
- Remaining risk
- Recommended implementation order

Example:

Current risk: 78

Enable geographic restrictions
Enable inbound and outbound IP reputation
Enforce administrative MFA
Remediate outstanding security updates
Implement WAF
Implement immutable backups
Implement centralized monitoring

Projected risk: 34

Recalculate the complete scenario through the actual scoring
engine.

Do not simply add individual projected reductions because
controls may overlap.

Keep projected improvements separate from verified improvements.

Never change the actual risk assessment until remediation has
been verified.

Allow converting selected recommendations into quotes, projects
and tickets using existing ClientSt0r functionality.

============================================================
21. RISK ACCEPTANCE AND CUSTOMER DECISIONS
============================================================

Implement formal risk acceptance and exception management.

Record:

- Identified risk
- Affected assets
- Business impact
- Recommended remediation
- Estimated cost
- Customer decision
- Reason for declining
- Compensating controls
- Responsible customer representative
- Technician
- Approval date
- Acceptance date
- Expiration date
- Next review date
- Supporting documents
- Electronic acknowledgement
- Associated correspondence
- Full change history

Support:

- Approved
- Declined
- Deferred
- Accepted risk
- Temporary exception
- Pending approval
- Expired
- Revoked

Accepted risks must remain visible in the residual risk score.

Risk acceptance is an administrative decision and does not
automatically reduce the underlying technical risk.

Generate reminders for expiring exceptions and overdue reviews.

Support customer-facing risk acknowledgement documents.

Do not represent these documents as guaranteed legal protection
or automatic regulatory compliance.

============================================================
22. CUSTOMER-FACING REPORTS
============================================================

This is a high-priority requirement.

Integrate the assessment directly into existing client reports,
monthly reports and quarterly business review reports.

Create a dedicated professional Security & Risk Assessment report.

Support:

- Customer portal presentation
- Printable HTML
- PDF
- Scheduled reports
- Customer-branded reports
- MSP-branded reports
- White-label reports
- Configurable report sections
- Executive summary
- Detailed technical appendix

CUSTOMER EXECUTIVE REPORT

Page 1 should be visually impressive, concise and immediately
understandable.

Include:

- Customer logo
- MSP logo
- Reporting period
- Overall risk score
- Risk classification
- Previous risk score
- Improvement or deterioration
- Industry and business profile summary
- Category risk bars
- Historical risk trend
- Critical findings
- Top five business risks
- Top five recommended improvements
- Assessment completeness
- Evidence confidence
- Last verification date

Additional pages:

1. Business and technology exposure summary
2. External application exposure
3. Internal protection coverage
4. Identity and MFA coverage
5. Endpoint and server protection
6. Email and cloud protection
7. Data protection and backup readiness
8. Threat likelihood and impact matrix
9. Improvements completed during reporting period
10. Outstanding recommendations
11. Proposed remediation roadmap
12. Estimated implementation costs
13. Projected risk reduction
14. Customer decisions and accepted risks
15. Next assessment and review date

CUSTOMER REPORT LANGUAGE

Explain findings in straightforward business language.

Example:

"Three business applications are accessible from the internet
without geographic access restrictions. Two are intended only
for employees located in the United States. Restricting access
to approved regions would reduce unnecessary exposure."

Provide:

- What we found
- Why it matters
- What is currently protecting you
- What we recommend
- What it will cost
- How it affects your risk

Avoid unnecessary technical jargon and fear-based sales language.

INTERNAL TECHNICAL REPORT

Include detailed evidence, configuration references, affected
assets, control status, technical remediation, integration sources,
verification history and technician responsibilities.

Protect sensitive infrastructure details.

Customer-facing reports must not expose internal-only notes,
credentials, sensitive configuration, unauthorized customer data
or unnecessary infrastructure information.

Provide a report preview before generation.

Ensure clean PDF pagination, readable charts, proper margins,
no clipped content and no split headings.

Reports must look professionally designed and suitable for
presentation to business owners, executives and boards.

============================================================
23. MSP-WIDE SECURITY DASHBOARD
============================================================

Create a global Threat & Exposure dashboard.

Display:

- Total customers
- Customers assessed
- Customers without current assessments
- Average residual risk
- Critical-risk customers
- High-risk customers
- Customers improving
- Customers deteriorating
- Critical unresolved findings
- Overdue remediation
- Expiring accepted risks
- Stale assessments
- Unverified safeguards
- Integration failures
- Risk distribution
- Most common security gaps
- Highest-risk applications
- Highest-risk locations
- Recent significant changes

Provide a sortable customer table:

Customer
Industry
Overall risk
External risk
Internal risk
Identity risk
Endpoint risk
Remote access risk
Critical findings
Assessment completeness
Confidence
30-day change
Last assessment
Assigned technician

Provide saved filters and clickable queries for:

- Public-facing applications
- Missing inbound reputation filtering
- Missing outbound reputation filtering
- Missing geographic restrictions
- Unsupported external systems
- Public remote desktop exposure
- Incomplete MFA
- Missing administrative MFA
- Stale antivirus updates
- Failed security updates
- Missing EDR
- Unresponsive security agents
- Missing backup coverage
- Overdue restore tests
- Unauthorized remote access software
- High-risk vendor access
- Customers affected by new advisories
- Declined recommendations
- Overdue customer reviews

Respect existing customer access restrictions on all results,
counts, charts, exports, search results and background jobs.

============================================================
24. HISTORICAL REPORTING AND CHANGE TRACKING
============================================================

Store immutable assessment snapshots.

Support:

- Daily snapshots
- Weekly snapshots
- Monthly snapshots
- Manual assessments
- Before-and-after remediation snapshots
- Quarterly business review snapshots
- Incident-related snapshots

Track:

- Previous score
- New score
- Reason for change
- Controls changed
- Findings opened
- Findings resolved
- Assets added
- Assets removed
- Evidence changes
- Scoring model version
- Policy changes
- Technician
- Timestamp

Allow historical comparisons at:

- 7 days
- 30 days
- 90 days
- 6 months
- 12 months
- Custom date range

Distinguish actual security improvements from score changes
caused by changes to the scoring methodology.

Allow historical reports to reproduce the assessment as it
existed at the time.

Generate a security improvement timeline suitable for customer
meetings.

============================================================
25. OPTIONAL AI ASSISTANCE
============================================================

Integrate with existing optional ClientSt0r AI functionality.

Allow AI assistance with:

- Executive summaries
- Plain-English explanations
- Technician recommendations
- Customer recommendations
- Identifying documentation gaps
- Summarizing evidence
- Remediation planning
- Quarterly business review narratives
- Drafting customer communications
- Explaining score changes
- Prioritizing confirmed findings

AI must not:

- Independently determine numerical risk scores
- Invent security findings
- Invent evidence
- Mark controls verified
- Approve exceptions
- Accept risks
- Close findings
- Make production configuration changes
- Automatically send customer communications

Reference the underlying records supporting generated statements.

Use existing credential redaction, privacy protections and
customer isolation.

All core functionality must work without AI.

============================================================
26. ASSESSMENT WIZARD
============================================================

Create a guided assessment wizard for new and existing customers.

Automatically populate information already known to ClientSt0r.

Ask conditional questions.

Examples:

If no externally hosted applications exist, skip irrelevant
external application questions after verification.

If the customer uses Microsoft 365, show relevant Microsoft 365
security questions.

If remote access exists, request the access methods, authorized
users, safeguards and MFA enforcement.

If a customer handles regulated data, present the relevant
additional assessment requirements.

Support:

- Save and resume
- Progress indicator
- Assigned sections
- Multiple technicians
- Evidence attachments
- Comments
- Unknown responses
- Not applicable with justification
- Bulk updates
- Reusable location profiles
- Reusable security standards
- Customer questionnaires
- Customer portal responses
- Technician verification
- Review and approval
- Assessment expiration

Customer-provided answers should remain identified as
self-reported until appropriately verified.

Allow technicians to complete the assessment incrementally
during onboarding and normal support work.

============================================================
27. SETTINGS AND PERMISSIONS
============================================================

All major features must be independently configurable.

Add administrative settings for:

- Threat assessment module
- Customer risk dashboard
- MSP risk dashboard
- Assessment wizard
- External exposure inventory
- Threat intelligence
- Automated scoring
- Historical snapshots
- Customer questionnaires
- Customer-facing risk visibility
- Customer reports
- Technical reports
- AI assistance
- Automated findings
- Automated ticket creation
- Remediation planning
- Cost recommendations
- Risk acceptance
- Electronic acknowledgement
- Scheduled assessments
- Notification rules
- Integration adapters

Provide granular permissions for:

- View risk scores
- View assessment details
- View sensitive infrastructure
- Create assessments
- Edit assessments
- Verify controls
- Manage evidence
- Manage findings
- Resolve findings
- Approve exceptions
- Accept risk
- Manage scoring
- Manage templates
- Manage integrations
- View internal recommendations
- View costs
- Generate reports
- Publish customer reports
- View historical assessments
- Manage notifications
- Export data
- View global dashboard

Enforce permissions server-side throughout UI, API, exports,
reports, notifications, search and background processing.

Follow existing tenant isolation and customer access models.

Disabling a module must preserve existing data.

============================================================
28. SECURITY, PERFORMANCE AND ARCHITECTURE
============================================================

Use established ClientSt0r architecture and coding conventions.

Requirements:

- Strict tenant and customer isolation
- Secure evidence storage
- Granular authorization
- Audit logging
- Input validation
- Secure file handling
- Protection against unauthorized object access
- Secure report generation
- Credential redaction
- Safe handling of integration data
- Secure background jobs
- Transactional updates
- Idempotent synchronization
- Database indexing
- Efficient aggregation
- Pagination
- Caching where appropriate
- Incremental recalculation
- Avoid N+1 queries
- Avoid unnecessary full inventory recalculations
- Graceful handling of unavailable integrations
- Configurable evidence retention
- Migration and rollback documentation

Existing customer screens must remain fast.

Do not initiate slow external integration calls during normal
customer page rendering.

Use background processing for synchronization and expensive
recalculations.

============================================================
29. TESTING AND QUALITY ASSURANCE
============================================================

Implement automated tests covering:

- Every score boundary
- Correct scoring direction
- Category weighting
- Critical overrides
- Unknown information
- Insufficient data
- Not applicable controls
- Compensating controls
- Accepted risks
- Expired exceptions
- Expired evidence
- Partial MFA coverage
- Stale security definitions
- Disconnected integrations
- Duplicate findings
- Reopened findings
- Remediation verification
- Historical snapshots
- Scoring model changes
- What-if calculations
- Customer isolation
- Permission restrictions
- Customer portal visibility
- Report redaction
- PDF generation
- Feature toggles
- Background jobs
- API authorization
- Database migrations
- Dashboard performance

Explicitly test these scenarios:

1. A customer with no completed assessment must not show
   zero risk.

2. A customer with one critically exposed server and 500
   healthy workstations must retain appropriate critical risk.

3. Accepting a risk must not reduce its technical risk score.

4. Installing EDR without verifying its operational status
   must not provide full credit.

5. Enabling MFA for only 50% of users must show partial coverage.

6. An integration outage must not mark affected controls healthy.

7. Resolving a ticket without verifying remediation must not
   automatically reduce risk.

8. A legitimate public website must not be penalized merely
   because worldwide access is required.

9. A score decreasing from 85 to 45 must display as improvement.

10. A score increasing from 20 to 65 must display as deterioration.

11. A what-if scenario must not change the actual risk score.

12. A customer must never see another customer's assessment.

13. An unknown patch status must never be presented as a
    confirmed vulnerable or confirmed patched system.

14. A change in scoring methodology must be distinguishable
    from a change in actual security posture.

Test desktop, tablet, mobile, dark mode, light mode and PDF
rendering.

Use realistic synthetic demonstration customers with different
business types, exposure levels and assessment completeness.

Never use production customer information as demonstration data.

============================================================
30. DOCUMENTATION AND IMPLEMENTATION
============================================================

Create and maintain a detailed implementation roadmap.

Recommended phases:

Phase 1
Existing architecture review, data models, permissions,
feature flags, business profiles and scoring foundation.

Phase 2
Assessment wizard, external exposure inventory, internal network
assessment and all remaining security categories.

Phase 3
Customer 360 dashboard, MSP dashboard, visualizations,
findings and historical assessments.

Phase 4
Customer-facing reports, technical reports, PDF presentation
and quarterly business reviews.

Phase 5
Remediation planner, ticketing, projects, quotes, customer
decisions and risk acceptance.

Phase 6
Integration adapters, automated evidence collection and
threat intelligence correlation.

Phase 7
Optional AI assistance, optimization, accessibility, testing,
documentation and final UI refinement.

Complete each phase with appropriate testing before marking it
complete.

Maintain a persistent checklist of all requirements and update
it as implementation progresses.

Document:

- Feature architecture
- Data model
- Scoring methodology
- Category weights
- Critical overrides
- Control definitions
- Assessment templates
- Integration capabilities
- Evidence verification
- Permissions
- Customer portal behavior
- Report generation
- Administrative configuration
- API endpoints
- Migration procedures
- Testing results
- Known limitations

Update the GitHub README, feature documentation, product roadmap,
changelog and screenshots after functionality is implemented
and verified.

Do not claim planned features are implemented.

Do not remove existing screenshots, walkthroughs, completion
tracking or existing functionality.

Provide a final implementation summary that identifies:

- Completed functionality
- Modified components
- Database migrations
- New permissions
- New feature toggles
- Test results
- Screenshots
- Performance results
- Remaining work
- Known limitations

FINAL PRODUCT GOAL

An MSP should be able to open any customer in ClientSt0r and
immediately answer:

What does this customer have?

What applications and services are exposed?

Where are those applications hosted?

Who has access?

What protections are actually enforced?

What potential threats are relevant?

What is missing?

What has changed?

What needs immediate attention?

What should we recommend?

What will it cost?

How much risk could we reduce?

What has the customer already approved or declined?

How has their security improved over time?

The entire experience should feel like a native, polished,
enterprise-grade security assessment and risk management platform
built directly into ClientSt0r.

Implement this comprehensively. Do not reduce it to a simple
questionnaire, static checklist or cosmetic dashboard.

Begin by reviewing the existing implementation, creating the
persistent roadmap and then implementing the phases in order.
