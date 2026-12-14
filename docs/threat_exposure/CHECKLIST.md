# Threat & Exposure Assessment — requirement checklist

Persistent checklist of every requirement in [REQUIREMENTS.md](REQUIREMENTS.md) (the owner's specification) and the
owner directions of 2026-12-11, grouped by section, with the roadmap id that delivers it. Every agent working on
Phase 118 updates the rows it delivers in the same commit as the code: `planned`, `partial vX — what is missing`,
or `done vX` (done only with code and tests; never for planned work). Cross-cutting rules (sections 28-29) are
checked by every id; their row names the id that owns the shared mechanism.

Status values: **planned** · **partial** · **done**.


## 1. Existing Architecture And Functionality

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 1.1 | | Before implementing anything: Review the existing Customer 360 implementation. | 118.1 | done v3.17.NEXT |
| 1.2 | | Before implementing anything: Review existing customer health scoring. | 118.1 | done v3.17.NEXT |
| 1.3 | | Before implementing anything: Review existing security controls and assessments. | 118.1 | done v3.17.NEXT |
| 1.4 | | Before implementing anything: Review existing asset management. | 118.1 | done v3.17.NEXT |
| 1.5 | | Before implementing anything: Review existing application and hosting documentation. | 118.1 | done v3.17.NEXT |
| 1.6 | | Before implementing anything: Review existing domains, DNS and certificate functionality. | 118.1 | done v3.17.NEXT |
| 1.7 | | Before implementing anything: Review existing network and firewall documentation. | 118.1 | done v3.17.NEXT |
| 1.8 | | Before implementing anything: Review existing Microsoft 365 integrations. | 118.1 | done v3.17.NEXT |
| 1.9 | | Before implementing anything: Review existing RMM and security integrations. | 118.1 | done v3.17.NEXT |
| 1.10 | | Before implementing anything: Review existing backup and disaster recovery functionality. | 118.1 | done v3.17.NEXT |
| 1.11 | | Before implementing anything: Review existing reporting and PDF generation. | 118.1 | done v3.17.NEXT |
| 1.12 | | Before implementing anything: Review existing ticketing, projects and quoting. | 118.1 | done v3.17.NEXT |
| 1.13 | | Before implementing anything: Review existing permissions and feature toggles. | 118.1 | done v3.17.NEXT |
| 1.14 | | Before implementing anything: Review the existing UI design system and themes. | 118.1 | done v3.17.NEXT |
| 1.15 | | Reuse and extend existing functionality wherever possible. | 118.1 | done v3.17.NEXT |
| 1.16 | | Do not create duplicate records or require technicians to enter information already stored elsewhere in Clientst0r. | 118.1 | done v3.17.NEXT |
| 1.17 | | Preserve existing functionality, permissions, API compatibility, customer boundaries, historical data and integrations. | 118.1 | done v3.17.NEXT |
| 1.18 | | Keep the threat risk score independent from the existing customer health score. | 118.1 | done v3.17.NEXT |
| 1.19 | | Allow an optional, configurable contribution to the customer health score, accounting for the opposite scoring directions. | 118.27 | done v3.17.NEXT |
| 1.20 | | Build this as a modular feature that can operate independently without requiring any external integration or paid service. | 118.1 | done v3.17.NEXT |

## 2. Customer 360 — Risk Profile

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 2.1 | | Create a dedicated Threat & Exposure section within Customer 360. | 118.16 | done v3.17.NEXT |
| 2.2 | | Make the overall risk assessment immediately visible on the main customer screen without requiring navigation through multiple tabs. | 118.16 | done v3.17.NEXT |
| 2.3 | | Provide the following sections: Executive Overview | 118.16 | done v3.17.NEXT |
| 2.4 | | Provide the following sections: Business Risk Profile | 118.16 | done v3.17.NEXT |
| 2.5 | | Provide the following sections: External Exposure | 118.16 | done v3.17.NEXT |
| 2.6 | | Provide the following sections: Internal Network Security | 118.16 | done v3.17.NEXT |
| 2.7 | | Provide the following sections: Identity and Authentication | 118.16 | done v3.17.NEXT |
| 2.8 | | Provide the following sections: Endpoint and Server Security | 118.16 | done v3.17.NEXT |
| 2.9 | | Provide the following sections: Remote Access | 118.16 | done v3.17.NEXT |
| 2.10 | | Provide the following sections: Email Security | 118.16 | done v3.17.NEXT |
| 2.11 | | Provide the following sections: Cloud and SaaS Security | 118.16 | done v3.17.NEXT |
| 2.12 | | Provide the following sections: Data Protection | 118.16 | done v3.17.NEXT |
| 2.13 | | Provide the following sections: Backup and Disaster Recovery | 118.16 | done v3.17.NEXT |
| 2.14 | | Provide the following sections: Monitoring and Incident Response | 118.16 | done v3.17.NEXT |
| 2.15 | | Provide the following sections: Physical Security | 118.16 | done v3.17.NEXT |
| 2.16 | | Provide the following sections: Third-Party and Vendor Risk | 118.16 | done v3.17.NEXT |
| 2.17 | | Provide the following sections: Human Risk and Security Awareness | 118.16 | done v3.17.NEXT |
| 2.18 | | Provide the following sections: Governance and Compliance | 118.16 | done v3.17.NEXT |
| 2.19 | | Provide the following sections: Threat Scenarios | 118.16 | done v3.17.NEXT — the navigation entry (118.16) now draws the scenario list and heatmap in place (118.20) |
| 2.20 | | Provide the following sections: Findings and Recommendations | 118.16 | done v3.17.NEXT — the grouped navigation entry opens the findings list (118.17) |
| 2.21 | | Provide the following sections: Remediation Roadmap | 118.16 | done v3.17.NEXT — the navigation entry now lists the saved (projected) plans and opens the what-if planner (118.21) |
| 2.22 | | Provide the following sections: Risk Acceptance and Exceptions | 118.16 | done v3.17.NEXT — the grouped navigation entry opens the customer decisions register (118.22) |
| 2.23 | | Provide the following sections: Assessment History | 118.16 | done v3.17.NEXT — the grouped navigation entry opens the history and snapshots page (118.18) |
| 2.24 | | Provide the following sections: Reports | 118.16 | done v3.17.NEXT — the Customer 360 entry opens the reports page (118.23) |
| 2.25 | | Use organized secondary navigation, grouped sections or a compact sidebar. | 118.16 | done v3.17.NEXT |
| 2.26 | | Avoid creating an excessively long horizontal row of tabs. | 118.16 | done v3.17.NEXT |

## 3. Customer Overview — Ui And Visual Presentation

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 3.1 | | This needs to look exceptionally polished and professional. | 118.16 | done v3.17.NEXT |
| 3.2 | | Target a 9/10 or 10/10 enterprise-quality dashboard. | 118.16 | done v3.17.NEXT |
| 3.3 | | The customer should immediately understand their risk level, what is contributing to it and what needs attention. | 118.16 | done v3.17.NEXT |
| 3.4 | | On the main customer screen, display a compact risk summary containing: Overall residual risk score | 118.16 | done v3.17.NEXT |
| 3.5 | | On the main customer screen, display a compact risk summary containing: Risk classification | 118.16 | done v3.17.NEXT |
| 3.6 | | On the main customer screen, display a compact risk summary containing: Inherent risk score | 118.16 | done v3.17.NEXT |
| 3.7 | | On the main customer screen, display a compact risk summary containing: Previous risk score | 118.16 | done v3.17.NEXT |
| 3.8 | | On the main customer screen, display a compact risk summary containing: 30-day change | 118.16 | done v3.17.NEXT |
| 3.9 | | On the main customer screen, display a compact risk summary containing: 90-day change | 118.16 | done v3.17.NEXT |
| 3.10 | | On the main customer screen, display a compact risk summary containing: 12-month change | 118.16 | done v3.17.NEXT |
| 3.11 | | On the main customer screen, display a compact risk summary containing: Assessment completeness | 118.16 | done v3.17.NEXT |
| 3.12 | | On the main customer screen, display a compact risk summary containing: Evidence confidence | 118.16 | done v3.17.NEXT |
| 3.13 | | On the main customer screen, display a compact risk summary containing: Critical findings | 118.16 | done v3.17.NEXT — open findings by severity; "—" until findings are recorded (118.17 creates them) |
| 3.14 | | On the main customer screen, display a compact risk summary containing: High-risk findings | 118.16 | done v3.17.NEXT — open findings by severity; "—" until findings are recorded (118.17 creates them) |
| 3.15 | | On the main customer screen, display a compact risk summary containing: Overdue remediation | 118.16 | done v3.17.NEXT — open findings past their target date; "—" until findings are recorded |
| 3.16 | | On the main customer screen, display a compact risk summary containing: Accepted risks | 118.16 | done v3.17.NEXT |
| 3.17 | | On the main customer screen, display a compact risk summary containing: Unknown or unverified controls | 118.16 | done v3.17.NEXT |
| 3.18 | | On the main customer screen, display a compact risk summary containing: Last assessment date | 118.16 | done v3.17.NEXT |
| 3.19 | | On the main customer screen, display a compact risk summary containing: Next assessment date | 118.16 | done v3.17.NEXT |
| 3.20 | | On the main customer screen, display a compact risk summary containing: Top three contributing risks | 118.16 | done v3.17.NEXT |
| 3.21 | Acme Corporation | Overall Risk             78/100 HIGH Inherent Risk            94/100 CRITICAL Previous Risk            86/100 Improvement              8 points Assessment Complete      92% Evidence Confidence      84% | 118.16 | done v3.17.NEXT |
| 3.22 | Acme Corporation | Critical Findings        4 High Findings            12 Overdue Actions          6 Accepted Risks           3 | 118.16 | done v3.17.NEXT |
| 3.23 | Acme Corporation | Top Risks | 118.16 | done v3.17.NEXT |
| 3.24 | Acme Corporation | 1. Internet-facing application missing critical updates 2. Incomplete administrative MFA enforcement 3. Missing outbound malicious IP reputation filtering | 118.16 | done v3.17.NEXT |
| 3.25 | Acme Corporation | Provide clickable links to the underlying records. | 118.16 | done v3.17.NEXT |
| 3.26 | Visual Components | Implement: Professional risk gauge or segmented risk indicator | 118.16 | done v3.17.NEXT |
| 3.27 | Visual Components | Implement: Horizontal category risk bars | 118.16 | done v3.17.NEXT |
| 3.28 | Visual Components | Implement: Historical risk trend chart | 118.16 | done v3.17.NEXT |
| 3.29 | Visual Components | Implement: Risk distribution by severity | 118.16 | done v3.17.NEXT — open findings by severity (stacked bar and legend); empty state until findings exist |
| 3.30 | Visual Components | Implement: Risk heatmap | 118.16 | done v3.17.NEXT — category heatmap (inherent, residual, completeness, confidence); the likelihood x impact scenario heatmap is in the Threat scenarios section (118.20) |
| 3.31 | Visual Components | Implement: Protection coverage matrix | 118.16 | done v3.17.NEXT — coverage summary per category from the stored result, linking the 118.6 network matrix |
| 3.32 | Visual Components | Implement: Assessment completeness indicator | 118.16 | done v3.17.NEXT |
| 3.33 | Visual Components | Implement: Evidence freshness indicator | 118.16 | done v3.17.NEXT |
| 3.34 | Visual Components | Implement: Remediation progress | 118.16 | done v3.17.NEXT — remediated against remediated + open findings, with the overdue count (from the findings lifecycle, 118.17) |
| 3.35 | Visual Components | Implement: Top risk contributors | 118.16 | done v3.17.NEXT |
| 3.36 | Visual Components | Implement: Projected risk after remediation | 118.16 | done v3.17.NEXT — shows the latest saved plan's projection (118.21), labelled projected; the empty state stays without a plan |
| 3.37 | Visual Components | Implement: Significant changes since last assessment | 118.16 | done v3.17.NEXT |
| 3.38 | Visual Components | 0–19     Minimal      Green 20–34    Low          Light green 35–49    Moderate     Yellow 50–69    Elevated     Orange 70–84    High         Red 85–100   Critical     Dark red | 118.16 | done v3.17.NEXT |
| 3.39 | Visual Components | Unknown = Neutral gray Not applicable = Muted gray | 118.16 | done v3.17.NEXT |
| 3.40 | Visual Components | Do not rely on color alone. Include accessible text and severity labels. | 118.16 | done v3.17.NEXT |
| 3.41 | Visual Components | A decreasing risk score should display as a positive improvement. An increasing risk score should display as deterioration. | 118.16 | done v3.17.NEXT |
| 3.42 | Visual Components | Design requirements: Excellent dark and light mode support. | 118.16 | done v3.17.NEXT |
| 3.43 | Visual Components | Design requirements: Consistent with existing Clientst0r themes. | 118.16 | done v3.17.NEXT |
| 3.44 | Visual Components | Design requirements: Compact, information-dense desktop layout. | 118.16 | done v3.17.NEXT |
| 3.45 | Visual Components | Design requirements: Prioritize useful information above the fold. | 118.16 | done v3.17.NEXT |
| 3.46 | Visual Components | Design requirements: Responsive mobile and tablet layouts. | 118.16 | done v3.17.NEXT |
| 3.47 | Visual Components | Design requirements: No unnecessary oversized cards. | 118.16 | done v3.17.NEXT |
| 3.48 | Visual Components | Design requirements: No excessive whitespace. | 118.16 | done v3.17.NEXT |
| 3.49 | Visual Components | Design requirements: No decorative emoji. | 118.16 | done v3.17.NEXT |
| 3.50 | Visual Components | Design requirements: Consistent professional iconography. | 118.16 | done v3.17.NEXT |
| 3.51 | Visual Components | Design requirements: Accessible charts and tables. | 118.16 | done v3.17.NEXT |
| 3.52 | Visual Components | Design requirements: Expandable detail panels. | 118.16 | done v3.17.NEXT |
| 3.53 | Visual Components | Design requirements: Tooltips explaining calculations. | 118.16 | done v3.17.NEXT |
| 3.54 | Visual Components | Design requirements: Clickable findings and recommendations. | 118.16 | done v3.17.NEXT |
| 3.55 | Visual Components | Design requirements: Print-friendly presentation. | 118.16 | done v3.17.NEXT |
| 3.56 | Visual Components | Design requirements: No fabricated values or placeholder results in production. | 118.16 | done v3.17.NEXT |
| 3.57 | Visual Components | The overview should be useful during a customer meeting without requiring a technician to explain every component. | 118.16 | done v3.17.NEXT |

## 4. Business And Customer Risk Profile

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 4.1 | | Build a comprehensive customer profile that establishes the customer's inherent business risk. | 118.4 | done v3.17.NEXT |
| 4.2 | Business Information | Collect or link existing information for: Industry | 118.4 | done v3.17.NEXT |
| 4.3 | Business Information | Collect or link existing information for: Business type | 118.4 | done v3.17.NEXT |
| 4.4 | Business Information | Collect or link existing information for: Number of employees | 118.4 | done v3.17.NEXT |
| 4.5 | Business Information | Collect or link existing information for: Number of locations | 118.4 | done v3.17.NEXT |
| 4.6 | Business Information | Collect or link existing information for: Number of remote employees | 118.4 | done v3.17.NEXT |
| 4.7 | Business Information | Collect or link existing information for: Number of endpoints | 118.4 | done v3.17.NEXT |
| 4.8 | Business Information | Collect or link existing information for: Number of servers | 118.4 | done v3.17.NEXT |
| 4.9 | Business Information | Collect or link existing information for: Number of vendors | 118.4 | done v3.17.NEXT |
| 4.10 | Business Information | Collect or link existing information for: Business operating hours | 118.4 | done v3.17.NEXT |
| 4.11 | Business Information | Collect or link existing information for: After-hours requirements | 118.4 | done v3.17.NEXT |
| 4.12 | Business Information | Collect or link existing information for: Geographic operating regions | 118.4 | done v3.17.NEXT |
| 4.13 | Business Information | Collect or link existing information for: Countries requiring application access | 118.4 | done v3.17.NEXT |
| 4.14 | Business Information | Collect or link existing information for: Countries requiring employee access | 118.4 | done v3.17.NEXT |
| 4.15 | Business Information | Collect or link existing information for: International travel requirements | 118.4 | done v3.17.NEXT |
| 4.16 | Business Information | Collect or link existing information for: Customer-facing technology | 118.4 | done v3.17.NEXT |
| 4.17 | Business Information | Collect or link existing information for: Revenue dependency on technology | 118.4 | done v3.17.NEXT |
| 4.18 | Business Information | Collect or link existing information for: Critical business processes | 118.4 | done v3.17.NEXT |
| 4.19 | Business Information | Collect or link existing information for: Business continuity requirements | 118.4 | done v3.17.NEXT |
| 4.20 | Business Information | Collect or link existing information for: Maximum tolerable downtime | 118.4 | done v3.17.NEXT |
| 4.21 | Business Information | Collect or link existing information for: Estimated downtime cost | 118.4 | done v3.17.NEXT |
| 4.22 | Business Information | Collect or link existing information for: Seasonal business requirements | 118.4 | done v3.17.NEXT |
| 4.23 | Business Information | Collect or link existing information for: Internal IT resources | 118.4 | done v3.17.NEXT |
| 4.24 | Business Information | Collect or link existing information for: MSP responsibilities | 118.4 | done v3.17.NEXT |
| 4.25 | Business Information | Collect or link existing information for: Customer responsibilities | 118.4 | done v3.17.NEXT |
| 4.26 | Business Information | Collect or link existing information for: Shared responsibilities | 118.4 | done v3.17.NEXT |
| 4.27 | Business Information | Collect or link existing information for: Security budget | 118.4 | done v3.17.NEXT |
| 4.28 | Business Information | Collect or link existing information for: Cyber insurance coverage | 118.4 | done v3.17.NEXT |
| 4.29 | Business Information | Collect or link existing information for: Regulatory requirements | 118.4 | done v3.17.NEXT |
| 4.30 | Data Classification | Collect or link existing information for: Public information | 118.4 | done v3.17.NEXT |
| 4.31 | Data Classification | Collect or link existing information for: Internal information | 118.4 | done v3.17.NEXT |
| 4.32 | Data Classification | Collect or link existing information for: Confidential information | 118.4 | done v3.17.NEXT |
| 4.33 | Data Classification | Collect or link existing information for: Personally identifiable information | 118.4 | done v3.17.NEXT |
| 4.34 | Data Classification | Collect or link existing information for: Protected health information | 118.4 | done v3.17.NEXT |
| 4.35 | Data Classification | Collect or link existing information for: Payment card information | 118.4 | done v3.17.NEXT |
| 4.36 | Data Classification | Collect or link existing information for: Financial information | 118.4 | done v3.17.NEXT |
| 4.37 | Data Classification | Collect or link existing information for: Legal and privileged information | 118.4 | done v3.17.NEXT |
| 4.38 | Data Classification | Collect or link existing information for: Intellectual property | 118.4 | done v3.17.NEXT |
| 4.39 | Data Classification | Collect or link existing information for: Government information | 118.4 | done v3.17.NEXT |
| 4.40 | Data Classification | Collect or link existing information for: Customer credentials | 118.4 | done v3.17.NEXT |
| 4.41 | Data Classification | Collect or link existing information for: Employee records | 118.4 | done v3.17.NEXT |
| 4.42 | Data Classification | Collect or link existing information for: Other regulated information | 118.4 | done v3.17.NEXT |
| 4.43 | Data Classification | For each data classification identify: Where the information resides | 118.4 | done v3.17.NEXT |
| 4.44 | Data Classification | For each data classification identify: Which applications process it | 118.4 | done v3.17.NEXT |
| 4.45 | Data Classification | For each data classification identify: Where it is backed up | 118.4 | done v3.17.NEXT |
| 4.46 | Data Classification | For each data classification identify: Who has access | 118.4 | done v3.17.NEXT |
| 4.47 | Data Classification | For each data classification identify: External sharing | 118.4 | done v3.17.NEXT |
| 4.48 | Data Classification | For each data classification identify: Encryption | 118.4 | done v3.17.NEXT |
| 4.49 | Data Classification | For each data classification identify: Retention requirements | 118.4 | done v3.17.NEXT |
| 4.50 | Data Classification | For each data classification identify: Business impact of disclosure | 118.4 | done v3.17.NEXT |
| 4.51 | Data Classification | For each data classification identify: Business impact of destruction | 118.4 | done v3.17.NEXT |
| 4.52 | Data Classification | For each data classification identify: Business impact of unavailability | 118.4 | done v3.17.NEXT |
| 4.53 | Criticality | Allow classification of applications, systems, locations and services as: Mission critical | 118.4 | done v3.17.NEXT |
| 4.54 | Criticality | Allow classification of applications, systems, locations and services as: Business critical | 118.4 | done v3.17.NEXT |
| 4.55 | Criticality | Allow classification of applications, systems, locations and services as: Important | 118.4 | done v3.17.NEXT |
| 4.56 | Criticality | Allow classification of applications, systems, locations and services as: Standard | 118.4 | done v3.17.NEXT |
| 4.57 | Criticality | Allow classification of applications, systems, locations and services as: Low impact | 118.4 | done v3.17.NEXT |
| 4.58 | Criticality | Identify dependencies between systems, applications, locations, vendors and business processes. | 118.4 | done v3.17.NEXT |
| 4.59 | Criticality | Allow configurable industry-specific assessment templates. | 118.4 | done v3.17.NEXT |
| 4.60 | Criticality | Include initial templates for: Small business | 118.4 | done v3.17.NEXT |
| 4.61 | Criticality | Include initial templates for: Professional services | 118.4 | done v3.17.NEXT |
| 4.62 | Criticality | Include initial templates for: Legal | 118.4 | done v3.17.NEXT |
| 4.63 | Criticality | Include initial templates for: Healthcare | 118.4 | done v3.17.NEXT |
| 4.64 | Criticality | Include initial templates for: Financial services | 118.4 | done v3.17.NEXT |
| 4.65 | Criticality | Include initial templates for: Manufacturing | 118.4 | done v3.17.NEXT |
| 4.66 | Criticality | Include initial templates for: Retail | 118.4 | done v3.17.NEXT |
| 4.67 | Criticality | Include initial templates for: Education | 118.4 | done v3.17.NEXT |
| 4.68 | Criticality | Include initial templates for: Government | 118.4 | done v3.17.NEXT |
| 4.69 | Criticality | Include initial templates for: Nonprofit | 118.4 | done v3.17.NEXT |
| 4.70 | Criticality | Include initial templates for: Technology providers | 118.4 | done v3.17.NEXT |
| 4.71 | Criticality | Include initial templates for: MSPs | 118.4 | done v3.17.NEXT |
| 4.72 | Criticality | Include initial templates for: Custom | 118.4 | done v3.17.NEXT |
| 4.73 | Criticality | Allow administrators to customize templates and weights. | 118.4 | done v3.17.NEXT |
| 4.74 | Criticality | Industry templates must be treated as assessment starting points. Do not automatically claim regulatory compliance. | 118.4 | done v3.17.NEXT |

## 5. External Exposure Inventory

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 5.1 | | Create a complete inventory of externally accessible applications and services. | 118.5 | done v3.17.NEXT |
| 5.2 | | Each external service must have a dedicated record linked to existing Customer 360 documentation. | 118.5 | done v3.17.NEXT |
| 5.3 | | Application types should include: Public websites | 118.5 | done v3.17.NEXT |
| 5.4 | | Application types should include: Customer portals | 118.5 | done v3.17.NEXT |
| 5.5 | | Application types should include: Employee portals | 118.5 | done v3.17.NEXT |
| 5.6 | | Application types should include: IIS applications | 118.5 | done v3.17.NEXT |
| 5.7 | | Application types should include: Apache applications | 118.5 | done v3.17.NEXT |
| 5.8 | | Application types should include: Nginx applications | 118.5 | done v3.17.NEXT |
| 5.9 | | Application types should include: Exchange and OWA | 118.5 | done v3.17.NEXT |
| 5.10 | | Application types should include: Remote Desktop | 118.5 | done v3.17.NEXT |
| 5.11 | | Application types should include: RD Gateway | 118.5 | done v3.17.NEXT |
| 5.12 | | Application types should include: Remote applications | 118.5 | done v3.17.NEXT |
| 5.13 | | Application types should include: VPN | 118.5 | done v3.17.NEXT |
| 5.14 | | Application types should include: ZTNA | 118.5 | done v3.17.NEXT |
| 5.15 | | Application types should include: FTP | 118.5 | done v3.17.NEXT |
| 5.16 | | Application types should include: SFTP | 118.5 | done v3.17.NEXT |
| 5.17 | | Application types should include: APIs | 118.5 | done v3.17.NEXT |
| 5.18 | | Application types should include: Web services | 118.5 | done v3.17.NEXT |
| 5.19 | | Application types should include: Database services | 118.5 | done v3.17.NEXT |
| 5.20 | | Application types should include: VoIP and PBX | 118.5 | done v3.17.NEXT |
| 5.21 | | Application types should include: Cameras and NVRs | 118.5 | done v3.17.NEXT |
| 5.22 | | Application types should include: Physical access control | 118.5 | done v3.17.NEXT |
| 5.23 | | Application types should include: NAS and file sharing | 118.5 | done v3.17.NEXT |
| 5.24 | | Application types should include: Hypervisor management | 118.5 | done v3.17.NEXT |
| 5.25 | | Application types should include: Firewall management | 118.5 | done v3.17.NEXT |
| 5.26 | | Application types should include: RMM and remote support | 118.5 | done v3.17.NEXT |
| 5.27 | | Application types should include: Accounting applications | 118.5 | done v3.17.NEXT |
| 5.28 | | Application types should include: Legal applications | 118.5 | done v3.17.NEXT |
| 5.29 | | Application types should include: Medical applications | 118.5 | done v3.17.NEXT |
| 5.30 | | Application types should include: ERP | 118.5 | done v3.17.NEXT |
| 5.31 | | Application types should include: CRM | 118.5 | done v3.17.NEXT |
| 5.32 | | Application types should include: Custom applications | 118.5 | done v3.17.NEXT |
| 5.33 | | Application types should include: Vendor-hosted services | 118.5 | done v3.17.NEXT |
| 5.34 | | Application types should include: Cloud applications | 118.5 | done v3.17.NEXT |
| 5.35 | | Application types should include: Other configurable types | 118.5 | done v3.17.NEXT |
| 5.36 | General | For every service document: Application name | 118.5 | done v3.17.NEXT |
| 5.37 | General | For every service document: Description | 118.5 | done v3.17.NEXT |
| 5.38 | General | For every service document: Business purpose | 118.5 | done v3.17.NEXT |
| 5.39 | General | For every service document: Application type | 118.5 | done v3.17.NEXT |
| 5.40 | General | For every service document: Business owner | 118.5 | done v3.17.NEXT |
| 5.41 | General | For every service document: Technical owner | 118.5 | done v3.17.NEXT |
| 5.42 | General | For every service document: Responsible vendor | 118.5 | done v3.17.NEXT |
| 5.43 | General | For every service document: Responsible technician | 118.5 | done v3.17.NEXT |
| 5.44 | General | For every service document: Business criticality | 118.5 | done v3.17.NEXT |
| 5.45 | General | For every service document: Data classifications | 118.5 | done v3.17.NEXT |
| 5.46 | General | For every service document: Number of users | 118.5 | done v3.17.NEXT |
| 5.47 | General | For every service document: Customer-facing or employee-facing | 118.5 | done v3.17.NEXT |
| 5.48 | General | For every service document: Public access required | 118.5 | done v3.17.NEXT |
| 5.49 | General | For every service document: Reason public access is required | 118.5 | done v3.17.NEXT |
| 5.50 | General | For every service document: Private access alternative available | 118.5 | done v3.17.NEXT |
| 5.51 | General | For every service document: Approval for external exposure | 118.5 | done v3.17.NEXT |
| 5.52 | General | For every service document: Last business justification review | 118.5 | done v3.17.NEXT |
| 5.53 | Hosting | For every service document: Customer office | 118.5 | done v3.17.NEXT |
| 5.54 | Hosting | For every service document: Specific customer location | 118.5 | done v3.17.NEXT |
| 5.55 | Hosting | For every service document: MSP data center | 118.5 | done v3.17.NEXT |
| 5.56 | Hosting | For every service document: Customer data center | 118.5 | done v3.17.NEXT |
| 5.57 | Hosting | For every service document: Colocation | 118.5 | done v3.17.NEXT |
| 5.58 | Hosting | For every service document: Public cloud | 118.5 | done v3.17.NEXT |
| 5.59 | Hosting | For every service document: Private cloud | 118.5 | done v3.17.NEXT |
| 5.60 | Hosting | For every service document: Vendor hosted | 118.5 | done v3.17.NEXT |
| 5.61 | Hosting | For every service document: Shared hosting | 118.5 | done v3.17.NEXT |
| 5.62 | Hosting | For every service document: SaaS | 118.5 | done v3.17.NEXT |
| 5.63 | Hosting | For every service document: Hosting provider | 118.5 | done v3.17.NEXT |
| 5.64 | Hosting | For every service document: Hosting region | 118.5 | done v3.17.NEXT |
| 5.65 | Hosting | For every service document: Associated server or appliance | 118.5 | done v3.17.NEXT |
| 5.66 | Hosting | For every service document: Virtualization platform | 118.5 | done v3.17.NEXT |
| 5.67 | Hosting | For every service document: Operating system | 118.5 | done v3.17.NEXT |
| 5.68 | Hosting | For every service document: Operating system version | 118.5 | done v3.17.NEXT |
| 5.69 | Hosting | For every service document: Application version | 118.5 | done v3.17.NEXT |
| 5.70 | Hosting | For every service document: Support status | 118.5 | done v3.17.NEXT |
| 5.71 | Hosting | For every service document: End-of-life date | 118.5 | done v3.17.NEXT |
| 5.72 | Hosting | For every service document: Patch responsibility | 118.5 | done v3.17.NEXT |
| 5.73 | Hosting | For every service document: Backup responsibility | 118.5 | done v3.17.NEXT |
| 5.74 | Hosting | For every service document: Security responsibility | 118.5 | done v3.17.NEXT |
| 5.75 | Network And Access Documentation | For every service document: Associated domains | 118.5 | done v3.17.NEXT |
| 5.76 | Network And Access Documentation | For every service document: Associated DNS records | 118.5 | done v3.17.NEXT |
| 5.77 | Network And Access Documentation | For every service document: Public IP addresses | 118.5 | done v3.17.NEXT |
| 5.78 | Network And Access Documentation | For every service document: Internal destination documentation | 118.5 | done v3.17.NEXT |
| 5.79 | Network And Access Documentation | For every service document: Protocols and ports | 118.5 | done v3.17.NEXT |
| 5.80 | Network And Access Documentation | For every service document: Associated firewall | 118.5 | done v3.17.NEXT |
| 5.81 | Network And Access Documentation | For every service document: Associated firewall rules | 118.5 | done v3.17.NEXT |
| 5.82 | Network And Access Documentation | For every service document: Associated NAT rules | 118.5 | done v3.17.NEXT |
| 5.83 | Network And Access Documentation | For every service document: Associated network segment | 118.5 | done v3.17.NEXT |
| 5.84 | Network And Access Documentation | For every service document: Associated reverse proxy | 118.5 | done v3.17.NEXT |
| 5.85 | Network And Access Documentation | For every service document: Associated load balancer | 118.5 | done v3.17.NEXT |
| 5.86 | Network And Access Documentation | For every service document: Associated WAF | 118.5 | done v3.17.NEXT |
| 5.87 | Network And Access Documentation | For every service document: Associated certificate | 118.5 | done v3.17.NEXT |
| 5.88 | Network And Access Documentation | For every service document: Required access countries | 118.5 | done v3.17.NEXT |
| 5.89 | Network And Access Documentation | For every service document: Permitted access countries | 118.5 | done v3.17.NEXT |
| 5.90 | Network And Access Documentation | For every service document: Approved source networks | 118.5 | done v3.17.NEXT |
| 5.91 | Network And Access Documentation | For every service document: Approved user groups | 118.5 | done v3.17.NEXT |
| 5.92 | Network And Access Documentation | For every service document: Approved devices | 118.5 | done v3.17.NEXT |
| 5.93 | Network And Access Documentation | For every service document: Access schedules | 118.5 | done v3.17.NEXT |
| 5.94 | Network And Access Documentation | For every service document: Vendor access requirements | 118.5 | done v3.17.NEXT |
| 5.95 | Network And Access Documentation | For every service document: Associated exceptions | 118.5 | partial v3.17.NEXT — findings and accepted controls of a service are linked; risk exceptions (118.22) attach to findings and controls; a direct service-to-exception link is not built yet |
| 5.96 | Network And Access Documentation | For every service document: Last rule review | 118.5 | done v3.17.NEXT |
| 5.97 | External Safeguards | For every service document: Public exposure justified | 118.5 | done v3.17.NEXT |
| 5.98 | External Safeguards | For every service document: Source IP restrictions | 118.5 | done v3.17.NEXT |
| 5.99 | External Safeguards | For every service document: Geographic restrictions | 118.5 | done v3.17.NEXT |
| 5.100 | External Safeguards | For every service document: Geographic allowlisting | 118.5 | done v3.17.NEXT |
| 5.101 | External Safeguards | For every service document: Inbound IP reputation blocking | 118.5 | done v3.17.NEXT |
| 5.102 | External Safeguards | For every service document: Outbound IP reputation blocking | 118.5 | done v3.17.NEXT |
| 5.103 | External Safeguards | For every service document: Threat intelligence feeds | 118.5 | done v3.17.NEXT |
| 5.104 | External Safeguards | For every service document: Feed freshness | 118.5 | done v3.17.NEXT |
| 5.105 | External Safeguards | For every service document: Web application firewall | 118.5 | done v3.17.NEXT |
| 5.106 | External Safeguards | For every service document: IDS | 118.5 | done v3.17.NEXT |
| 5.107 | External Safeguards | For every service document: IPS | 118.5 | done v3.17.NEXT |
| 5.108 | External Safeguards | For every service document: Reverse proxy | 118.5 | done v3.17.NEXT |
| 5.109 | External Safeguards | For every service document: DDoS protection | 118.5 | done v3.17.NEXT |
| 5.110 | External Safeguards | For every service document: Rate limiting | 118.5 | done v3.17.NEXT |
| 5.111 | External Safeguards | For every service document: Authentication requirements | 118.5 | done v3.17.NEXT |
| 5.112 | External Safeguards | For every service document: MFA enforcement | 118.5 | done v3.17.NEXT |
| 5.113 | External Safeguards | For every service document: Conditional access | 118.5 | done v3.17.NEXT |
| 5.114 | External Safeguards | For every service document: Device trust | 118.5 | done v3.17.NEXT |
| 5.115 | External Safeguards | For every service document: Account lockout policies | 118.5 | done v3.17.NEXT |
| 5.116 | External Safeguards | For every service document: TLS configuration | 118.5 | done v3.17.NEXT |
| 5.117 | External Safeguards | For every service document: Certificate validity | 118.5 | done v3.17.NEXT |
| 5.118 | External Safeguards | For every service document: Current security patches | 118.5 | done v3.17.NEXT |
| 5.119 | External Safeguards | For every service document: Supported software | 118.5 | done v3.17.NEXT |
| 5.120 | External Safeguards | For every service document: Known exploited vulnerability status | 118.5 | done v3.17.NEXT |
| 5.121 | External Safeguards | For every service document: Application security review | 118.5 | done v3.17.NEXT |
| 5.122 | External Safeguards | For every service document: Endpoint protection | 118.5 | done v3.17.NEXT |
| 5.123 | External Safeguards | For every service document: Endpoint protection health | 118.5 | partial v3.17.NEXT — recorded as a safeguard state; the protection-state ladder for host protection is captured by 118.8 |
| 5.124 | External Safeguards | For every service document: Network isolation | 118.5 | done v3.17.NEXT |
| 5.125 | External Safeguards | For every service document: DMZ placement | 118.5 | done v3.17.NEXT |
| 5.126 | External Safeguards | For every service document: Least privilege | 118.5 | done v3.17.NEXT |
| 5.127 | External Safeguards | For every service document: Service account security | 118.5 | done v3.17.NEXT |
| 5.128 | External Safeguards | For every service document: Central logging | 118.5 | done v3.17.NEXT |
| 5.129 | External Safeguards | For every service document: Security alerting | 118.5 | done v3.17.NEXT |
| 5.130 | External Safeguards | For every service document: Incident response ownership | 118.5 | done v3.17.NEXT |
| 5.131 | External Safeguards | For every service document: Backup coverage | 118.5 | done v3.17.NEXT |
| 5.132 | External Safeguards | For every service document: Restore verification | 118.5 | done v3.17.NEXT |
| 5.133 | External Safeguards | Calculate an individual risk score for each external service. | 118.5 | done v3.17.NEXT |
| 5.134 | External Safeguards | Allow technicians to expand the score and see exactly which conditions contributed to the result. | 118.5 | done v3.17.NEXT |
| 5.135 | External Safeguards | Application Hosting location Business criticality Exposure type Geo restrictions IP reputation | 118.5 | done v3.17.NEXT |
| 5.136 | Mfa | Patch status Monitoring Risk score Last verified | 118.5 | done v3.17.NEXT |
| 5.137 | Mfa | Support filtering, sorting and exporting. | 118.5 | done v3.17.NEXT |
| 5.138 | Mfa | A public website intended for worldwide access should not receive the same geographic restriction penalty as an employee-only application intended for US employees. | 118.5 | done v3.17.NEXT |
| 5.139 | Mfa | Make scoring context aware. | 118.5 | done v3.17.NEXT |

## 6. Internal Network Security

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 6.1 | | Assess each customer location, network, VLAN, security zone and remote workforce separately. | 118.6 | done v3.17.NEXT — control rows and network detail per location, network / VLAN (monitoring.VLAN), remote workers or customer |
| 6.2 | Internet And Content Filtering | DNS filtering | 118.6 | done v3.17.NEXT |
| 6.3 | Internet And Content Filtering | Website category filtering | 118.6 | done v3.17.NEXT |
| 6.4 | Internet And Content Filtering | Website content filtering | 118.6 | done v3.17.NEXT |
| 6.5 | Internet And Content Filtering | Domain reputation filtering | 118.6 | done v3.17.NEXT |
| 6.6 | Internet And Content Filtering | URL reputation filtering | 118.6 | done v3.17.NEXT |
| 6.7 | Internet And Content Filtering | IP reputation filtering | 118.6 | done v3.17.NEXT |
| 6.8 | Internet And Content Filtering | Inbound malicious IP blocking | 118.6 | done v3.17.NEXT |
| 6.9 | Internet And Content Filtering | Outbound malicious IP blocking | 118.6 | done v3.17.NEXT |
| 6.10 | Internet And Content Filtering | Newly registered domain filtering | 118.6 | done v3.17.NEXT |
| 6.11 | Internet And Content Filtering | Known malicious domain filtering | 118.6 | done v3.17.NEXT |
| 6.12 | Internet And Content Filtering | Phishing protection | 118.6 | done v3.17.NEXT |
| 6.13 | Internet And Content Filtering | Malware download protection | 118.6 | done v3.17.NEXT |
| 6.14 | Internet And Content Filtering | Application filtering | 118.6 | done v3.17.NEXT |
| 6.15 | Internet And Content Filtering | File type restrictions | 118.6 | done v3.17.NEXT |
| 6.16 | Internet And Content Filtering | Proxy and anonymizer restrictions | 118.6 | done v3.17.NEXT |
| 6.17 | Internet And Content Filtering | Unauthorized VPN restrictions | 118.6 | done v3.17.NEXT |
| 6.18 | Internet And Content Filtering | Encrypted traffic inspection coverage | 118.6 | done v3.17.NEXT |
| 6.19 | Internet And Content Filtering | Safe search enforcement | 118.6 | done v3.17.NEXT |
| 6.20 | Internet And Content Filtering | Off-network laptop protection | 118.6 | done v3.17.NEXT |
| 6.21 | Internet And Content Filtering | Filtering exceptions | 118.6 | done v3.17.NEXT |
| 6.22 | Internet And Content Filtering | Filtering policy ownership | 118.6 | done v3.17.NEXT |
| 6.23 | Internet And Content Filtering | Filtering policy review dates | 118.6 | done v3.17.NEXT |
| 6.24 | Internet And Content Filtering | Threat intelligence feed freshness | 118.6 | done v3.17.NEXT |
| 6.25 | Internet And Content Filtering | Allow documentation of website categories and their policies. | 118.6 | done v3.17.NEXT — WebCategoryPolicy per scope |
| 6.26 | Internet And Content Filtering | Examples: Malware | 118.6 | done v3.17.NEXT |
| 6.27 | Internet And Content Filtering | Examples: Phishing | 118.6 | done v3.17.NEXT |
| 6.28 | Internet And Content Filtering | Examples: Newly registered domains | 118.6 | done v3.17.NEXT |
| 6.29 | Internet And Content Filtering | Examples: Gambling | 118.6 | done v3.17.NEXT |
| 6.30 | Internet And Content Filtering | Examples: Adult content | 118.6 | done v3.17.NEXT |
| 6.31 | Internet And Content Filtering | Examples: Piracy | 118.6 | done v3.17.NEXT |
| 6.32 | Internet And Content Filtering | Examples: Unauthorized file sharing | 118.6 | done v3.17.NEXT |
| 6.33 | Internet And Content Filtering | Examples: Unauthorized cloud storage | 118.6 | done v3.17.NEXT |
| 6.34 | Internet And Content Filtering | Examples: Social media | 118.6 | done v3.17.NEXT |
| 6.35 | Internet And Content Filtering | Examples: Streaming | 118.6 | done v3.17.NEXT |
| 6.36 | Internet And Content Filtering | Examples: Generative AI | 118.6 | done v3.17.NEXT |
| 6.37 | Internet And Content Filtering | Examples: Remote access software | 118.6 | done v3.17.NEXT |
| 6.38 | Internet And Content Filtering | Examples: Personal email | 118.6 | done v3.17.NEXT |
| 6.39 | Internet And Content Filtering | Examples: Cryptocurrency | 118.6 | done v3.17.NEXT |
| 6.40 | Internet And Content Filtering | Examples: Other administrator-defined categories | 118.6 | done v3.17.NEXT — custom category with its own evaluation kind |
| 6.41 | Internet And Content Filtering | Policy options: Allow | 118.6 | done v3.17.NEXT |
| 6.42 | Internet And Content Filtering | Policy options: Block | 118.6 | done v3.17.NEXT |
| 6.43 | Internet And Content Filtering | Policy options: Warn | 118.6 | done v3.17.NEXT |
| 6.44 | Internet And Content Filtering | Policy options: Monitor | 118.6 | done v3.17.NEXT |
| 6.45 | Internet And Content Filtering | Policy options: Restricted by group | 118.6 | done v3.17.NEXT |
| 6.46 | Internet And Content Filtering | Policy options: Restricted by schedule | 118.6 | done v3.17.NEXT |
| 6.47 | Internet And Content Filtering | Policy options: Not applicable | 118.6 | done v3.17.NEXT |
| 6.48 | Internet And Content Filtering | Policy options: Unknown | 118.6 | done v3.17.NEXT |
| 6.49 | Internet And Content Filtering | Do not automatically classify legitimate business usage of a category as a security failure. | 118.6 | done v3.17.NEXT — evaluate_category_policy: only threat categories can be a gap |
| 6.50 | Network Infrastructure | Firewall manufacturer | 118.6 | done v3.17.NEXT |
| 6.51 | Network Infrastructure | Firewall model | 118.6 | done v3.17.NEXT |
| 6.52 | Network Infrastructure | Firmware status | 118.6 | done v3.17.NEXT |
| 6.53 | Network Infrastructure | Firmware support lifecycle | 118.6 | done v3.17.NEXT |
| 6.54 | Network Infrastructure | Security subscription status | 118.6 | done v3.17.NEXT |
| 6.55 | Network Infrastructure | Security subscription expiration | 118.6 | done v3.17.NEXT |
| 6.56 | Network Infrastructure | Threat intelligence feeds | 118.6 | done v3.17.NEXT |
| 6.57 | Network Infrastructure | IDS/IPS configuration and health | 118.6 | done v3.17.NEXT |
| 6.58 | Network Infrastructure | Default inbound policy | 118.6 | done v3.17.NEXT |
| 6.59 | Network Infrastructure | Default outbound policy | 118.6 | done v3.17.NEXT |
| 6.60 | Network Infrastructure | Firewall rule review status | 118.6 | done v3.17.NEXT |
| 6.61 | Network Infrastructure | Firewall logging | 118.6 | done v3.17.NEXT |
| 6.62 | Network Infrastructure | Centralized management | 118.6 | done v3.17.NEXT |
| 6.63 | Network Infrastructure | Configuration backups | 118.6 | done v3.17.NEXT |
| 6.64 | Network Infrastructure | Configuration change monitoring | 118.6 | done v3.17.NEXT |
| 6.65 | Network Infrastructure | High availability | 118.6 | done v3.17.NEXT |
| 6.66 | Network Infrastructure | Internet redundancy | 118.6 | done v3.17.NEXT |
| 6.67 | Network Segmentation | Server isolation | 118.6 | done v3.17.NEXT |
| 6.68 | Network Segmentation | Workstation isolation | 118.6 | done v3.17.NEXT |
| 6.69 | Network Segmentation | Guest network isolation | 118.6 | done v3.17.NEXT |
| 6.70 | Network Segmentation | IoT isolation | 118.6 | done v3.17.NEXT |
| 6.71 | Network Segmentation | Camera isolation | 118.6 | done v3.17.NEXT |
| 6.72 | Network Segmentation | Voice network isolation | 118.6 | done v3.17.NEXT |
| 6.73 | Network Segmentation | Management network isolation | 118.6 | done v3.17.NEXT |
| 6.74 | Network Segmentation | Backup network isolation | 118.6 | done v3.17.NEXT |
| 6.75 | Network Segmentation | Inter-VLAN restrictions | 118.6 | done v3.17.NEXT |
| 6.76 | Network Segmentation | East-west traffic monitoring | 118.6 | done v3.17.NEXT |
| 6.77 | Network Segmentation | Network access control | 118.6 | done v3.17.NEXT |
| 6.78 | Network Segmentation | 802.1X | 118.6 | done v3.17.NEXT |
| 6.79 | Network Segmentation | Wireless encryption | 118.6 | done v3.17.NEXT |
| 6.80 | Network Segmentation | Guest wireless configuration | 118.6 | done v3.17.NEXT |
| 6.81 | Network Segmentation | Rogue device detection | 118.6 | done v3.17.NEXT |
| 6.82 | Network Segmentation | Unmanaged devices | 118.6 | done v3.17.NEXT |
| 6.83 | Network Segmentation | Administrative access restrictions | 118.6 | done v3.17.NEXT |
| 6.84 | Network Segmentation | Unused network port management | 118.6 | done v3.17.NEXT |
| 6.85 | Network Segmentation | Create a visual protection coverage matrix. | 118.6 | done v3.17.NEXT — /threat-exposure/<org>/network/ |
| 6.86 | Network Segmentation | Rows represent security controls. Columns represent locations, security zones and remote workers. | 118.6 | done v3.17.NEXT |
| 6.87 | Network Segmentation | Cell status: Verified effective | 118.6 | done v3.17.NEXT |
| 6.88 | Network Segmentation | Cell status: Partially effective | 118.6 | done v3.17.NEXT |
| 6.89 | Network Segmentation | Cell status: Monitoring only | 118.6 | done v3.17.NEXT |
| 6.90 | Network Segmentation | Cell status: Missing | 118.6 | done v3.17.NEXT |
| 6.91 | Network Segmentation | Cell status: Failed | 118.6 | done v3.17.NEXT |
| 6.92 | Network Segmentation | Cell status: Unknown | 118.6 | done v3.17.NEXT |
| 6.93 | Network Segmentation | Cell status: Stale | 118.6 | done v3.17.NEXT |
| 6.94 | Network Segmentation | Cell status: Not applicable | 118.6 | done v3.17.NEXT |
| 6.95 | Network Segmentation | Allow clicking any cell to review configuration, evidence, exceptions and associated remediation. | 118.6 | done v3.17.NEXT — cell page shows configuration, evidence, exceptions and linked findings (finding actions come with 118.17) |

## 7. Identity And Authentication

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 7.1 | | Assess authentication by application, platform, account type and user population. | 118.7 | done v3.17.NEXT |
| 7.2 | | Track actual coverage using numerator and denominator values. | 118.7 | done v3.17.NEXT |
| 7.3 | | Microsoft 365 MFA               48/50 Administrative MFA               4/5 | 118.7 | done v3.17.NEXT |
| 7.4 | Vpn Mfa                         22/22 | Third-party application MFA      8/14 Phishing-resistant MFA           3/50 Managed device requirements     35/50 | 118.7 | done v3.17.NEXT |
| 7.5 | Vpn Mfa                         22/22 | Assess: MFA availability | 118.7 | done v3.17.NEXT |
| 7.6 | Vpn Mfa                         22/22 | Assess: MFA enrollment | 118.7 | done v3.17.NEXT |
| 7.7 | Vpn Mfa                         22/22 | Assess: MFA enforcement | 118.7 | done v3.17.NEXT |
| 7.8 | Vpn Mfa                         22/22 | Assess: MFA exceptions | 118.7 | done v3.17.NEXT |
| 7.9 | Vpn Mfa                         22/22 | Assess: MFA method strength | 118.7 | done v3.17.NEXT |
| 7.10 | Vpn Mfa                         22/22 | Assess: Phishing-resistant authentication | 118.7 | done v3.17.NEXT |
| 7.11 | Vpn Mfa                         22/22 | Assess: Passkeys | 118.7 | done v3.17.NEXT |
| 7.12 | Vpn Mfa                         22/22 | Assess: Hardware security keys | 118.7 | done v3.17.NEXT |
| 7.13 | Vpn Mfa                         22/22 | Assess: Conditional access | 118.7 | done v3.17.NEXT |
| 7.14 | Vpn Mfa                         22/22 | Assess: Device compliance | 118.7 | done v3.17.NEXT |
| 7.15 | Vpn Mfa                         22/22 | Assess: Geographic access policies | 118.7 | done v3.17.NEXT |
| 7.16 | Vpn Mfa                         22/22 | Assess: Sign-in risk policies | 118.7 | done v3.17.NEXT |
| 7.17 | Vpn Mfa                         22/22 | Assess: Password policies | 118.7 | done v3.17.NEXT |
| 7.18 | Vpn Mfa                         22/22 | Assess: Password manager adoption | 118.7 | done v3.17.NEXT |
| 7.19 | Vpn Mfa                         22/22 | Assess: Single sign-on | 118.7 | done v3.17.NEXT |
| 7.20 | Vpn Mfa                         22/22 | Assess: Legacy authentication | 118.7 | done v3.17.NEXT |
| 7.21 | Vpn Mfa                         22/22 | Assess: Shared accounts | 118.7 | done v3.17.NEXT |
| 7.22 | Vpn Mfa                         22/22 | Assess: Dormant accounts | 118.7 | done v3.17.NEXT |
| 7.23 | Vpn Mfa                         22/22 | Assess: Former employee accounts | 118.7 | done v3.17.NEXT |
| 7.24 | Vpn Mfa                         22/22 | Assess: Guest accounts | 118.7 | done v3.17.NEXT |
| 7.25 | Vpn Mfa                         22/22 | Assess: External identities | 118.7 | done v3.17.NEXT |
| 7.26 | Vpn Mfa                         22/22 | Assess: Service accounts | 118.7 | done v3.17.NEXT |
| 7.27 | Vpn Mfa                         22/22 | Assess: Privileged accounts | 118.7 | done v3.17.NEXT |
| 7.28 | Vpn Mfa                         22/22 | Assess: Separate administrator accounts | 118.7 | done v3.17.NEXT |
| 7.29 | Vpn Mfa                         22/22 | Assess: Local administrator permissions | 118.7 | done v3.17.NEXT |
| 7.30 | Vpn Mfa                         22/22 | Assess: Privileged access management | 118.7 | done v3.17.NEXT |
| 7.31 | Vpn Mfa                         22/22 | Assess: Temporary elevation | 118.7 | done v3.17.NEXT |
| 7.32 | Vpn Mfa                         22/22 | Assess: Emergency access accounts | 118.7 | done v3.17.NEXT |
| 7.33 | Vpn Mfa                         22/22 | Assess: Administrative workstations | 118.7 | done v3.17.NEXT |
| 7.34 | Vpn Mfa                         22/22 | Assess: Account monitoring | 118.7 | done v3.17.NEXT |
| 7.35 | Vpn Mfa                         22/22 | Assess: Session controls | 118.7 | done v3.17.NEXT |
| 7.36 | Vpn Mfa                         22/22 | Assess: Employee onboarding | 118.7 | done v3.17.NEXT |
| 7.37 | Vpn Mfa                         22/22 | Assess: Employee offboarding | 118.7 | done v3.17.NEXT |
| 7.38 | Vpn Mfa                         22/22 | Assess: Periodic access reviews | 118.7 | done v3.17.NEXT |
| 7.39 | Vpn Mfa                         22/22 | Assess: External application permissions | 118.7 | done v3.17.NEXT |
| 7.40 | Vpn Mfa                         22/22 | Clearly distinguish between enrollment and enforcement. | 118.7 | done v3.17.NEXT |
| 7.41 | Vpn Mfa                         22/22 | MFA enrollment without enforcement must not receive full credit. | 118.7 | done v3.17.NEXT |

## 8. Endpoint And Server Security

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 8.1 | | Integrate existing asset data and RMM information. | 118.8 | done v3.17.NEXT |
| 8.2 | | Assess: EDR coverage | 118.8 | done v3.17.NEXT |
| 8.3 | | Assess: Antivirus coverage | 118.8 | done v3.17.NEXT |
| 8.4 | | Assess: Agent operational status | 118.8 | done v3.17.NEXT |
| 8.5 | | Assess: Last successful agent communication | 118.8 | done v3.17.NEXT |
| 8.6 | | Assess: Security intelligence update age | 118.8 | done v3.17.NEXT |
| 8.7 | | Assess: Security engine update age | 118.8 | done v3.17.NEXT |
| 8.8 | | Assess: Operating system security updates | 118.8 | done v3.17.NEXT |
| 8.9 | | Assess: Third-party application updates | 118.8 | done v3.17.NEXT |
| 8.10 | | Assess: Failed updates | 118.8 | done v3.17.NEXT |
| 8.11 | | Assess: Stalled updates | 118.8 | done v3.17.NEXT |
| 8.12 | | Assess: Pending reboots | 118.8 | done v3.17.NEXT |
| 8.13 | | Assess: Patch policy compliance | 118.8 | done v3.17.NEXT |
| 8.14 | | Assess: Unsupported operating systems | 118.8 | done v3.17.NEXT |
| 8.15 | | Assess: Unsupported applications | 118.8 | done v3.17.NEXT |
| 8.16 | | Assess: Known exploited vulnerabilities | 118.8 | done v3.17.NEXT |
| 8.17 | | Assess: Active security detections | 118.8 | done v3.17.NEXT |
| 8.18 | | Assess: Unresolved security incidents | 118.8 | done v3.17.NEXT |
| 8.19 | | Assess: Disk encryption | 118.8 | done v3.17.NEXT |
| 8.20 | | Assess: Secure Boot | 118.8 | done v3.17.NEXT |
| 8.21 | | Assess: TPM | 118.8 | done v3.17.NEXT |
| 8.22 | | Assess: Local firewall | 118.8 | done v3.17.NEXT |
| 8.23 | | Assess: Application control | 118.8 | done v3.17.NEXT |
| 8.24 | | Assess: Browser policies | 118.8 | done v3.17.NEXT |
| 8.25 | | Assess: Browser extensions | 118.8 | done v3.17.NEXT |
| 8.26 | | Assess: USB restrictions | 118.8 | done v3.17.NEXT |
| 8.27 | | Assess: Removable storage exceptions | 118.8 | done v3.17.NEXT |
| 8.28 | | Assess: Local administrator access | 118.8 | done v3.17.NEXT |
| 8.29 | | Assess: Unauthorized software | 118.8 | done v3.17.NEXT |
| 8.30 | | Assess: Unauthorized remote support tools | 118.8 | done v3.17.NEXT |
| 8.31 | | Assess: Device management enrollment | 118.8 | done v3.17.NEXT |
| 8.32 | | Assess: Device compliance | 118.8 | done v3.17.NEXT |
| 8.33 | | Assess: Configuration baseline | 118.8 | done v3.17.NEXT |
| 8.34 | | Assess: Configuration drift | 118.8 | done v3.17.NEXT |
| 8.35 | | Assess: Missing or unmanaged devices | 118.8 | done v3.17.NEXT |
| 8.36 | | Assess: Server hardening | 118.8 | done v3.17.NEXT |
| 8.37 | | Assess: Security policy enforcement | 118.8 | done v3.17.NEXT |
| 8.38 | | Track independent protection states: Purchased | 118.8 | done v3.17.NEXT |
| 8.39 | | Track independent protection states: Licensed | 118.8 | done v3.17.NEXT |
| 8.40 | | Track independent protection states: Installed | 118.8 | done v3.17.NEXT |
| 8.41 | | Track independent protection states: Running | 118.8 | done v3.17.NEXT |
| 8.42 | | Track independent protection states: Reporting | 118.8 | done v3.17.NEXT |
| 8.43 | | Track independent protection states: Updated | 118.8 | done v3.17.NEXT |
| 8.44 | | Track independent protection states: Configured | 118.8 | done v3.17.NEXT |
| 8.45 | | Track independent protection states: Enforced | 118.8 | done v3.17.NEXT |
| 8.46 | | Track independent protection states: Verified effective | 118.8 | done v3.17.NEXT |
| 8.47 | | Track independent protection states: Alert delivery validated | 118.8 | done v3.17.NEXT |
| 8.48 | | Installing a product alone must not provide full security credit. | 118.8 | done v3.17.NEXT |
| 8.49 | | Support configurable freshness thresholds and escalation periods. | 118.8 | done v3.17.NEXT |
| 8.50 | | A server with stale antivirus definitions, failed patches or an unresponsive security agent should generate a finding even when the security product is installed. | 118.8 | partial v3.17.NEXT — stored as finding-candidate observations (EndpointProtectionState, Observation); 118.17 creates the findings |

## 9. Remote Access

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 9.1 | | Create an inventory of all remote access methods. | 118.9 | done v3.17.NEXT |
| 9.2 | | Include: Public Remote Desktop | 118.9 | done v3.17.NEXT |
| 9.3 | | Include: RD Gateway | 118.9 | done v3.17.NEXT |
| 9.4 | | Include: Remote applications | 118.9 | done v3.17.NEXT |
| 9.5 | | Include: VPN | 118.9 | done v3.17.NEXT |
| 9.6 | | Include: Zero Trust Network Access | 118.9 | done v3.17.NEXT |
| 9.7 | | Include: RMM platforms | 118.9 | done v3.17.NEXT |
| 9.8 | | Include: Remote support applications | 118.9 | done v3.17.NEXT |
| 9.9 | | Include: Unattended remote access | 118.9 | done v3.17.NEXT |
| 9.10 | | Include: Vendor remote access | 118.9 | done v3.17.NEXT |
| 9.11 | | Include: Administrative remote access | 118.9 | done v3.17.NEXT |
| 9.12 | | Include: Personal device access | 118.9 | done v3.17.NEXT |
| 9.13 | | Include: Cloud administrative access | 118.9 | done v3.17.NEXT |
| 9.14 | | Include: Third-party support access | 118.9 | done v3.17.NEXT |
| 9.15 | | For each method document: Business purpose | 118.9 | done v3.17.NEXT |
| 9.16 | | For each method document: Authorized users | 118.9 | done v3.17.NEXT |
| 9.17 | | For each method document: Authorized groups | 118.9 | done v3.17.NEXT |
| 9.18 | | For each method document: Authorized devices | 118.9 | done v3.17.NEXT |
| 9.19 | | For each method document: Authorized vendors | 118.9 | done v3.17.NEXT |
| 9.20 | | For each method document: Systems accessible | 118.9 | done v3.17.NEXT |
| 9.21 | | For each method document: Access privileges | 118.9 | done v3.17.NEXT |
| 9.22 | | For each method document: Public accessibility | 118.9 | done v3.17.NEXT |
| 9.23 | | For each method document: MFA enforcement | 118.9 | done v3.17.NEXT |
| 9.24 | | For each method document: Device trust | 118.9 | done v3.17.NEXT |
| 9.25 | | For each method document: Geographic restrictions | 118.9 | done v3.17.NEXT |
| 9.26 | | For each method document: Source restrictions | 118.9 | done v3.17.NEXT |
| 9.27 | | For each method document: Time restrictions | 118.9 | done v3.17.NEXT |
| 9.28 | | For each method document: Approval requirements | 118.9 | done v3.17.NEXT |
| 9.29 | | For each method document: Session logging | 118.9 | done v3.17.NEXT |
| 9.30 | | For each method document: Session recording | 118.9 | done v3.17.NEXT |
| 9.31 | | For each method document: Access expiration | 118.9 | done v3.17.NEXT |
| 9.32 | | For each method document: Last access review | 118.9 | done v3.17.NEXT |
| 9.33 | | For each method document: Responsible owner | 118.9 | done v3.17.NEXT |
| 9.34 | | For each method document: Associated exceptions | 118.9 | done v3.17.NEXT |
| 9.35 | | Identify unauthorized, redundant, abandoned and undocumented remote access applications. | 118.9 | done v3.17.NEXT — detection from the locally held RMM software inventory, integration_observed, never deletes |
| 9.36 | | Support organization-specific approved software lists. | 118.9 | done v3.17.NEXT — ApprovedRemoteTool (approved / prohibited) per customer |

## 10. Email Security

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 10.1 | | Assess: Email provider | 118.10 | done v3.17.NEXT |
| 10.2 | | Assess: Email security provider | 118.10 | done v3.17.NEXT |
| 10.3 | | Assess: SPF | 118.10 | done v3.17.NEXT |
| 10.4 | | Assess: DKIM | 118.10 | done v3.17.NEXT |
| 10.5 | | Assess: DMARC | 118.10 | done v3.17.NEXT |
| 10.6 | | Assess: DMARC enforcement | 118.10 | done v3.17.NEXT |
| 10.7 | | Assess: Domain spoofing protection | 118.10 | done v3.17.NEXT |
| 10.8 | | Assess: Impersonation protection | 118.10 | done v3.17.NEXT |
| 10.9 | | Assess: Anti-phishing | 118.10 | done v3.17.NEXT |
| 10.10 | | Assess: Anti-malware | 118.10 | done v3.17.NEXT |
| 10.11 | | Assess: Attachment protection | 118.10 | done v3.17.NEXT |
| 10.12 | | Assess: Link protection | 118.10 | done v3.17.NEXT |
| 10.13 | | Assess: External sender identification | 118.10 | done v3.17.NEXT |
| 10.14 | | Assess: External forwarding restrictions | 118.10 | done v3.17.NEXT |
| 10.15 | | Assess: Suspicious mailbox rules | 118.10 | done v3.17.NEXT |
| 10.16 | | Assess: Mailbox auditing | 118.10 | done v3.17.NEXT |
| 10.17 | | Assess: Administrative permissions | 118.10 | done v3.17.NEXT |
| 10.18 | | Assess: Shared mailbox access | 118.10 | done v3.17.NEXT |
| 10.19 | | Assess: Legacy protocols | 118.10 | done v3.17.NEXT |
| 10.20 | | Assess: OAuth application permissions | 118.10 | done v3.17.NEXT |
| 10.21 | | Assess: Email encryption | 118.10 | done v3.17.NEXT |
| 10.22 | | Assess: Email retention | 118.10 | done v3.17.NEXT |
| 10.23 | | Assess: Email backup | 118.10 | done v3.17.NEXT |
| 10.24 | | Assess: Compromised account monitoring | 118.10 | done v3.17.NEXT |
| 10.25 | | Assess: Business email compromise procedures | 118.10 | done v3.17.NEXT |
| 10.26 | | Assess: Payment change verification procedures | 118.10 | done v3.17.NEXT |

## 11. Cloud, Saas And Data Protection

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 11.1 | | Assess: Microsoft 365 | 118.11 | done v3.17.NEXT |
| 11.2 | | Assess: Google Workspace | 118.11 | done v3.17.NEXT |
| 11.3 | | Assess: Cloud infrastructure | 118.11 | done v3.17.NEXT |
| 11.4 | | Assess: SaaS application inventory | 118.11 | done v3.17.NEXT |
| 11.5 | | Assess: Unsanctioned applications | 118.11 | done v3.17.NEXT |
| 11.6 | | Assess: Shadow IT | 118.11 | done v3.17.NEXT |
| 11.7 | | Assess: External sharing | 118.11 | done v3.17.NEXT |
| 11.8 | | Assess: Anonymous sharing links | 118.11 | done v3.17.NEXT |
| 11.9 | | Assess: Guest accounts | 118.11 | done v3.17.NEXT |
| 11.10 | | Assess: Administrative roles | 118.11 | done v3.17.NEXT |
| 11.11 | | Assess: Application permissions | 118.11 | done v3.17.NEXT |
| 11.12 | | Assess: OAuth grants | 118.11 | done v3.17.NEXT |
| 11.13 | | Assess: Single sign-on | 118.11 | done v3.17.NEXT |
| 11.14 | | Assess: Conditional access | 118.11 | done v3.17.NEXT |
| 11.15 | | Assess: Managed device requirements | 118.11 | done v3.17.NEXT |
| 11.16 | | Assess: Cloud configuration reviews | 118.11 | done v3.17.NEXT |
| 11.17 | | Assess: Cloud audit logging | 118.11 | done v3.17.NEXT |
| 11.18 | | Assess: Cloud backup | 118.11 | done v3.17.NEXT |
| 11.19 | | Assess: Cloud security alerts | 118.11 | done v3.17.NEXT |
| 11.20 | | Assess: Data residency | 118.11 | done v3.17.NEXT |
| 11.21 | | Assess: Data retention | 118.11 | done v3.17.NEXT |
| 11.22 | | Assess: Data classification | 118.11 | done v3.17.NEXT |
| 11.23 | | Assess: DLP coverage | 118.11 | done v3.17.NEXT |
| 11.24 | | Assess: Encryption at rest | 118.11 | done v3.17.NEXT |
| 11.25 | | Assess: Encryption in transit | 118.11 | done v3.17.NEXT |
| 11.26 | | Assess: USB controls | 118.11 | done v3.17.NEXT |
| 11.27 | | Assess: Personal cloud storage | 118.11 | done v3.17.NEXT |
| 11.28 | | Assess: Personal email restrictions | 118.11 | done v3.17.NEXT |
| 11.29 | | Assess: Sensitive data locations | 118.11 | done v3.17.NEXT |
| 11.30 | | Assess: Data access reviews | 118.11 | done v3.17.NEXT |
| 11.31 | | Assess: Secure file sharing | 118.11 | done v3.17.NEXT |
| 11.32 | | Assess: Secure disposal | 118.11 | done v3.17.NEXT |
| 11.33 | | Assess: Generative AI data handling policies | 118.11 | done v3.17.NEXT |
| 11.34 | | Track Microsoft Secure Score separately. | 118.11 | done v3.17.NEXT |
| 11.35 | | Do not directly substitute Microsoft Secure Score for the Clientst0r risk score. | 118.11 | done v3.17.NEXT |

## 12. Backup And Disaster Recovery

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 12.1 | | Assess each critical system and application. | 118.12 | done v3.17.NEXT |
| 12.2 | | Backup product | 118.12 | done v3.17.NEXT |
| 12.3 | | Backup ownership | 118.12 | done v3.17.NEXT |
| 12.4 | | Backup frequency | 118.12 | done v3.17.NEXT |
| 12.5 | | Last successful backup | 118.12 | done v3.17.NEXT |
| 12.6 | | Failed backups | 118.12 | done v3.17.NEXT |
| 12.7 | | Backup monitoring | 118.12 | done v3.17.NEXT |
| 12.8 | | Backup alert delivery | 118.12 | done v3.17.NEXT |
| 12.9 | | Retention | 118.12 | done v3.17.NEXT |
| 12.10 | | Encryption | 118.12 | done v3.17.NEXT |
| 12.11 | | Immutable backups | 118.12 | done v3.17.NEXT |
| 12.12 | | Offline backups | 118.12 | done v3.17.NEXT |
| 12.13 | | Offsite backups | 118.12 | done v3.17.NEXT |
| 12.14 | | Geographic separation | 118.12 | done v3.17.NEXT |
| 12.15 | | Separate backup credentials | 118.12 | done v3.17.NEXT |
| 12.16 | | Backup administrative MFA | 118.12 | done v3.17.NEXT |
| 12.17 | | Backup network isolation | 118.12 | done v3.17.NEXT |
| 12.18 | | Recovery point objective | 118.12 | done v3.17.NEXT |
| 12.19 | | Recovery time objective | 118.12 | done v3.17.NEXT |
| 12.20 | | Last restore test | 118.12 | done v3.17.NEXT |
| 12.21 | | Restore test result | 118.12 | done v3.17.NEXT |
| 12.22 | | Full disaster recovery test | 118.12 | done v3.17.NEXT |
| 12.23 | | Documented recovery procedures | 118.12 | done v3.17.NEXT |
| 12.24 | | Recovery dependencies | 118.12 | done v3.17.NEXT |
| 12.25 | | Microsoft 365 backups | 118.12 | done v3.17.NEXT |
| 12.26 | | SaaS backups | 118.12 | done v3.17.NEXT |
| 12.27 | | Firewall configuration backups | 118.12 | done v3.17.NEXT |
| 12.28 | | Network device backups | 118.12 | done v3.17.NEXT |
| 12.29 | | Critical application coverage | 118.12 | done v3.17.NEXT |
| 12.30 | | Distinguish successful backup jobs from successful restore tests. | 118.12 | done v3.17.NEXT |
| 12.31 | | Document uncovered systems and recovery gaps. | 118.12 | done v3.17.NEXT |

## 13. Monitoring And Incident Response

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 13.1 | | Assess: Centralized logging | 118.13 | done v3.17.NEXT |
| 13.2 | | Assess: SIEM | 118.13 | done v3.17.NEXT |
| 13.3 | | Assess: SOC | 118.13 | done v3.17.NEXT |
| 13.4 | | Assess: MDR | 118.13 | done v3.17.NEXT |
| 13.5 | | Assess: EDR monitoring | 118.13 | done v3.17.NEXT |
| 13.6 | | Assess: RMM monitoring | 118.13 | done v3.17.NEXT |
| 13.7 | | Assess: Firewall monitoring | 118.13 | done v3.17.NEXT |
| 13.8 | | Assess: Cloud monitoring | 118.13 | done v3.17.NEXT |
| 13.9 | | Assess: Backup monitoring | 118.13 | done v3.17.NEXT |
| 13.10 | | Assess: Log retention | 118.13 | done v3.17.NEXT |
| 13.11 | | Assess: Log integrity | 118.13 | done v3.17.NEXT |
| 13.12 | | Assess: Security alert routing | 118.13 | done v3.17.NEXT |
| 13.13 | | Assess: Alert acknowledgement | 118.13 | done v3.17.NEXT |
| 13.14 | | Assess: Emergency escalation | 118.13 | done v3.17.NEXT |
| 13.15 | | Assess: After-hours coverage | 118.13 | done v3.17.NEXT |
| 13.16 | | Assess: On-call contacts | 118.13 | done v3.17.NEXT |
| 13.17 | | Assess: Ticket creation | 118.13 | done v3.17.NEXT |
| 13.18 | | Assess: Alert delivery testing | 118.13 | done v3.17.NEXT |
| 13.19 | | Assess: Monitoring failures | 118.13 | done v3.17.NEXT |
| 13.20 | | Assess: Incident response procedures | 118.13 | done v3.17.NEXT |
| 13.21 | | Assess: Incident response ownership | 118.13 | done v3.17.NEXT |
| 13.22 | | Assess: Incident response exercises | 118.13 | done v3.17.NEXT |
| 13.23 | | Assess: Evidence preservation procedures | 118.13 | done v3.17.NEXT |
| 13.24 | | Assess: Customer notification procedures | 118.13 | done v3.17.NEXT |
| 13.25 | | Assess: Cyber insurance notification procedures | 118.13 | done v3.17.NEXT |
| 13.26 | | Assess: Recovery procedures | 118.13 | done v3.17.NEXT |
| 13.27 | | Assess: Post-incident reviews | 118.13 | done v3.17.NEXT |
| 13.28 | | Allow incident records to link to affected applications, assets, controls, findings, tickets and changes in risk. | 118.13 | done v3.17.NEXT |
| 13.29 | | Record incident timelines, including where available: Vulnerability announcement | 118.13 | done v3.17.NEXT |
| 13.30 | | Record incident timelines, including where available: Vendor advisory publication | 118.13 | done v3.17.NEXT |
| 13.31 | | Record incident timelines, including where available: Patch availability | 118.13 | done v3.17.NEXT |
| 13.32 | | Record incident timelines, including where available: First observed suspicious activity | 118.13 | done v3.17.NEXT |
| 13.33 | | Record incident timelines, including where available: First confirmed malicious activity | 118.13 | done v3.17.NEXT |
| 13.34 | | Record incident timelines, including where available: Detection | 118.13 | done v3.17.NEXT |
| 13.35 | | Record incident timelines, including where available: Alert generation | 118.13 | done v3.17.NEXT |
| 13.36 | | Record incident timelines, including where available: Technician notification | 118.13 | done v3.17.NEXT |
| 13.37 | | Record incident timelines, including where available: Acknowledgement | 118.13 | done v3.17.NEXT |
| 13.38 | | Record incident timelines, including where available: Containment | 118.13 | done v3.17.NEXT |
| 13.39 | | Record incident timelines, including where available: Remediation | 118.13 | done v3.17.NEXT |
| 13.40 | | Record incident timelines, including where available: Verification | 118.13 | done v3.17.NEXT |
| 13.41 | | Record incident timelines, including where available: Customer notification | 118.13 | done v3.17.NEXT |
| 13.42 | | Record incident timelines, including where available: Incident closure | 118.13 | done v3.17.NEXT |
| 13.43 | | Maintain evidence sources and distinguish confirmed events from estimates or unverified observations. | 118.13 | done v3.17.NEXT |

## 14. Additional Assessments

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 14.1 | Physical Security | Server room access | 118.14 | done v3.17.NEXT |
| 14.2 | Physical Security | Network closet access | 118.14 | done v3.17.NEXT |
| 14.3 | Physical Security | Door access control | 118.14 | done v3.17.NEXT |
| 14.4 | Physical Security | Surveillance | 118.14 | done v3.17.NEXT |
| 14.5 | Physical Security | Visitor management | 118.14 | done v3.17.NEXT |
| 14.6 | Physical Security | Equipment security | 118.14 | done v3.17.NEXT |
| 14.7 | Physical Security | Environmental monitoring | 118.14 | done v3.17.NEXT |
| 14.8 | Physical Security | UPS | 118.14 | done v3.17.NEXT |
| 14.9 | Physical Security | Generator | 118.14 | done v3.17.NEXT |
| 14.10 | Physical Security | Fire protection | 118.14 | done v3.17.NEXT |
| 14.11 | Physical Security | Equipment disposal | 118.14 | done v3.17.NEXT |
| 14.12 | Third-Party Risk | Vendor inventory | 118.14 | done v3.17.NEXT |
| 14.13 | Third-Party Risk | Vendor application access | 118.14 | done v3.17.NEXT |
| 14.14 | Third-Party Risk | Vendor administrative access | 118.14 | done v3.17.NEXT |
| 14.15 | Third-Party Risk | Vendor MFA | 118.14 | done v3.17.NEXT |
| 14.16 | Third-Party Risk | Vendor remote access | 118.14 | done v3.17.NEXT |
| 14.17 | Third-Party Risk | Security assessments | 118.14 | done v3.17.NEXT |
| 14.18 | Third-Party Risk | Contractual responsibilities | 118.14 | done v3.17.NEXT |
| 14.19 | Third-Party Risk | Data processing responsibilities | 118.14 | done v3.17.NEXT |
| 14.20 | Third-Party Risk | Vendor incident notification | 118.14 | done v3.17.NEXT |
| 14.21 | Third-Party Risk | Vendor access expiration | 118.14 | done v3.17.NEXT |
| 14.22 | Third-Party Risk | Vendor offboarding | 118.14 | done v3.17.NEXT |
| 14.23 | Third-Party Risk | Vendor dependencies | 118.14 | done v3.17.NEXT |
| 14.24 | Third-Party Risk | Single points of failure | 118.14 | done v3.17.NEXT |
| 14.25 | Human Risk | Security awareness training | 118.14 | done v3.17.NEXT |
| 14.26 | Human Risk | Training completion | 118.14 | done v3.17.NEXT |
| 14.27 | Human Risk | Phishing simulations | 118.14 | done v3.17.NEXT |
| 14.28 | Human Risk | Incident reporting | 118.14 | done v3.17.NEXT |
| 14.29 | Human Risk | Password practices | 118.14 | done v3.17.NEXT |
| 14.30 | Human Risk | Social engineering awareness | 118.14 | done v3.17.NEXT |
| 14.31 | Human Risk | Employee policies | 118.14 | done v3.17.NEXT |
| 14.32 | Human Risk | Acceptable use | 118.14 | done v3.17.NEXT |
| 14.33 | Human Risk | Personal device policies | 118.14 | done v3.17.NEXT |
| 14.34 | Human Risk | Remote work policies | 118.14 | done v3.17.NEXT |
| 14.35 | Human Risk | Onboarding and offboarding | 118.14 | done v3.17.NEXT |
| 14.36 | Human Risk | Policy acknowledgements | 118.14 | done v3.17.NEXT |
| 14.37 | Governance | Cyber insurance | 118.14 | done v3.17.NEXT |
| 14.38 | Governance | Security policies | 118.14 | done v3.17.NEXT |
| 14.39 | Governance | Written procedures | 118.14 | done v3.17.NEXT |
| 14.40 | Governance | Regulatory requirements | 118.14 | done v3.17.NEXT |
| 14.41 | Governance | Risk assessments | 118.14 | done v3.17.NEXT |
| 14.42 | Governance | Change management | 118.14 | done v3.17.NEXT |
| 14.43 | Governance | Asset management | 118.14 | done v3.17.NEXT |
| 14.44 | Governance | Access reviews | 118.14 | done v3.17.NEXT |
| 14.45 | Governance | Incident response planning | 118.14 | done v3.17.NEXT |
| 14.46 | Governance | Business continuity planning | 118.14 | done v3.17.NEXT |
| 14.47 | Governance | Security review schedules | 118.14 | done v3.17.NEXT |
| 14.48 | Governance | Customer-approved exceptions | 118.14 | done v3.17.NEXT |

## 15. Scoring Engine

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 15.1 | | Build a transparent, deterministic, versioned and configurable scoring engine. | 118.3 | planned |
| 15.2 | | Do not allow an LLM to independently determine numerical scores. | 118.3 | planned |
| 15.3 | | 1. INHERENT RISK | 118.3 | planned |
| 15.4 | | Exposure and business impact before safeguards. | 118.3 | planned |
| 15.5 | | 2. RESIDUAL RISK | 118.3 | planned |
| 15.6 | | Remaining risk after considering applicable and effective safeguards. | 118.3 | planned |
| 15.7 | | This is the primary displayed risk score. | 118.3 | planned |
| 15.8 | | 3. ASSESSMENT COMPLETENESS | 118.3 | planned |
| 15.9 | | Percentage of applicable assessment information completed. | 118.3 | planned |
| 15.10 | | Higher completeness is better. | 118.3 | planned |
| 15.11 | | 4. EVIDENCE CONFIDENCE | 118.3 | planned |
| 15.12 | | Reliability, quality and freshness of supporting evidence. | 118.3 | planned |
| 15.13 | | Higher confidence is better. | 118.3 | planned |
| 15.14 | | Clearly distinguish risk scores from coverage and confidence percentages. | 118.3 | planned |
| 15.15 | Initial Category Weights | External exposure              18% Identity and authentication    15% Endpoint and server security   12% Internal network               10% Remote access                  10% Backup and recovery            10% Email security                  7% Monitoring and response         6% Cloud and SaaS                  4% Data protection                 3% Third-party risk                2% Human risk                      2% Physical security               1% | 118.3 | planned |
| 15.16 | Initial Category Weights | Total                         100% | 118.3 | planned |
| 15.17 | Initial Category Weights | Governance and business profile factors should influence applicable controls, impact, assessment requirements and review frequency. | 118.3 | planned |
| 15.18 | Initial Category Weights | Allow administrators to customize weights, scoring thresholds, criticality, control applicability and assessment templates. | 118.3 | planned |
| 15.19 | Initial Category Weights | Implement risk calculations that account for: Business impact | 118.3 | planned |
| 15.20 | Initial Category Weights | Implement risk calculations that account for: Exposure | 118.3 | planned |
| 15.21 | Initial Category Weights | Implement risk calculations that account for: Service criticality | 118.3 | planned |
| 15.22 | Initial Category Weights | Implement risk calculations that account for: Data sensitivity | 118.3 | planned |
| 15.23 | Initial Category Weights | Implement risk calculations that account for: Threat likelihood | 118.3 | planned |
| 15.24 | Initial Category Weights | Implement risk calculations that account for: Applicable vulnerabilities | 118.3 | planned |
| 15.25 | Initial Category Weights | Implement risk calculations that account for: Safeguard effectiveness | 118.3 | planned |
| 15.26 | Initial Category Weights | Implement risk calculations that account for: Safeguard coverage | 118.3 | planned |
| 15.27 | Initial Category Weights | Implement risk calculations that account for: Compensating controls | 118.3 | planned |
| 15.28 | Initial Category Weights | Implement risk calculations that account for: Evidence freshness | 118.3 | planned |
| 15.29 | Initial Category Weights | Implement risk calculations that account for: Unresolved incidents | 118.3 | planned |
| 15.30 | Initial Category Weights | Implement risk calculations that account for: Dependency concentration | 118.3 | planned |
| 15.31 | Initial Category Weights | Implement risk calculations that account for: Active threat intelligence | 118.3 | planned |
| 15.32 | Initial Category Weights | Use a documented scoring rubric. | 118.3 | planned |
| 15.33 | Initial Category Weights | Prevent double-counting identical findings across multiple categories or integrations. | 118.3 | planned |
| 15.34 | Initial Category Weights | Prevent numerous low-risk assets from masking a critical system. | 118.3 | planned |
| 15.35 | Initial Category Weights | Normalize applicable category weights when categories are legitimately not applicable. | 118.3 | planned |
| 15.36 | Initial Category Weights | Do not allow users to mark a category not applicable without appropriate permissions and documented justification. | 118.3 | done v3.17.NEXT |
| 15.37 | Unknown Information | Unknown is not secure. Unknown is not automatically a confirmed failure. | 118.3 | planned |
| 15.38 | Unknown Information | Maintain an uncertainty indicator and configurable conservative treatment of missing evidence. | 118.3 | planned |
| 15.39 | Unknown Information | Do not display a misleading favorable rating when insufficient information exists. | 118.3 | planned |
| 15.40 | Unknown Information | Support a provisional risk score where appropriate. | 118.3 | planned |
| 15.41 | Unknown Information | Display Insufficient Data when an assessment cannot reliably be calculated. | 118.3 | planned |
| 15.42 | Unknown Information | Never present an empty assessment as zero risk. | 118.3 | planned |
| 15.43 | Critical Overrides | Implement configurable minimum overall risk thresholds for confirmed critical conditions. | 118.3 | planned |
| 15.44 | Critical Overrides | Active unresolved system compromise                 100 Applicable unmitigated known exploited vulnerability on an internet-facing system           95 Unrestricted public RDP without MFA                  95 Unauthenticated public administrative interface      95 No recoverable backups for critical systems          85 Privileged cloud accounts without MFA                80 Unsupported internet-facing server without effective compensating protections                   80 | 118.3 | planned |
| 15.45 | Critical Overrides | Store and display the triggering condition, asset, evidence, reason and remediation requirement. | 118.3 | planned |
| 15.46 | Critical Overrides | Do not silently suppress critical overrides through risk acceptance. | 118.3 | planned |
| 15.47 | Critical Overrides | These are configurable product defaults requiring calibration, not universal industry risk ratings. | 118.3 | planned |
| 15.48 | Control States | Verified effective | 118.3 | planned |
| 15.49 | Control States | Enabled but unverified | 118.3 | planned |
| 15.50 | Control States | Partially implemented | 118.3 | planned |
| 15.51 | Control States | Monitoring only | 118.3 | planned |
| 15.52 | Control States | Missing | 118.3 | planned |
| 15.53 | Control States | Misconfigured | 118.3 | planned |
| 15.54 | Control States | Failed | 118.3 | planned |
| 15.55 | Control States | Unknown | 118.3 | planned |
| 15.56 | Control States | Stale | 118.3 | planned |
| 15.57 | Control States | Not applicable | 118.3 | planned |
| 15.58 | Control States | Compensating control | 118.3 | planned |
| 15.59 | Control States | Accepted risk | 118.3 | planned |
| 15.60 | Control States | Preserve underlying control effectiveness independently from exception and acceptance status. | 118.3 | planned |
| 15.61 | Control States | Every score must be explainable. | 118.3 | planned |
| 15.62 | Control States | Provide a "Why this score?" view containing: Category weight | 118.3 | planned |
| 15.63 | Control States | Provide a "Why this score?" view containing: Applicable controls | 118.3 | planned |
| 15.64 | Control States | Provide a "Why this score?" view containing: Individual control contributions | 118.3 | planned |
| 15.65 | Control States | Provide a "Why this score?" view containing: Evidence | 118.3 | planned |
| 15.66 | Control States | Provide a "Why this score?" view containing: Affected assets | 118.3 | planned |
| 15.67 | Control States | Provide a "Why this score?" view containing: Effective safeguards | 118.3 | planned |
| 15.68 | Control States | Provide a "Why this score?" view containing: Missing safeguards | 118.3 | planned |
| 15.69 | Control States | Provide a "Why this score?" view containing: Critical overrides | 118.3 | planned |
| 15.70 | Control States | Provide a "Why this score?" view containing: Confidence | 118.3 | planned |
| 15.71 | Control States | Provide a "Why this score?" view containing: Applicable scoring model version | 118.3 | planned |
| 15.72 | Control States | Provide a "Why this score?" view containing: Recommended improvements | 118.3 | planned |

## 16. Threat Scenario Engine

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 16.1 | | Generate customer-specific threat scenarios based on documented exposure, business impact and existing safeguards. | 118.20 | done v3.17.NEXT — `threat_exposure/scoring/scenarios.py` (model `tea-scen-2026.1`), evaluated by recalc from the engine result and stored in `ScoreResult.breakdown["scenarios"]` |
| 16.2 | | Include: Internet-facing application compromise | 118.20 | done v3.17.NEXT |
| 16.3 | | Include: Ransomware | 118.20 | done v3.17.NEXT |
| 16.4 | | Include: Business email compromise | 118.20 | done v3.17.NEXT |
| 16.5 | | Include: Credential theft | 118.20 | done v3.17.NEXT |
| 16.6 | | Include: Unauthorized remote access | 118.20 | done v3.17.NEXT |
| 16.7 | | Include: Data exfiltration | 118.20 | done v3.17.NEXT |
| 16.8 | | Include: Insider threats | 118.20 | done v3.17.NEXT |
| 16.9 | | Include: Vendor compromise | 118.20 | done v3.17.NEXT |
| 16.10 | | Include: Cloud account compromise | 118.20 | done v3.17.NEXT |
| 16.11 | | Include: Unauthorized file sharing | 118.20 | done v3.17.NEXT |
| 16.12 | | Include: Backup destruction | 118.20 | done v3.17.NEXT |
| 16.13 | | Include: Loss of critical infrastructure | 118.20 | done v3.17.NEXT |
| 16.14 | | Include: Physical equipment theft | 118.20 | done v3.17.NEXT |
| 16.15 | | Include: Business interruption | 118.20 | done v3.17.NEXT |
| 16.16 | | Include: Sensitive information disclosure | 118.20 | done v3.17.NEXT |
| 16.17 | | Include: Loss of critical vendor services | 118.20 | done v3.17.NEXT |
| 16.18 | | For each scenario display: Description in plain English | 118.20 | done v3.17.NEXT |
| 16.19 | | For each scenario display: Likelihood | 118.20 | done v3.17.NEXT — 1-5 estimated rating from base threat, documented exposure, findings and incidents, reduced by preventive safeguard credit |
| 16.20 | | For each scenario display: Business impact | 118.20 | done v3.17.NEXT — 1-5 rating from business impact, data sensitivity and criticality (internet-facing scope criticality for 16.2), reduced by recovery safeguards |
| 16.21 | | For each scenario display: Inherent risk | 118.20 | done v3.17.NEXT |
| 16.22 | | For each scenario display: Residual risk | 118.20 | done v3.17.NEXT |
| 16.23 | | For each scenario display: Confidence | 118.20 | done v3.17.NEXT — weighted evidence confidence and completeness of the scenario safeguards; unknown below the threshold shows Insufficient data |
| 16.24 | | For each scenario display: Affected systems | 118.20 | done v3.17.NEXT — affected asset scopes (weak or unknown safeguards); a single weak scope is never masked |
| 16.25 | | For each scenario display: Affected applications | 118.20 | done v3.17.NEXT — affected external services (internet-facing services for 16.2) |
| 16.26 | | For each scenario display: Affected locations | 118.20 | done v3.17.NEXT — affected location scopes |
| 16.27 | | For each scenario display: Affected business processes | 118.20 | done v3.17.NEXT — business processes linked to the affected services, assets and locations |
| 16.28 | | For each scenario display: Relevant data classifications | 118.20 | done v3.17.NEXT — relevant classifications with held / not held / unknown from the data classification records |
| 16.29 | | For each scenario display: Existing safeguards | 118.20 | done v3.17.NEXT |
| 16.30 | | For each scenario display: Missing safeguards | 118.20 | done v3.17.NEXT |
| 16.31 | | For each scenario display: Recommended remediation | 118.20 | done v3.17.NEXT — largest weighted gaps first, links to the control pages and the what-if planner |
| 16.32 | | For each scenario display: Associated tickets | 118.20 | done v3.17.NEXT — tickets of the associated open findings |
| 16.33 | | For each scenario display: Associated projects | 118.20 | done v3.17.NEXT — projects of the associated open findings |
| 16.34 | | For each scenario display: Estimated remediation cost | 118.20 | done v3.17.NEXT — sum of the associated findings' estimates (needs threat_view_costs); findings without an estimate are counted |
| 16.35 | | For each scenario display: Projected risk reduction | 118.20 | done v3.17.NEXT — scenario-model projection with every missing, partial and unknown safeguard verified, labelled projected |
| 16.36 | | Provide a professional likelihood-versus-impact heatmap. | 118.20 | done v3.17.NEXT — 5 x 5 likelihood x impact heatmap (Customer 360 section and scenario page); insufficient-data scenarios are listed apart, never plotted |
| 16.37 | | Avoid presenting estimated likelihood ratings as statistically validated incident probabilities. | 118.20 | done v3.17.NEXT — ratings are labelled estimates from the documented posture on every page and in each explanation |

## 17. Threat Intelligence Correlation

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 17.1 | | Support defensive correlation against trusted threat intelligence and vendor advisories. | 118.25 | done v3.17.NEXT |
| 17.2 | | Potential sources: CISA Known Exploited Vulnerabilities | 118.25 | partial v3.17.NEXT — entered or imported from a file (CSV / JSON); no feed download (no existing integration downloads one) |
| 17.3 | | Potential sources: NVD | 118.25 | partial v3.17.NEXT — entered or imported from a file; no feed download |
| 17.4 | | Potential sources: CVE records | 118.25 | done v3.17.NEXT |
| 17.5 | | Potential sources: Microsoft security advisories | 118.25 | partial v3.17.NEXT — entered or imported from a file; no feed download |
| 17.6 | | Potential sources: Vendor security advisories | 118.25 | partial v3.17.NEXT — entered or imported from a file; no feed download |
| 17.7 | | Potential sources: Existing security integrations | 118.25 | partial v3.17.NEXT — RMM software inventory is correlated; no connected security integration supplies advisories |
| 17.8 | | Potential sources: Existing vulnerability management platforms | 118.25 | partial v3.17.NEXT — file import only; no vulnerability management integration exists to read from |
| 17.9 | | Correlate published information with authorized, documented customer inventory, versions and patch records. | 118.25 | done v3.17.NEXT |
| 17.10 | | Clearly distinguish: Confirmed affected | 118.25 | done v3.17.NEXT |
| 17.11 | | Clearly distinguish: Potentially affected | 118.25 | done v3.17.NEXT |
| 17.12 | | Clearly distinguish: Version unknown | 118.25 | done v3.17.NEXT |
| 17.13 | | Clearly distinguish: Patch status unknown | 118.25 | done v3.17.NEXT |
| 17.14 | | Clearly distinguish: Mitigated | 118.25 | done v3.17.NEXT |
| 17.15 | | Clearly distinguish: Remediated | 118.25 | done v3.17.NEXT |
| 17.16 | | Clearly distinguish: Not affected | 118.25 | done v3.17.NEXT |
| 17.17 | | Clearly distinguish: Requires verification | 118.25 | done v3.17.NEXT |
| 17.18 | | Provide an MSP-wide affected customer report. | 118.25 | done v3.17.NEXT |
| 17.19 | | Include: Advisory publication date | 118.25 | done v3.17.NEXT |
| 17.20 | | Include: Patch availability date | 118.25 | done v3.17.NEXT |
| 17.21 | | Include: Customer exposure | 118.25 | done v3.17.NEXT |
| 17.22 | | Include: Affected inventory | 118.25 | done v3.17.NEXT |
| 17.23 | | Include: Existing protections | 118.25 | partial v3.17.NEXT — safeguards recorded on the matched external service; endpoint protection states are not shown |
| 17.24 | | Include: Responsible technician | 118.25 | done v3.17.NEXT |
| 17.25 | | Include: Remediation deadline | 118.25 | done v3.17.NEXT |
| 17.26 | | Include: Associated tickets | 118.25 | done v3.17.NEXT |
| 17.27 | | Include: Verification status | 118.25 | done v3.17.NEXT |
| 17.28 | | Use existing inventory and authorized integration data. | 118.25 | done v3.17.NEXT |
| 17.29 | | Do not introduce exploit testing, offensive scanning or unauthorized probing as part of this feature. | 118.25 | done v3.17.NEXT |

## 18. Automated Assessments And Integrations

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 18.1 | | Build an integration adapter architecture. | 118.24 | done v3.17.NEXT — `threat_exposure/adapters/` registry, one writer (`runner.apply`), job and pages |
| 18.2 | | Support existing integrations first and provide extensibility for: rem0te | 118.24 | done v3.17.NEXT — read as an RMM provider (endpoint_local, prefill.monitoring, remote_access) |
| 18.3 | | Support existing integrations first and provide extensibility for: OPNMGR | 118.24 | partial v3.17.NEXT — labelled planned: Clientst0r stores no OPNMGR data; registry slot ready |
| 18.4 | | Support existing integrations first and provide extensibility for: m0nitor | 118.24 | partial v3.17.NEXT — labelled planned: Clientst0r stores no m0nitor data; registry slot ready |
| 18.5 | | Support existing integrations first and provide extensibility for: Microsoft 365 | 118.24 | done v3.17.NEXT — identity_local, cloud_local, email_local from the stored sync |
| 18.6 | | Support existing integrations first and provide extensibility for: Microsoft Entra | 118.24 | done v3.17.NEXT — conditional access and Entra device compliance (identity_local, endpoint_local) |
| 18.7 | | Support existing integrations first and provide extensibility for: Microsoft Intune | 118.24 | done v3.17.NEXT — device management connections, Intune provider (endpoint_local) |
| 18.8 | | Support existing integrations first and provide extensibility for: Microsoft Defender | 118.24 | partial v3.17.NEXT — connection health and alerts only; per-device protection state is not stored |
| 18.9 | | Support existing integrations first and provide extensibility for: SentinelOne | 118.24 | partial v3.17.NEXT — connection health and alerts only; per-device protection state is not stored |
| 18.10 | | Support existing integrations first and provide extensibility for: NinjaOne | 118.24 | done v3.17.NEXT — RMM provider (endpoint_local, prefill.monitoring, remote_access) |
| 18.11 | | Support existing integrations first and provide extensibility for: Other RMM platforms | 118.24 | done v3.17.NEXT — every synced RMM provider |
| 18.12 | | Support existing integrations first and provide extensibility for: Other EDR platforms | 118.24 | partial v3.17.NEXT — security vendor connections and alerts; Datto RMM antivirus state |
| 18.13 | | Support existing integrations first and provide extensibility for: Firewall management platforms | 118.24 | partial v3.17.NEXT — firewall vendor connections, network configuration backups, UniFi |
| 18.14 | | Support existing integrations first and provide extensibility for: DNS filtering platforms | 118.24 | partial v3.17.NEXT — no integration; documented Customer 360 profile state only; labelled |
| 18.15 | | Support existing integrations first and provide extensibility for: Secure web gateways | 118.24 | partial v3.17.NEXT — labelled planned: no data stored |
| 18.16 | | Support existing integrations first and provide extensibility for: Email security providers | 118.24 | partial v3.17.NEXT — domain records only (email_local); labelled |
| 18.17 | | Support existing integrations first and provide extensibility for: Backup platforms | 118.24 | done v3.17.NEXT — backup monitoring (prefill.backup, prefill.monitoring) |
| 18.18 | | Support existing integrations first and provide extensibility for: Vulnerability management platforms | 118.24 | partial v3.17.NEXT — labelled planned: no scanner data stored; correlation is 118.25 |
| 18.19 | | Support existing integrations first and provide extensibility for: SIEM and SOC platforms | 118.24 | partial v3.17.NEXT — SIEM webhook endpoints only (prefill.monitoring) |
| 18.20 | | Support existing integrations first and provide extensibility for: Future WAF integrations | 118.24 | partial v3.17.NEXT — labelled planned: no WAF integration exists |
| 18.21 | | For each observation store: Customer | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.22 | | For each observation store: Asset | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.23 | | For each observation store: Control | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.24 | | For each observation store: Source | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.25 | | For each observation store: Observation timestamp | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.26 | | For each observation store: Last successful synchronization | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.27 | | For each observation store: Raw status | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.28 | | For each observation store: Normalized status | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.29 | | For each observation store: Evidence reference | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.30 | | For each observation store: Confidence | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.31 | | For each observation store: Expiration or freshness period | 118.24 | done v3.17.NEXT — `Observation` fields (118.2) written by `adapters.runner.apply` |
| 18.32 | | Allow manual documentation and verification when integrations are unavailable. | 118.24 | done v3.17.NEXT — controls without a source stay manual on the category pages; adapters never overwrite a person's answer |
| 18.33 | | Never fabricate integration support or successful observations. | 118.24 | done v3.17.NEXT — only stored data is read; planned adapters observe nothing |
| 18.34 | | Clearly label planned or unsupported adapters. | 118.24 | done v3.17.NEXT — registry page with available / partly available / planned labels |
| 18.35 | | A disconnected integration must not silently mark a control healthy or erase historical evidence. | 118.24 | done v3.17.NEXT — stale or disconnected sources read stale (row and `adapters.evidence`); observations superseded, never deleted |
| 18.36 | | Detect disagreements between manual documentation and observed integration data. | 118.24 | done v3.17.NEXT — `adapters.conflicts.detect` (answer and source disagreements) |
| 18.37 | | Create review tasks when conflicting information exists. | 118.24 | done v3.17.NEXT — `ObservationConflict` review tasks, resolved with `threat_verify_controls`, audited |
| 18.38 | | Use read-only integrations by default. | 118.24 | done v3.17.NEXT — adapters only read stored data; nothing is written to an integration |

## 19. Findings And Remediation

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 19.1 | | Generate actionable findings. | 118.17 | done v3.17.NEXT |
| 19.2 | | Every finding should contain: Unique identifier | 118.17 | done v3.17.NEXT |
| 19.3 | | Every finding should contain: Customer | 118.17 | done v3.17.NEXT |
| 19.4 | | Every finding should contain: Title | 118.17 | done v3.17.NEXT |
| 19.5 | | Every finding should contain: Description | 118.17 | done v3.17.NEXT |
| 19.6 | | Every finding should contain: Category | 118.17 | done v3.17.NEXT |
| 19.7 | | Every finding should contain: Severity | 118.17 | done v3.17.NEXT |
| 19.8 | | Every finding should contain: Risk contribution | 118.17 | done v3.17.NEXT |
| 19.9 | | Every finding should contain: Affected systems | 118.17 | done v3.17.NEXT |
| 19.10 | | Every finding should contain: Business impact | 118.17 | done v3.17.NEXT |
| 19.11 | | Every finding should contain: Supporting evidence | 118.17 | done v3.17.NEXT |
| 19.12 | | Every finding should contain: Detection source | 118.17 | done v3.17.NEXT |
| 19.13 | | Every finding should contain: First identified | 118.17 | done v3.17.NEXT |
| 19.14 | | Every finding should contain: Last observed | 118.17 | done v3.17.NEXT |
| 19.15 | | Every finding should contain: Responsible technician | 118.17 | done v3.17.NEXT |
| 19.16 | | Every finding should contain: Responsible party | 118.17 | done v3.17.NEXT |
| 19.17 | | Every finding should contain: Recommended remediation | 118.17 | done v3.17.NEXT |
| 19.18 | | Every finding should contain: Estimated labor | 118.17 | done v3.17.NEXT |
| 19.19 | | Every finding should contain: Estimated one-time cost | 118.17 | done v3.17.NEXT |
| 19.20 | | Every finding should contain: Estimated recurring cost | 118.17 | done v3.17.NEXT |
| 19.21 | | Every finding should contain: Target completion date | 118.17 | done v3.17.NEXT |
| 19.22 | | Every finding should contain: Associated ticket | 118.17 | done v3.17.NEXT |
| 19.23 | | Every finding should contain: Associated project | 118.17 | done v3.17.NEXT |
| 19.24 | | Every finding should contain: Associated quote | 118.17 | done v3.17.NEXT |
| 19.25 | | Every finding should contain: Status | 118.17 | done v3.17.NEXT |
| 19.26 | | Every finding should contain: Resolution evidence | 118.17 | done v3.17.NEXT |
| 19.27 | | Every finding should contain: Verification date | 118.17 | done v3.17.NEXT |
| 19.28 | | Statuses: New | 118.17 | done v3.17.NEXT |
| 19.29 | | Statuses: Under review | 118.17 | done v3.17.NEXT |
| 19.30 | | Statuses: Confirmed | 118.17 | done v3.17.NEXT |
| 19.31 | | Statuses: Assigned | 118.17 | done v3.17.NEXT |
| 19.32 | | Statuses: Scheduled | 118.17 | done v3.17.NEXT |
| 19.33 | | Statuses: In progress | 118.17 | done v3.17.NEXT |
| 19.34 | | Statuses: Awaiting customer | 118.17 | done v3.17.NEXT |
| 19.35 | | Statuses: Awaiting vendor | 118.17 | done v3.17.NEXT |
| 19.36 | | Statuses: Pending verification | 118.17 | done v3.17.NEXT |
| 19.37 | | Statuses: Remediated | 118.17 | done v3.17.NEXT |
| 19.38 | | Statuses: Accepted risk | 118.17 | done v3.17.NEXT |
| 19.39 | | Statuses: False positive | 118.17 | done v3.17.NEXT |
| 19.40 | | Statuses: Reopened | 118.17 | done v3.17.NEXT |
| 19.41 | | Provide actions: Create ticket | 118.17 | done v3.17.NEXT |
| 19.42 | | Provide actions: Create project | 118.17 | done v3.17.NEXT |
| 19.43 | | Provide actions: Create quote | 118.17 | done v3.17.NEXT |
| 19.44 | | Provide actions: Assign technician | 118.17 | done v3.17.NEXT |
| 19.45 | | Provide actions: Schedule review | 118.17 | done v3.17.NEXT |
| 19.46 | | Provide actions: Request customer approval | 118.17 | done v3.17.NEXT — the request is recorded on the finding (who, when, what) and the finding moves to Awaiting customer; the customer decides in the decisions register and the portal risk decisions page (118.22) |
| 19.47 | | Provide actions: Document exception | 118.17 | done v3.17.NEXT — creates a RiskException awaiting approval; approved, rejected, renewed or revoked in the decisions register (118.22) |
| 19.48 | | Provide actions: Accept risk | 118.17 | done v3.17.NEXT — RiskException with decision accepted risk and an expiry; the technical score is unchanged (finding keeps counting, a linked control keeps its state); renewal and customer acknowledgement are 118.22 |
| 19.49 | | Provide actions: Attach evidence | 118.17 | done v3.17.NEXT |
| 19.50 | | Provide actions: Verify remediation | 118.17 | done v3.17.NEXT |
| 19.51 | | Provide actions: Recalculate risk | 118.17 | done v3.17.NEXT |
| 19.52 | | Avoid duplicate findings and duplicate tickets. | 118.17 | done v3.17.NEXT — one finding per dedup key and customer (database constraint); one ticket, project and quote per finding, a second request returns the linked record |
| 19.53 | | Reopen previously resolved findings when evidence confirms the condition has returned. | 118.17 | done v3.17.NEXT — a remediated finding whose condition the source shows again is reopened (reopened count kept, the ticket gets a note) |
| 19.54 | | Ticket closure alone must not automatically prove remediation. | 118.17 | done v3.17.NEXT — a closed ticket moves the finding to Pending verification, which still counts; only Verify remediation (threat_resolve_findings, evidence, source cleared) sets Remediated |

## 20. What-If Analysis And Remediation Planning

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 20.1 | | Build an interactive risk reduction planner. | 118.21 | done v3.17.NEXT — `/threat-exposure/<customer>/planner/` (`views_planner.py`, `planner.py`, `scoring/planner.py`) |
| 20.2 | | Allow technicians to select proposed improvements and display: Current risk | 118.21 | done v3.17.NEXT |
| 20.3 | | Allow technicians to select proposed improvements and display: Projected risk | 118.21 | done v3.17.NEXT |
| 20.4 | | Allow technicians to select proposed improvements and display: Projected risk reduction | 118.21 | done v3.17.NEXT |
| 20.5 | | Allow technicians to select proposed improvements and display: One-time costs | 118.21 | done v3.17.NEXT — from the findings' estimates (threat_view_costs) |
| 20.6 | | Allow technicians to select proposed improvements and display: Monthly recurring costs | 118.21 | done v3.17.NEXT — from the findings' estimates (threat_view_costs) |
| 20.7 | | Allow technicians to select proposed improvements and display: Annual recurring costs | 118.21 | done v3.17.NEXT — monthly x 12 |
| 20.8 | | Allow technicians to select proposed improvements and display: Estimated labor | 118.21 | done v3.17.NEXT — sum of the findings' labour estimates |
| 20.9 | | Allow technicians to select proposed improvements and display: Implementation priority | 118.21 | done v3.17.NEXT — critical conditions first, then the finding severity |
| 20.10 | | Allow technicians to select proposed improvements and display: Dependencies | 118.21 | partial v3.17.NEXT — dependencies between remediations are not modelled; the page says so |
| 20.11 | | Allow technicians to select proposed improvements and display: Remaining critical findings | 118.21 | done v3.17.NEXT — critical findings still counted after the plan |
| 20.12 | | Allow technicians to select proposed improvements and display: Remaining risk | 118.21 | done v3.17.NEXT |
| 20.13 | | Allow technicians to select proposed improvements and display: Recommended implementation order | 118.21 | done v3.17.NEXT — critical conditions first, then projected reduction per hour of labour (each item projected alone through the engine) |
| 20.14 | | Current risk: 78 | 118.21 | done v3.17.NEXT — the example is a display example; the current engine score of the stored inputs is shown |
| 20.15 | | Enable geographic restrictions Enable inbound and outbound IP reputation Enforce administrative MFA Remediate outstanding security updates Implement WAF Implement immutable backups Implement centralized monitoring | 118.21 | done v3.17.NEXT — any combination of controls and findings can be chosen; the recommended set is one click |
| 20.16 | | Projected risk: 34 | 118.21 | done v3.17.NEXT — projected engine score of the chosen set |
| 20.17 | | Recalculate the complete scenario through the actual scoring engine. | 118.21 | done v3.17.NEXT — full engine run on the inputs stored with the latest score (`ScoreEngineData`) |
| 20.18 | | Do not simply add individual projected reductions because controls may overlap. | 118.21 | done v3.17.NEXT — one recalculation of the whole set; per-item reductions are shown separately and never summed |
| 20.19 | | Keep projected improvements separate from verified improvements. | 118.21 | done v3.17.NEXT — saved plans (`RemediationPlan`) are labelled projected and never stored as results or snapshots |
| 20.20 | | Never change the actual risk assessment until remediation has been verified. | 118.21 | done v3.17.NEXT — the planner writes no ScoreResult, snapshot or control answer (tested) |
| 20.21 | | Allow converting selected recommendations into quotes, projects and tickets using existing Clientst0r functionality. | 118.21 | done v3.17.NEXT — plans convert through the 118.17 finding actions: one ticket, project and quote per finding, never duplicated |

## 21. Risk Acceptance And Customer Decisions

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 21.1 | | Implement formal risk acceptance and exception management. | 118.22 | done v3.17.NEXT — threat_exposure/acceptance.py on the RiskException record: request, approval by another approver, re-review, renewal, revoke, expiry |
| 21.2 | | Record: Identified risk | 118.22 | done v3.17.NEXT — identified_risk (filled from the finding or control) |
| 21.3 | | Record: Affected assets | 118.22 | done v3.17.NEXT — affected assets (from the finding, or chosen on the request form) |
| 21.4 | | Record: Business impact | 118.22 | done v3.17.NEXT — business impact |
| 21.5 | | Record: Recommended remediation | 118.22 | done v3.17.NEXT — recommended remediation |
| 21.6 | | Record: Estimated cost | 118.22 | done v3.17.NEXT — estimated cost (shown and entered only with threat_view_costs) |
| 21.7 | | Record: Customer decision | 118.22 | done v3.17.NEXT — requested decision and the decision in force; the register filters by decision |
| 21.8 | | Record: Reason for declining | 118.22 | done v3.17.NEXT — decline_reason from the justification of a Declined request |
| 21.9 | | Record: Compensating controls | 118.22 | done v3.17.NEXT — compensating controls |
| 21.10 | | Record: Responsible customer representative | 118.22 | done v3.17.NEXT — customer representative (contact or name) and business owner |
| 21.11 | | Record: Technician | 118.22 | done v3.17.NEXT — technician (requester); approver, reviewer and revoker are recorded too |
| 21.12 | | Record: Approval date | 118.22 | done v3.17.NEXT — approval date and time, approver |
| 21.13 | | Record: Acceptance date | 118.22 | done v3.17.NEXT — acceptance date set on approval |
| 21.14 | | Record: Expiration date | 118.22 | done v3.17.NEXT — expiry date, always required |
| 21.15 | | Record: Next review date | 118.22 | done v3.17.NEXT — next review date; overdue reviews raise a reminder |
| 21.16 | | Record: Supporting documents | 118.22 | done v3.17.NEXT — supporting documents (customer documents) |
| 21.17 | | Record: Electronic acknowledgement | 118.22 | done v3.17.NEXT — portal acknowledgement behind "Electronic acknowledgement": name, time, IP, browser and the exact text with its SHA-256 |
| 21.18 | | Record: Associated correspondence | 118.22 | done v3.17.NEXT — associated correspondence; review outcomes are appended |
| 21.19 | | Record: Full change history | 118.22 | done v3.17.NEXT — every step audited; the decision page lists the change history |
| 21.20 | | Support: Approved | 118.22 | done v3.17.NEXT — approval of a request; the Approved status is kept for existing records |
| 21.21 | | Support: Declined | 118.22 | done v3.17.NEXT — Declined (customer declined the recommendation) |
| 21.22 | | Support: Deferred | 118.22 | done v3.17.NEXT — Deferred (the finding stays open with a review date) |
| 21.23 | | Support: Accepted risk | 118.22 | done v3.17.NEXT — Accepted risk |
| 21.24 | | Support: Temporary exception | 118.22 | done v3.17.NEXT — Temporary exception (also from "Document exception" on a finding) |
| 21.25 | | Support: Pending approval | 118.22 | done v3.17.NEXT — Pending approval for every request |
| 21.26 | | Support: Expired | 118.22 | done v3.17.NEXT — Expired by the scheduled job; a past-date decision reads Expired before the job runs |
| 21.27 | | Support: Revoked | 118.22 | done v3.17.NEXT — Revoked (and Request rejected, Transferred added) |
| 21.28 | | Accepted risks must remain visible in the residual risk score. | 118.22 | done v3.17.NEXT — the finding keeps counting and a control keeps its technical state; "Accepted risks" shown beside the score |
| 21.29 | | Risk acceptance is an administrative decision and does not automatically reduce the underlying technical risk. | 118.22 | done v3.17.NEXT — decisions never change engine inputs; tested (scenario 3) |
| 21.30 | | Generate reminders for expiring exceptions and overdue reviews. | 118.22 | done v3.17.NEXT — manage.py threat_exposure_maintenance on the scheduler: expiry within 14 days and overdue reviews, once per date, e-mail through the existing notification settings |
| 21.31 | | Support customer-facing risk acknowledgement documents. | 118.22 | done v3.17.NEXT — staff write and review the text, the portal user reads and acknowledges it (Risk decisions in the portal) |
| 21.32 | | Do not represent these documents as guaranteed legal protection or automatic regulatory compliance. | 118.22 | done v3.17.NEXT — the portal page and the staff form state that it is not legal protection or proof of compliance |

## 22. Customer-Facing Reports

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 22.1 | | This is a high-priority requirement. | 118.23 | done v3.17.NEXT |
| 22.2 | | Integrate the assessment directly into existing client reports, monthly reports and quarterly business review reports. | 118.23 | partial v3.17.NEXT — no QBR or monthly client-report feature exists in the codebase: the assessment is a standalone "Quarterly business review" report type and two report types (technical assessment, latest released customer report) registered with the existing scheduled reports (reports.ScheduledReport) |
| 22.3 | | Create a dedicated professional Security & Risk Assessment report. | 118.23 | done v3.17.NEXT |
| 22.4 | | Support: Customer portal presentation | 118.23 | done v3.17.NEXT |
| 22.5 | | Support: Printable HTML | 118.23 | done v3.17.NEXT |
| 22.6 | | Support: PDF | 118.23 | done v3.17.NEXT |
| 22.7 | | Support: Scheduled reports | 118.23 | done v3.17.NEXT — registered with the reports app scheduler (`threat_exposure_technical`, `threat_exposure_customer`); a schedule only ever sends a released customer report. The scheduled PDF is the reports app's plain text PDF |
| 22.8 | | Support: Customer-branded reports | 118.23 | done v3.17.NEXT |
| 22.9 | | Support: MSP-branded reports | 118.23 | done v3.17.NEXT |
| 22.10 | | Support: White-label reports | 118.23 | done v3.17.NEXT |
| 22.11 | | Support: Configurable report sections | 118.23 | done v3.17.NEXT |
| 22.12 | | Support: Executive summary | 118.23 | done v3.17.NEXT |
| 22.13 | | Support: Detailed technical appendix | 118.23 | done v3.17.NEXT |
| 22.14 | Customer Executive Report | Page 1 should be visually impressive, concise and immediately understandable. | 118.23 | done v3.17.NEXT |
| 22.15 | Customer Executive Report | Include: Customer logo | 118.23 | done v3.17.NEXT |
| 22.16 | Customer Executive Report | Include: MSP logo | 118.23 | done v3.17.NEXT |
| 22.17 | Customer Executive Report | Include: Reporting period | 118.23 | done v3.17.NEXT |
| 22.18 | Customer Executive Report | Include: Overall risk score | 118.23 | done v3.17.NEXT |
| 22.19 | Customer Executive Report | Include: Risk classification | 118.23 | done v3.17.NEXT |
| 22.20 | Customer Executive Report | Include: Previous risk score | 118.23 | done v3.17.NEXT |
| 22.21 | Customer Executive Report | Include: Improvement or deterioration | 118.23 | done v3.17.NEXT |
| 22.22 | Customer Executive Report | Include: Industry and business profile summary | 118.23 | done v3.17.NEXT |
| 22.23 | Customer Executive Report | Include: Category risk bars | 118.23 | done v3.17.NEXT |
| 22.24 | Customer Executive Report | Include: Historical risk trend | 118.23 | done v3.17.NEXT |
| 22.25 | Customer Executive Report | Include: Critical findings | 118.23 | done v3.17.NEXT |
| 22.26 | Customer Executive Report | Include: Top five business risks | 118.23 | done v3.17.NEXT |
| 22.27 | Customer Executive Report | Include: Top five recommended improvements | 118.23 | done v3.17.NEXT |
| 22.28 | Customer Executive Report | Include: Assessment completeness | 118.23 | done v3.17.NEXT |
| 22.29 | Customer Executive Report | Include: Evidence confidence | 118.23 | done v3.17.NEXT |
| 22.30 | Customer Executive Report | Include: Last verification date | 118.23 | done v3.17.NEXT |
| 22.31 | Customer Executive Report | 1. Business and technology exposure summary 2. External application exposure 3. Internal protection coverage 4. Identity and MFA coverage 5. Endpoint and server protection 6. Email and cloud protection 7. Data protection and backup readiness 8. Threat likelihood and impact matrix 9. Improvements completed during reporting period 10. Outstanding recommendations 11. Proposed remediation roadmap 12. Estimated implementation costs 13. Projected risk reduction 14. Customer decisions and accepted risks 15. Next assessment and review date | 118.23 | partial v3.17.NEXT — all 15 pages are sections of the executive report; the threat likelihood and impact matrix (118.20), proposed remediation roadmap and projected risk reduction (118.21) show "Not available" until those items register a section provider |
| 22.32 | Customer Report Language | Explain findings in straightforward business language. | 118.23 | done v3.17.NEXT |
| 22.33 | Customer Report Language | "Three business applications are accessible from the internet without geographic access restrictions. Two are intended only for employees located in the United States. Restricting access to approved regions would reduce unnecessary exposure." | 118.23 | done v3.17.NEXT |
| 22.34 | Customer Report Language | Provide: What we found | 118.23 | done v3.17.NEXT |
| 22.35 | Customer Report Language | Provide: Why it matters | 118.23 | done v3.17.NEXT |
| 22.36 | Customer Report Language | Provide: What is currently protecting you | 118.23 | done v3.17.NEXT |
| 22.37 | Customer Report Language | Provide: What we recommend | 118.23 | done v3.17.NEXT |
| 22.38 | Customer Report Language | Provide: What it will cost | 118.23 | done v3.17.NEXT |
| 22.39 | Customer Report Language | Provide: How it affects your risk | 118.23 | done v3.17.NEXT |
| 22.40 | Customer Report Language | Avoid unnecessary technical jargon and fear-based sales language. | 118.23 | done v3.17.NEXT |
| 22.41 | Internal Technical Report | Include detailed evidence, configuration references, affected assets, control status, technical remediation, integration sources, verification history and technician responsibilities. | 118.23 | done v3.17.NEXT |
| 22.42 | Internal Technical Report | Protect sensitive infrastructure details. | 118.23 | done v3.17.NEXT |
| 22.43 | Internal Technical Report | Customer-facing reports must not expose internal-only notes, credentials, sensitive configuration, unauthorized customer data or unnecessary infrastructure information. | 118.23 | done v3.17.NEXT |
| 22.44 | Internal Technical Report | Provide a report preview before generation. | 118.23 | done v3.17.NEXT — a generated report is a draft shown as an HTML preview; it is reviewed before it is released to the portal, and the PDF is built from the same frozen content |
| 22.45 | Internal Technical Report | Ensure clean PDF pagination, readable charts, proper margins, no clipped content and no split headings. | 118.23 | partial v3.17.NEXT — ReportLab layout with letter margins, wrapped cells and repeated table headers; category bars and the trend are coloured tables, not charts; headings are not yet kept with the table that follows |
| 22.46 | Internal Technical Report | Reports must look professionally designed and suitable for presentation to business owners, executives and boards. | 118.23 | partial v3.17.NEXT — structured, band-coloured HTML and PDF; no manual design review on a live install yet |

## 23. Msp-Wide Security Dashboard

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 23.1 | | Create a global Threat & Exposure dashboard. | 118.19 | done v3.17.NEXT |
| 23.2 | | Display: Total customers | 118.19 | done v3.17.NEXT |
| 23.3 | | Display: Customers assessed | 118.19 | done v3.17.NEXT |
| 23.4 | | Display: Customers without current assessments | 118.19 | done v3.17.NEXT |
| 23.5 | | Display: Average residual risk | 118.19 | done v3.17.NEXT |
| 23.6 | | Display: Critical-risk customers | 118.19 | done v3.17.NEXT |
| 23.7 | | Display: High-risk customers | 118.19 | done v3.17.NEXT |
| 23.8 | | Display: Customers improving | 118.19 | done v3.17.NEXT |
| 23.9 | | Display: Customers deteriorating | 118.19 | done v3.17.NEXT |
| 23.10 | | Display: Critical unresolved findings | 118.19 | done v3.17.NEXT |
| 23.11 | | Display: Overdue remediation | 118.19 | done v3.17.NEXT |
| 23.12 | | Display: Expiring accepted risks | 118.19 | done v3.17.NEXT |
| 23.13 | | Display: Stale assessments | 118.19 | done v3.17.NEXT |
| 23.14 | | Display: Unverified safeguards | 118.19 | done v3.17.NEXT |
| 23.15 | | Display: Integration failures | 118.19 | done v3.17.NEXT |
| 23.16 | | Display: Risk distribution | 118.19 | done v3.17.NEXT |
| 23.17 | | Display: Most common security gaps | 118.19 | done v3.17.NEXT |
| 23.18 | | Display: Highest-risk applications | 118.19 | done v3.17.NEXT |
| 23.19 | | Display: Highest-risk locations | 118.19 | done v3.17.NEXT |
| 23.20 | | Display: Recent significant changes | 118.19 | done v3.17.NEXT |
| 23.21 | | Customer Industry Overall risk External risk Internal risk Identity risk Endpoint risk Remote access risk Critical findings Assessment completeness Confidence 30-day change Last assessment Assigned technician | 118.19 | done v3.17.NEXT |
| 23.22 | | Provide saved filters and clickable queries for: Public-facing applications | 118.19 | done v3.17.NEXT |
| 23.23 | | Provide saved filters and clickable queries for: Missing inbound reputation filtering | 118.19 | done v3.17.NEXT |
| 23.24 | | Provide saved filters and clickable queries for: Missing outbound reputation filtering | 118.19 | done v3.17.NEXT |
| 23.25 | | Provide saved filters and clickable queries for: Missing geographic restrictions | 118.19 | done v3.17.NEXT |
| 23.26 | | Provide saved filters and clickable queries for: Unsupported external systems | 118.19 | done v3.17.NEXT |
| 23.27 | | Provide saved filters and clickable queries for: Public remote desktop exposure | 118.19 | done v3.17.NEXT |
| 23.28 | | Provide saved filters and clickable queries for: Incomplete MFA | 118.19 | done v3.17.NEXT |
| 23.29 | | Provide saved filters and clickable queries for: Missing administrative MFA | 118.19 | done v3.17.NEXT |
| 23.30 | | Provide saved filters and clickable queries for: Stale antivirus updates | 118.19 | done v3.17.NEXT |
| 23.31 | | Provide saved filters and clickable queries for: Failed security updates | 118.19 | done v3.17.NEXT |
| 23.32 | | Provide saved filters and clickable queries for: Missing EDR | 118.19 | done v3.17.NEXT |
| 23.33 | | Provide saved filters and clickable queries for: Unresponsive security agents | 118.19 | done v3.17.NEXT |
| 23.34 | | Provide saved filters and clickable queries for: Missing backup coverage | 118.19 | done v3.17.NEXT |
| 23.35 | | Provide saved filters and clickable queries for: Overdue restore tests | 118.19 | done v3.17.NEXT |
| 23.36 | | Provide saved filters and clickable queries for: Unauthorized remote access software | 118.19 | done v3.17.NEXT |
| 23.37 | | Provide saved filters and clickable queries for: High-risk vendor access | 118.19 | done v3.17.NEXT |
| 23.38 | | Provide saved filters and clickable queries for: Customers affected by new advisories | 118.19 | done v3.17.NEXT |
| 23.39 | | Provide saved filters and clickable queries for: Declined recommendations | 118.19 | done v3.17.NEXT |
| 23.40 | | Provide saved filters and clickable queries for: Overdue customer reviews | 118.19 | done v3.17.NEXT |
| 23.41 | | Respect existing customer access restrictions on all results, counts, charts, exports, search results and background jobs. | 118.19 | done v3.17.NEXT (results, counts, charts, exports and search of the dashboard; the dashboard runs no background job) |

## 24. Historical Reporting And Change Tracking

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 24.1 | | Store immutable assessment snapshots. | 118.18 | done v3.17.NEXT — AssessmentSnapshot rows refuse save after create and delete; retention follows the evidence retention (newest and incident-linked kept) |
| 24.2 | | Support: Daily snapshots | 118.18 | done v3.17.NEXT |
| 24.3 | | Support: Weekly snapshots | 118.18 | done v3.17.NEXT |
| 24.4 | | Support: Monthly snapshots | 118.18 | done v3.17.NEXT |
| 24.5 | | Support: Manual assessments | 118.18 | done v3.17.NEXT |
| 24.6 | | Support: Before-and-after remediation snapshots | 118.18 | done v3.17.NEXT |
| 24.7 | | Support: Quarterly business review snapshots | 118.18 | done v3.17.NEXT |
| 24.8 | | Support: Incident-related snapshots | 118.18 | done v3.17.NEXT |
| 24.9 | | Track: Previous score | 118.18 | done v3.17.NEXT |
| 24.10 | | Track: New score | 118.18 | done v3.17.NEXT |
| 24.11 | | Track: Reason for change | 118.18 | done v3.17.NEXT |
| 24.12 | | Track: Controls changed | 118.18 | done v3.17.NEXT |
| 24.13 | | Track: Findings opened | 118.18 | done v3.17.NEXT |
| 24.14 | | Track: Findings resolved | 118.18 | done v3.17.NEXT |
| 24.15 | | Track: Assets added | 118.18 | done v3.17.NEXT |
| 24.16 | | Track: Assets removed | 118.18 | done v3.17.NEXT |
| 24.17 | | Track: Evidence changes | 118.18 | done v3.17.NEXT |
| 24.18 | | Track: Scoring model version | 118.18 | done v3.17.NEXT |
| 24.19 | | Track: Policy changes | 118.18 | done v3.17.NEXT |
| 24.20 | | Track: Technician | 118.18 | done v3.17.NEXT |
| 24.21 | | Track: Timestamp | 118.18 | done v3.17.NEXT |
| 24.22 | | Allow historical comparisons at: 7 days | 118.18 | done v3.17.NEXT |
| 24.23 | | Allow historical comparisons at: 30 days | 118.18 | done v3.17.NEXT |
| 24.24 | | Allow historical comparisons at: 90 days | 118.18 | done v3.17.NEXT |
| 24.25 | | Allow historical comparisons at: 6 months | 118.18 | done v3.17.NEXT |
| 24.26 | | Allow historical comparisons at: 12 months | 118.18 | done v3.17.NEXT |
| 24.27 | | Allow historical comparisons at: Custom date range | 118.18 | done v3.17.NEXT |
| 24.28 | | Distinguish actual security improvements from score changes caused by changes to the scoring methodology. | 118.18 | done v3.17.NEXT — scoring.compare on the reproduced snapshots splits each change into posture and methodology; weights, thresholds, rules and the AI score adjustment on/off are methodology |
| 24.29 | | Allow historical reports to reproduce the assessment as it existed at the time. | 118.18 | done v3.17.NEXT — each snapshot stores the exact engine inputs and model (compressed); "Reproduce this assessment" recomputes and matches the stored scores |
| 24.30 | | Generate a security improvement timeline suitable for customer meetings. | 118.18 | done v3.17.NEXT |

## 25. Optional Ai Assistance

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 25.1 | | Integrate with existing optional Clientst0r AI functionality. | 118.26 | done v3.17.NEXT |
| 25.2 | | Allow AI assistance with: Executive summaries | 118.26 | done v3.17.NEXT |
| 25.3 | | Allow AI assistance with: Plain-English explanations | 118.26 | done v3.17.NEXT |
| 25.4 | | Allow AI assistance with: Technician recommendations | 118.26 | done v3.17.NEXT |
| 25.5 | | Allow AI assistance with: Customer recommendations | 118.26 | done v3.17.NEXT |
| 25.6 | | Allow AI assistance with: Identifying documentation gaps | 118.26 | done v3.17.NEXT |
| 25.7 | | Allow AI assistance with: Summarizing evidence | 118.26 | done v3.17.NEXT |
| 25.8 | | Allow AI assistance with: Remediation planning | 118.26 | done v3.17.NEXT |
| 25.9 | | Allow AI assistance with: Quarterly business review narratives | 118.26 | done v3.17.NEXT |
| 25.10 | | Allow AI assistance with: Drafting customer communications | 118.26 | done v3.17.NEXT |
| 25.11 | | Allow AI assistance with: Explaining score changes | 118.26 | done v3.17.NEXT |
| 25.12 | | Allow AI assistance with: Prioritizing confirmed findings | 118.26 | done v3.17.NEXT |
| 25.13 | | AI must not: Independently determine numerical risk scores | 118.26 | done v3.17.NEXT |
| 25.14 | | AI must not: Invent security findings | 118.26 | done v3.17.NEXT |
| 25.15 | | AI must not: Invent evidence | 118.26 | done v3.17.NEXT |
| 25.16 | | AI must not: Mark controls verified | 118.26 | done v3.17.NEXT |
| 25.17 | | AI must not: Approve exceptions | 118.26 | done v3.17.NEXT |
| 25.18 | | AI must not: Accept risks | 118.26 | done v3.17.NEXT |
| 25.19 | | AI must not: Close findings | 118.26 | done v3.17.NEXT |
| 25.20 | | AI must not: Make production configuration changes | 118.26 | done v3.17.NEXT — the module has no configuration-change path; AI only writes ai_suggested answers and drafts |
| 25.21 | | AI must not: Automatically send customer communications | 118.26 | done v3.17.NEXT |
| 25.22 | | Reference the underlying records supporting generated statements. | 118.26 | done v3.17.NEXT |
| 25.23 | | Use existing credential redaction, privacy protections and customer isolation. | 118.26 | done v3.17.NEXT |
| 25.24 | | All core functionality must work without AI. | 118.26 | done v3.17.NEXT |

## 26. Assessment Wizard

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 26.1 | | Create a guided assessment wizard for new and existing customers. | 118.15 | done v3.17.NEXT |
| 26.2 | | Automatically populate information already known to Clientst0r. | 118.15 | done v3.17.NEXT |
| 26.3 | | Ask conditional questions. | 118.15 | done v3.17.NEXT |
| 26.4 | | If no externally hosted applications exist, skip irrelevant external application questions after verification. | 118.15 | done v3.17.NEXT |
| 26.5 | | If the customer uses Microsoft 365, show relevant Microsoft 365 security questions. | 118.15 | done v3.17.NEXT |
| 26.6 | | If remote access exists, request the access methods, authorized users, safeguards and MFA enforcement. | 118.15 | done v3.17.NEXT — wizard remote section with the method inventory (users, safeguards, MFA) from 118.9; "no" files a category not-applicable request |
| 26.7 | | If a customer handles regulated data, present the relevant additional assessment requirements. | 118.15 | done v3.17.NEXT |
| 26.8 | | Support: Save and resume | 118.15 | done v3.17.NEXT |
| 26.9 | | Support: Progress indicator | 118.15 | done v3.17.NEXT |
| 26.10 | | Support: Assigned sections | 118.15 | done v3.17.NEXT |
| 26.11 | | Support: Multiple technicians | 118.15 | done v3.17.NEXT |
| 26.12 | | Support: Evidence attachments | 118.15 | done v3.17.NEXT |
| 26.13 | | Support: Comments | 118.15 | done v3.17.NEXT |
| 26.14 | | Support: Unknown responses | 118.15 | done v3.17.NEXT |
| 26.15 | | Support: Not applicable with justification | 118.15 | done v3.17.NEXT |
| 26.16 | | Support: Bulk updates | 118.15 | done v3.17.NEXT |
| 26.17 | | Support: Reusable location profiles | 118.15 | done v3.17.NEXT |
| 26.18 | | Support: Reusable security standards | 118.15 | done v3.17.NEXT |
| 26.19 | | Support: Customer questionnaires | 118.15 | done v3.17.NEXT |
| 26.20 | | Support: Customer portal responses | 118.15 | done v3.17.NEXT |
| 26.21 | | Support: Technician verification | 118.15 | done v3.17.NEXT |
| 26.22 | | Support: Review and approval | 118.15 | done v3.17.NEXT |
| 26.23 | | Support: Assessment expiration | 118.15 | done v3.17.NEXT |
| 26.24 | | Customer-provided answers should remain identified as self-reported until appropriately verified. | 118.15 | done v3.17.NEXT |
| 26.25 | | Allow technicians to complete the assessment incrementally during onboarding and normal support work. | 118.15 | done v3.17.NEXT |

## 27. Settings And Permissions

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 27.1 | | All major features must be independently configurable. | 118.2 | done v3.17.NEXT |
| 27.2 | | Add administrative settings for: Threat assessment module | 118.2 | done v3.17.NEXT |
| 27.3 | | Add administrative settings for: Customer risk dashboard | 118.2 | done v3.17.NEXT |
| 27.4 | | Add administrative settings for: MSP risk dashboard | 118.2 | done v3.17.NEXT |
| 27.5 | | Add administrative settings for: Assessment wizard | 118.2 | done v3.17.NEXT |
| 27.6 | | Add administrative settings for: External exposure inventory | 118.2 | done v3.17.NEXT |
| 27.7 | | Add administrative settings for: Threat intelligence | 118.2 | done v3.17.NEXT |
| 27.8 | | Add administrative settings for: Automated scoring | 118.2 | done v3.17.NEXT |
| 27.9 | | Add administrative settings for: Historical snapshots | 118.2 | done v3.17.NEXT |
| 27.10 | | Add administrative settings for: Customer questionnaires | 118.2 | done v3.17.NEXT |
| 27.11 | | Add administrative settings for: Customer-facing risk visibility | 118.2 | done v3.17.NEXT |
| 27.12 | | Add administrative settings for: Customer reports | 118.2 | done v3.17.NEXT |
| 27.13 | | Add administrative settings for: Technical reports | 118.2 | done v3.17.NEXT |
| 27.14 | | Add administrative settings for: AI assistance | 118.2 | done v3.17.NEXT |
| 27.15 | | Add administrative settings for: Automated findings | 118.2 | done v3.17.NEXT |
| 27.16 | | Add administrative settings for: Automated ticket creation | 118.2 | done v3.17.NEXT |
| 27.17 | | Add administrative settings for: Remediation planning | 118.2 | done v3.17.NEXT |
| 27.18 | | Add administrative settings for: Cost recommendations | 118.2 | done v3.17.NEXT |
| 27.19 | | Add administrative settings for: Risk acceptance | 118.2 | done v3.17.NEXT |
| 27.20 | | Add administrative settings for: Electronic acknowledgement | 118.2 | done v3.17.NEXT |
| 27.21 | | Add administrative settings for: Scheduled assessments | 118.2 | done v3.17.NEXT |
| 27.22 | | Add administrative settings for: Notification rules | 118.2 | done v3.17.NEXT |
| 27.23 | | Add administrative settings for: Integration adapters | 118.2 | done v3.17.NEXT |
| 27.24 | | Provide granular permissions for: View risk scores | 118.2 | done v3.17.NEXT |
| 27.25 | | Provide granular permissions for: View assessment details | 118.2 | done v3.17.NEXT |
| 27.26 | | Provide granular permissions for: View sensitive infrastructure | 118.2 | done v3.17.NEXT |
| 27.27 | | Provide granular permissions for: Create assessments | 118.2 | done v3.17.NEXT |
| 27.28 | | Provide granular permissions for: Edit assessments | 118.2 | done v3.17.NEXT |
| 27.29 | | Provide granular permissions for: Verify controls | 118.2 | done v3.17.NEXT |
| 27.30 | | Provide granular permissions for: Manage evidence | 118.2 | done v3.17.NEXT |
| 27.31 | | Provide granular permissions for: Manage findings | 118.2 | done v3.17.NEXT |
| 27.32 | | Provide granular permissions for: Resolve findings | 118.2 | done v3.17.NEXT |
| 27.33 | | Provide granular permissions for: Approve exceptions | 118.2 | done v3.17.NEXT |
| 27.34 | | Provide granular permissions for: Accept risk | 118.2 | done v3.17.NEXT |
| 27.35 | | Provide granular permissions for: Manage scoring | 118.2 | done v3.17.NEXT |
| 27.36 | | Provide granular permissions for: Manage templates | 118.2 | done v3.17.NEXT |
| 27.37 | | Provide granular permissions for: Manage integrations | 118.2 | done v3.17.NEXT |
| 27.38 | | Provide granular permissions for: View internal recommendations | 118.2 | done v3.17.NEXT |
| 27.39 | | Provide granular permissions for: View costs | 118.2 | done v3.17.NEXT |
| 27.40 | | Provide granular permissions for: Generate reports | 118.2 | done v3.17.NEXT |
| 27.41 | | Provide granular permissions for: Publish customer reports | 118.2 | done v3.17.NEXT |
| 27.42 | | Provide granular permissions for: View historical assessments | 118.2 | done v3.17.NEXT |
| 27.43 | | Provide granular permissions for: Manage notifications | 118.2 | done v3.17.NEXT |
| 27.44 | | Provide granular permissions for: Export data | 118.2 | done v3.17.NEXT |
| 27.45 | | Provide granular permissions for: View global dashboard | 118.2 | done v3.17.NEXT |
| 27.46 | | Enforce permissions server-side throughout UI, API, exports, reports, notifications, search and background processing. | 118.2 | partial v3.17.NEXT — access helper (threat_exposure/access.py) guards every 118.2 page and helper; API, exports, reports, search and jobs apply it as later items build them |
| 27.47 | | Follow existing tenant isolation and customer access models. | 118.2 | done v3.17.NEXT |
| 27.48 | | Disabling a module must preserve existing data. | 118.2 | done v3.17.NEXT |

## 28. Security, Performance And Architecture

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 28.1 | | Use established Clientst0r architecture and coding conventions. | 118.2 | done v3.17.NEXT |
| 28.2 | | Requirements: Strict tenant and customer isolation | 118.2 | done v3.17.NEXT |
| 28.3 | | Requirements: Secure evidence storage | 118.2 | partial v3.17.NEXT — evidence links files.Attachment (private storage) or docs.Document; the upload flow comes with 118.18/118.20 |
| 28.4 | | Requirements: Granular authorization | 118.2 | done v3.17.NEXT |
| 28.5 | | Requirements: Audit logging | 118.2 | done v3.17.NEXT |
| 28.6 | | Requirements: Input validation | 118.2 | done v3.17.NEXT |
| 28.7 | | Requirements: Secure file handling | 118.2 | partial v3.17.NEXT — no new file fields; uploads go through files.Attachment when the evidence UI is built |
| 28.8 | | Requirements: Protection against unauthorized object access | 118.2 | done v3.17.NEXT |
| 28.9 | | Requirements: Secure report generation | 118.2 | planned |
| 28.10 | | Requirements: Credential redaction | 118.2 | partial v3.17.NEXT — raw observation payloads are documented as stored redacted; the adapters that write them are 118.24 |
| 28.11 | | Requirements: Safe handling of integration data | 118.2 | planned |
| 28.12 | | Requirements: Secure background jobs | 118.2 | partial v3.17.NEXT — the maintenance command does nothing while the module is off; scheduled jobs come with 118.18/118.22/118.24 |
| 28.13 | | Requirements: Transactional updates | 118.2 | done v3.17.NEXT |
| 28.14 | | Requirements: Idempotent synchronization | 118.2 | planned |
| 28.15 | | Requirements: Database indexing | 118.2 | done v3.17.NEXT |
| 28.16 | | Requirements: Efficient aggregation | 118.2 | planned |
| 28.17 | | Requirements: Pagination | 118.2 | planned |
| 28.18 | | Requirements: Caching where appropriate | 118.2 | planned |
| 28.19 | | Requirements: Incremental recalculation | 118.2 | planned |
| 28.20 | | Requirements: Avoid N+1 queries | 118.2 | planned |
| 28.21 | | Requirements: Avoid unnecessary full inventory recalculations | 118.2 | planned |
| 28.22 | | Requirements: Graceful handling of unavailable integrations | 118.2 | planned |
| 28.23 | | Requirements: Configurable evidence retention | 118.2 | partial v3.17.NEXT — retention setting stored; the pruning job is not built |
| 28.24 | | Requirements: Migration and rollback documentation | 118.2 | done v3.17.NEXT |
| 28.25 | | Existing customer screens must remain fast. | 118.2 | planned |
| 28.26 | | Do not initiate slow external integration calls during normal customer page rendering. | 118.2 | planned |
| 28.27 | | Use background processing for synchronization and expensive recalculations. | 118.2 | planned |

## 29. Testing And Quality Assurance

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 29.1 | | Implement automated tests covering: Every score boundary | 118.28 | planned |
| 29.2 | | Implement automated tests covering: Correct scoring direction | 118.28 | planned |
| 29.3 | | Implement automated tests covering: Category weighting | 118.28 | planned |
| 29.4 | | Implement automated tests covering: Critical overrides | 118.28 | planned |
| 29.5 | | Implement automated tests covering: Unknown information | 118.28 | planned |
| 29.6 | | Implement automated tests covering: Insufficient data | 118.28 | planned |
| 29.7 | | Implement automated tests covering: Not applicable controls | 118.28 | planned |
| 29.8 | | Implement automated tests covering: Compensating controls | 118.28 | planned |
| 29.9 | | Implement automated tests covering: Accepted risks | 118.28 | planned |
| 29.10 | | Implement automated tests covering: Expired exceptions | 118.28 | planned |
| 29.11 | | Implement automated tests covering: Expired evidence | 118.28 | planned |
| 29.12 | | Implement automated tests covering: Partial MFA coverage | 118.28 | planned |
| 29.13 | | Implement automated tests covering: Stale security definitions | 118.28 | planned |
| 29.14 | | Implement automated tests covering: Disconnected integrations | 118.28 | planned |
| 29.15 | | Implement automated tests covering: Duplicate findings | 118.28 | planned |
| 29.16 | | Implement automated tests covering: Reopened findings | 118.28 | planned |
| 29.17 | | Implement automated tests covering: Remediation verification | 118.28 | planned |
| 29.18 | | Implement automated tests covering: Historical snapshots | 118.28 | planned |
| 29.19 | | Implement automated tests covering: Scoring model changes | 118.28 | planned |
| 29.20 | | Implement automated tests covering: What-if calculations | 118.28 | planned |
| 29.21 | | Implement automated tests covering: Customer isolation | 118.28 | planned |
| 29.22 | | Implement automated tests covering: Permission restrictions | 118.28 | planned |
| 29.23 | | Implement automated tests covering: Customer portal visibility | 118.28 | planned |
| 29.24 | | Implement automated tests covering: Report redaction | 118.28 | planned |
| 29.25 | | Implement automated tests covering: PDF generation | 118.28 | planned |
| 29.26 | | Implement automated tests covering: Feature toggles | 118.28 | planned |
| 29.27 | | Implement automated tests covering: Background jobs | 118.28 | planned |
| 29.28 | | Implement automated tests covering: API authorization | 118.28 | planned |
| 29.29 | | Implement automated tests covering: Database migrations | 118.28 | planned |
| 29.30 | | Implement automated tests covering: Dashboard performance | 118.28 | planned |
| 29.31 | | 1. A customer with no completed assessment must not show | 118.28 | planned |
| 29.32 | | zero risk. | 118.28 | planned |
| 29.33 | | 2. A customer with one critically exposed server and 500 | 118.28 | planned |
| 29.34 | | healthy workstations must retain appropriate critical risk. | 118.28 | planned |
| 29.35 | | 3. Accepting a risk must not reduce its technical risk score. | 118.28 | planned |
| 29.36 | | 4. Installing EDR without verifying its operational status | 118.28 | planned |
| 29.37 | | must not provide full credit. | 118.28 | planned |
| 29.38 | | 5. Enabling MFA for only 50% of users must show partial coverage. | 118.28 | planned |
| 29.39 | | 6. An integration outage must not mark affected controls healthy. | 118.28 | planned |
| 29.40 | | 7. Resolving a ticket without verifying remediation must not | 118.28 | planned |
| 29.41 | | automatically reduce risk. | 118.28 | planned |
| 29.42 | | 8. A legitimate public website must not be penalized merely | 118.28 | planned |
| 29.43 | | because worldwide access is required. | 118.28 | planned |
| 29.44 | | 9. A score decreasing from 85 to 45 must display as improvement. | 118.28 | planned |
| 29.45 | | 10. A score increasing from 20 to 65 must display as deterioration. | 118.28 | planned |
| 29.46 | | 11. A what-if scenario must not change the actual risk score. | 118.28 | planned |
| 29.47 | | 12. A customer must never see another customer's assessment. | 118.28 | planned |
| 29.48 | | 13. An unknown patch status must never be presented as a | 118.28 | planned |
| 29.49 | | confirmed vulnerable or confirmed patched system. | 118.28 | planned |
| 29.50 | | 14. A change in scoring methodology must be distinguishable | 118.28 | planned |
| 29.51 | | from a change in actual security posture. | 118.28 | planned |
| 29.52 | | Test desktop, tablet, mobile, dark mode, light mode and PDF rendering. | 118.28 | planned |
| 29.53 | | Use realistic synthetic demonstration customers with different business types, exposure levels and assessment completeness. | 118.28 | planned |
| 29.54 | | Never use production customer information as demonstration data. | 118.28 | planned |

## 30. Documentation And Implementation

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| 30.1 | | Create and maintain a detailed implementation roadmap. | 118.1 | done v3.17.NEXT |
| 30.2 | | Phase 1 Existing architecture review, data models, permissions, feature flags, business profiles and scoring foundation. | 118.28 | planned |
| 30.3 | | Phase 2 Assessment wizard, external exposure inventory, internal network assessment and all remaining security categories. | 118.28 | planned |
| 30.4 | | Phase 3 Customer 360 dashboard, MSP dashboard, visualizations, findings and historical assessments. | 118.28 | planned |
| 30.5 | | Phase 4 Customer-facing reports, technical reports, PDF presentation and quarterly business reviews. | 118.28 | planned |
| 30.6 | | Phase 5 Remediation planner, ticketing, projects, quotes, customer decisions and risk acceptance. | 118.28 | planned |
| 30.7 | | Phase 6 Integration adapters, automated evidence collection and threat intelligence correlation. | 118.28 | planned |
| 30.8 | | Phase 7 Optional AI assistance, optimization, accessibility, testing, documentation and final UI refinement. | 118.28 | planned |
| 30.9 | | Complete each phase with appropriate testing before marking it complete. | 118.28 | planned |
| 30.10 | | Maintain a persistent checklist of all requirements and update it as implementation progresses. | 118.1 | done v3.17.NEXT |
| 30.11 | | Document: Feature architecture | 118.1 | done v3.17.NEXT |
| 30.12 | | Document: Data model | 118.1 | done v3.17.NEXT |
| 30.13 | | Document: Scoring methodology | 118.28 | planned |
| 30.14 | | Document: Category weights | 118.28 | planned |
| 30.15 | | Document: Critical overrides | 118.28 | planned |
| 30.16 | | Document: Control definitions | 118.1 | partial v3.17.NEXT — the control catalog is seeded from threat_exposure/seed_data.py and described in ARCHITECTURE.md; a per-control reference page is 118.28 |
| 30.17 | | Document: Assessment templates | 118.28 | planned |
| 30.18 | | Document: Integration capabilities | 118.28 | planned |
| 30.19 | | Document: Evidence verification | 118.28 | planned |
| 30.20 | | Document: Permissions | 118.1 | done v3.17.NEXT |
| 30.21 | | Document: Customer portal behavior | 118.28 | planned |
| 30.22 | | Document: Report generation | 118.28 | planned |
| 30.23 | | Document: Administrative configuration | 118.1 | partial v3.17.NEXT — settings page documented in ARCHITECTURE.md section 5; the admin guide comes with 118.28 |
| 30.24 | | Document: API endpoints | 118.28 | planned |
| 30.25 | | Document: Migration procedures | 118.1 | done v3.17.NEXT |
| 30.26 | | Document: Testing results | 118.28 | planned |
| 30.27 | | Document: Known limitations | 118.28 | planned |
| 30.28 | | Update the GitHub README, feature documentation, product roadmap, changelog and screenshots after functionality is implemented and verified. | 118.28 | planned |
| 30.29 | | Do not claim planned features are implemented. | 118.1 | done v3.17.NEXT |
| 30.30 | | Do not remove existing screenshots, walkthroughs, completion tracking or existing functionality. | 118.1 | done v3.17.NEXT |
| 30.31 | | Provide a final implementation summary that identifies: Completed functionality | 118.28 | planned |
| 30.32 | | Provide a final implementation summary that identifies: Modified components | 118.28 | planned |
| 30.33 | | Provide a final implementation summary that identifies: Database migrations | 118.28 | planned |
| 30.34 | | Provide a final implementation summary that identifies: New permissions | 118.28 | planned |
| 30.35 | | Provide a final implementation summary that identifies: New feature toggles | 118.28 | planned |
| 30.36 | | Provide a final implementation summary that identifies: Test results | 118.28 | planned |
| 30.37 | | Provide a final implementation summary that identifies: Screenshots | 118.28 | planned |
| 30.38 | | Provide a final implementation summary that identifies: Performance results | 118.28 | planned |
| 30.39 | | Provide a final implementation summary that identifies: Remaining work | 118.28 | planned |
| 30.40 | | Provide a final implementation summary that identifies: Known limitations | 118.28 | planned |

## Owner directions, 2026-12-11

| # | Group | Requirement | Id | Status |
|---|---|---|---|---|
| OD.1 | AI drafts the assessment | AI (OPTIONAL AI, gated by psa_ai_enabled and the module AI switch) drafts the business profile, data classifications, control states and coverage, and external-service details from existing records and onboarding answers, or a full suggested assessment in one action. | 118.26 | done v3.17.NEXT |
| OD.2 | AI drafts the assessment | The number is always computed by the deterministic engine from the answers; the engine never uses an AI-proposed number directly. | 118.3 | planned |
| OD.3 | Provenance | Every answer, control state, coverage figure and profile field carries a provenance: ai_suggested (with source records), manual, customer_self_reported, integration_observed or technician_verified, plus who confirmed it and when. | 118.2 | partial v3.17.NEXT — provenance, sources and confirmation trail on every answer model; the answer forms are 118.4-118.15 |
| OD.4 | Provenance | AI-suggested values count in the score, labelled, lower evidence confidence, keep the result provisional until confirmed and never count as verified effective. | 118.3 | planned |
| OD.5 | Provenance | A technician confirms values one at a time or in bulk; confirming changes the provenance to technician_verified and is audited. | 118.26 | done v3.17.NEXT |
| OD.6 | Hard limits | AI never invents evidence, marks a control verified, accepts a risk, closes a finding or sends anything to the customer; everything works without AI. | 118.26 | done v3.17.NEXT |
| OD.7 | Onboarding wizard | The assessment wizard runs inside customer onboarding (onboarding/ and Customer 360 setup), asks conditional questions, pre-fills from records and AI suggestions, and saves partly to finish later. | 118.15 | done v3.17.NEXT |
| OD.8 | Edit anytime | Every profile and assessment item is editable at any time from Customer 360; each edit is audited, recalculated in the background and recorded in history as a posture change. | 118.15 | partial v3.17.NEXT — every wizard value is stored in the category records, editable from the category pages, audited and recalculated; the Customer 360 entry point is 118.16 and posture-change history is 118.18 |
| OD.9 | AI score adjustment | Setting Off (default) / Suggest / Auto-apply with a per-customer override and a maximum of 0-25 points (default 10), gated by psa_ai_enabled and the module AI switch. | 118.2 | done v3.17.NEXT — install setting, per-customer override with its form on the risk overview (118.16, needs threat_manage_scoring, audited), effective-mode helper and psa_ai_enabled gate; Suggest and Auto-apply proposals (118.26) |
| OD.10 | AI score adjustment | Storage of the engine score, adjustment points, reason, cited sources, AI model and prompt version, status (proposed / accepted / rejected / auto-applied / reverted / stale), decider and time, and the final score on results and snapshots. | 118.2 | done v3.17.NEXT |
| OD.11 | AI score adjustment | Permission to approve AI score adjustments; audit of setting changes and every adjustment decision. | 118.2 | done v3.17.NEXT |
| OD.12 | AI score adjustment | Bounds enforced in the engine: maximum points, never below a triggered critical-override floor, clamped 0-100, direction unchanged. | 118.3 | planned |
| OD.13 | AI score adjustment | The AI call, Suggest / Auto-apply flow and UI; staff views show engine score, adjustment and final score, customer views the final score; "Why this score?" shows the adjustment line; a stale adjustment is dropped and requested again; switching the setting is a methodology change. | 118.26 | partial v3.17.NEXT — AI call, Suggest / Auto-apply, accept / reject / revert, stale re-request (manage.py threat_exposure_ai_adjust) and the staff AI page with engine score, adjustment and final score; the "Why this score?" adjustment line and customer views come with the score pages (118.16, 118.17) |
