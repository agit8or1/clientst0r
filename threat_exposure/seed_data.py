"""Built-in control catalog, industry templates and critical overrides
(118.2 seed, migration 0002).

Built from the bullet lists of the specification (docs/threat_exposure/
REQUIREMENTS.md sections 5-14). Keys are stable: later changes add rows or a
new migration, never rename a key. `seed(apps)` is idempotent and never
overwrites a row an administrator changed (it only creates missing rows).

Option letters per control (third tuple item, optional):
  w<n>   weight 1-10 (default 1; 3 = key control, 5 = critical-override control)
  cov    measured as covered / total
  lad    assessed on the protection-state ladder
  area:<k>   customer360.SecurityControl area read as an observation
  ovr:<k>    critical override rule it can trigger
  scope:<k>  default scope kind
  if:<fact>  applicability fact (may repeat)
"""
from __future__ import annotations

import re

from . import vocab

MODEL_VERSION = '1'

# category -> (group, [ (title, options) ... ]), groups in spec order.
CATALOG = {
    'external_exposure': [
        ('Exposure justification', [
            ('Public exposure justified and approved', 'w3 scope:service'),
            ('Private access alternative considered', 'scope:service'),
            ('Business justification reviewed', 'scope:service'),
            ('Firewall and NAT rules reviewed', 'scope:service'),
        ]),
        ('Access restrictions', [
            ('Source IP restrictions', 'w2 scope:service'),
            ('Geographic restrictions', 'w2 scope:service'),
            ('Geographic allowlisting', 'scope:service'),
            ('Inbound IP reputation blocking', 'w2 scope:service'),
            ('Outbound IP reputation blocking', 'w2 scope:service'),
            ('Threat intelligence feeds current', 'scope:service'),
            ('Rate limiting', 'scope:service'),
            ('Device trust', 'scope:service'),
            ('Conditional access', 'scope:service'),
        ]),
        ('Application protection', [
            ('Web application firewall', 'w2 scope:service'),
            ('Intrusion detection (IDS)', 'scope:service'),
            ('Intrusion prevention (IPS)', 'scope:service'),
            ('Reverse proxy', 'scope:service'),
            ('DDoS protection', 'scope:service'),
            ('TLS configuration', 'scope:service'),
            ('Certificate validity', 'scope:service'),
            ('Application security review', 'scope:service'),
        ]),
        ('Authentication', [
            ('Authentication required', 'w5 scope:service ovr:unauthenticated_public_admin'),
            ('MFA enforced', 'w3 scope:service'),
            ('Account lockout policy', 'scope:service'),
            ('Service account security', 'scope:service'),
            ('Least privilege', 'scope:service'),
        ]),
        ('Patching and support', [
            ('Current security patches', 'w3 scope:service'),
            ('Supported software and operating system', 'w3 scope:service ovr:unsupported_internet_server'),
            ('No applicable known exploited vulnerability', 'w5 scope:service ovr:kev_internet_facing'),
        ]),
        ('Isolation and operations', [
            ('Network isolation / DMZ placement', 'w2 scope:service'),
            ('Endpoint protection on the host', 'scope:service lad'),
            ('Central logging', 'scope:service'),
            ('Security alerting', 'scope:service'),
            ('Incident response ownership', 'scope:service'),
            ('Backup coverage', 'scope:service'),
            ('Restore verification', 'scope:service'),
            ('Public remote desktop restricted', 'w5 scope:service ovr:public_rdp_without_mfa'),
        ]),
    ],
    'internal_network': [
        ('Internet and content filtering', [
            ('DNS filtering', 'w2 scope:location area:dns_web_filtering'),
            ('Website category filtering', 'scope:location'),
            ('Website content filtering', 'scope:location'),
            ('Domain reputation filtering', 'scope:location'),
            ('URL reputation filtering', 'scope:location'),
            ('IP reputation filtering', 'scope:location'),
            ('Inbound malicious IP blocking', 'w2 scope:location'),
            ('Outbound malicious IP blocking', 'w2 scope:location'),
            ('Newly registered domain filtering', 'scope:location'),
            ('Known malicious domain filtering', 'scope:location'),
            ('Phishing protection', 'scope:location'),
            ('Malware download protection', 'scope:location'),
            ('Application filtering', 'scope:location'),
            ('File type restrictions', 'scope:location'),
            ('Proxy and anonymizer restrictions', 'scope:location'),
            ('Unauthorized VPN restrictions', 'scope:location'),
            ('Encrypted traffic inspection coverage', 'scope:location'),
            ('Safe search enforcement', 'scope:location'),
            ('Off-network laptop protection', 'w2 scope:remote_workers if:has_remote_workers'),
            ('Filtering exceptions documented', 'scope:location'),
            ('Filtering policy ownership', 'scope:location'),
            ('Filtering policy reviewed', 'scope:location'),
            ('Threat intelligence feed freshness', 'scope:location'),
        ]),
        ('Network infrastructure', [
            ('Firewall firmware current', 'w2 scope:location area:firewall'),
            ('Firewall firmware supported', 'w2 scope:location'),
            ('Security subscription active', 'scope:location'),
            ('Threat intelligence feeds on the firewall', 'scope:location'),
            ('IDS / IPS configured and healthy', 'scope:location'),
            ('Default inbound policy deny', 'w3 scope:location'),
            ('Default outbound policy restricted', 'scope:location'),
            ('Firewall rules reviewed', 'scope:location'),
            ('Firewall logging', 'scope:location'),
            ('Centralized management', 'scope:location'),
            ('Configuration backups', 'scope:location'),
            ('Configuration change monitoring', 'scope:location'),
            ('High availability', 'scope:location'),
            ('Internet redundancy', 'scope:location'),
        ]),
        ('Network segmentation', [
            ('Server isolation', 'w2 scope:location if:has_servers'),
            ('Workstation isolation', 'scope:location'),
            ('Guest network isolation', 'w2 scope:location'),
            ('IoT isolation', 'scope:location'),
            ('Camera isolation', 'scope:location'),
            ('Voice network isolation', 'scope:location'),
            ('Management network isolation', 'w2 scope:location'),
            ('Backup network isolation', 'scope:location'),
            ('Inter-VLAN restrictions', 'scope:location'),
            ('East-west traffic monitoring', 'scope:location'),
            ('Network access control', 'scope:location'),
            ('802.1X', 'scope:location'),
            ('Wireless encryption', 'w2 scope:location if:has_wireless'),
            ('Guest wireless configuration', 'scope:location if:has_wireless'),
            ('Rogue device detection', 'scope:location'),
            ('Unmanaged devices controlled', 'scope:location'),
            ('Administrative access restrictions', 'w2 scope:location'),
            ('Unused network ports managed', 'scope:location'),
        ]),
    ],
    'identity': [
        ('Multi-factor authentication', [
            ('MFA availability', 'cov area:mfa'),
            ('MFA enrollment', 'w2 cov area:mfa'),
            ('MFA enforcement', 'w3 cov area:mfa'),
            ('Administrative MFA enforcement', 'w5 cov scope:population ovr:privileged_cloud_without_mfa'),
            ('MFA exceptions documented', ''),
            ('MFA method strength', ''),
            ('Phishing-resistant authentication', 'w2 cov'),
            ('Passkeys', 'cov'),
            ('Hardware security keys', 'cov'),
            ('VPN MFA', 'w2 cov if:has_remote_access'),
            ('Third-party application MFA', 'cov'),
        ]),
        ('Access policy', [
            ('Conditional access', 'w2 area:conditional_access'),
            ('Device compliance required', 'cov area:device_compliance'),
            ('Geographic access policies', ''),
            ('Sign-in risk policies', ''),
            ('Password policy', 'area:password_policy'),
            ('Password manager adoption', 'cov area:password_manager'),
            ('Single sign-on', ''),
            ('Legacy authentication blocked', 'w2'),
            ('Session controls', ''),
        ]),
        ('Accounts', [
            ('Shared accounts controlled', ''),
            ('Dormant accounts removed', ''),
            ('Former employee accounts removed', 'w2'),
            ('Guest accounts reviewed', ''),
            ('External identities reviewed', ''),
            ('Service accounts secured', ''),
            ('Privileged accounts inventoried', 'w2'),
            ('Separate administrator accounts', 'w2'),
            ('Local administrator permissions restricted', 'area:local_admin'),
            ('Privileged access management', ''),
            ('Temporary elevation', ''),
            ('Emergency access accounts', ''),
            ('Administrative workstations', ''),
            ('Account monitoring', ''),
            ('External application permissions reviewed', ''),
        ]),
        ('Lifecycle', [
            ('Employee onboarding process', 'area:iam'),
            ('Employee offboarding process', 'w2 area:iam'),
            ('Periodic access reviews', ''),
        ]),
    ],
    'endpoint': [
        ('Protection', [
            ('EDR coverage', 'w3 cov lad area:edr_av'),
            ('Antivirus coverage', 'w2 cov lad area:edr_av'),
            ('Security agent operational', 'w3 cov lad'),
            ('Agent communication current', 'cov'),
            ('Security intelligence up to date', 'w2 cov'),
            ('Security engine up to date', 'cov'),
            ('No active security detections', 'w3'),
            ('No unresolved security incidents', 'w5 ovr:active_compromise'),
            ('Alert delivery validated', ''),
        ]),
        ('Patching', [
            ('Operating system security updates', 'w3 cov area:patch_mgmt'),
            ('Third-party application updates', 'w2 cov'),
            ('No failed updates', 'cov'),
            ('No stalled updates', 'cov'),
            ('Pending reboots handled', 'cov'),
            ('Patch policy compliance', 'cov'),
            ('No unsupported operating systems', 'w3 cov'),
            ('No unsupported applications', 'cov'),
            ('No applicable known exploited vulnerabilities', 'w3 area:vulnerability_mgmt'),
        ]),
        ('Hardening', [
            ('Disk encryption', 'w2 cov area:encryption'),
            ('Secure Boot', 'cov'),
            ('TPM', 'cov'),
            ('Local firewall', 'cov'),
            ('Application control', 'area:app_control'),
            ('Browser policies', ''),
            ('Browser extensions controlled', ''),
            ('USB restrictions', 'area:removable_media'),
            ('Removable storage exceptions documented', ''),
            ('Local administrator access restricted', 'w2 area:local_admin'),
            ('Unauthorized software controlled', ''),
            ('Unauthorized remote support tools absent', 'w2'),
            ('Server hardening', 'if:has_servers'),
            ('Security policy enforcement', ''),
        ]),
        ('Management', [
            ('Device management enrollment', 'cov'),
            ('Device compliance', 'cov area:device_compliance'),
            ('Configuration baseline', ''),
            ('Configuration drift monitored', ''),
            ('No missing or unmanaged devices', 'w2'),
        ]),
    ],
    'remote_access': [
        ('Inventory', [
            ('Remote access methods inventoried', 'w2 if:has_remote_access area:remote_access'),
            ('No unauthorized remote access applications', 'w3'),
            ('No redundant or abandoned remote access', ''),
            ('Approved remote access software list', ''),
        ]),
        ('Safeguards', [
            ('No public Remote Desktop without MFA', 'w5 ovr:public_rdp_without_mfa'),
            ('Remote access MFA enforced', 'w3 cov if:has_remote_access'),
            ('Device trust for remote access', 'if:has_remote_access'),
            ('Geographic restrictions on remote access', 'if:has_remote_access'),
            ('Source restrictions on remote access', 'if:has_remote_access'),
            ('Time restrictions on remote access', ''),
            ('Approval requirements', ''),
            ('Session logging', 'w2'),
            ('Session recording', ''),
            ('Access expiration', ''),
            ('Access reviewed', 'w2'),
            ('Responsible owner assigned', ''),
        ]),
        ('Third parties', [
            ('Vendor remote access controlled', 'w2 if:has_vendors'),
            ('Unattended remote access controlled', ''),
            ('Personal device access controlled', ''),
            ('Cloud administrative access controlled', 'w2'),
        ]),
    ],
    'email': [
        ('Domain protection', [
            ('SPF', 'w2 if:has_email area:email_security'),
            ('DKIM', 'w2 if:has_email'),
            ('DMARC', 'w2 if:has_email'),
            ('DMARC enforcement', 'w3 if:has_email'),
            ('Domain spoofing protection', 'if:has_email'),
            ('Impersonation protection', 'if:has_email'),
        ]),
        ('Filtering', [
            ('Anti-phishing', 'w2 if:has_email'),
            ('Anti-malware', 'w2 if:has_email'),
            ('Attachment protection', 'if:has_email'),
            ('Link protection', 'if:has_email'),
            ('External sender identification', 'if:has_email'),
        ]),
        ('Mailbox security', [
            ('External forwarding restricted', 'w2 if:has_email'),
            ('Suspicious mailbox rules monitored', 'if:has_email'),
            ('Mailbox auditing', 'if:has_email'),
            ('Administrative permissions reviewed', 'if:has_email'),
            ('Shared mailbox access reviewed', 'if:has_email'),
            ('Legacy protocols disabled', 'w2 if:has_email'),
            ('OAuth application permissions reviewed', 'if:has_email'),
            ('Compromised account monitoring', 'if:has_email'),
        ]),
        ('Retention and procedures', [
            ('Email encryption', 'if:has_email'),
            ('Email retention', 'if:has_email'),
            ('Email backup', 'w2 if:has_email'),
            ('Business email compromise procedures', 'if:has_email'),
            ('Payment change verification procedures', 'w2 if:has_email'),
        ]),
    ],
    'cloud_saas': [
        ('Tenants', [
            ('Microsoft 365 security configuration', 'w2 if:uses_m365'),
            ('Google Workspace security configuration', 'w2 if:uses_google_workspace'),
            ('Cloud infrastructure configuration reviewed', 'if:uses_cloud'),
            ('Administrative roles reviewed', 'w2 if:uses_cloud'),
            ('Privileged cloud accounts with MFA', 'w5 cov if:uses_cloud ovr:privileged_cloud_without_mfa'),
            ('Cloud audit logging', 'if:uses_cloud'),
            ('Cloud security alerts', 'if:uses_cloud'),
            ('Cloud backup', 'w2 if:uses_cloud'),
        ]),
        ('Applications', [
            ('SaaS application inventory', 'if:uses_cloud'),
            ('Unsanctioned applications controlled', ''),
            ('Shadow IT monitored', ''),
            ('Application permissions reviewed', 'if:uses_cloud'),
            ('OAuth grants reviewed', 'if:uses_cloud'),
            ('Single sign-on for SaaS', 'if:uses_cloud'),
            ('Conditional access for SaaS', 'if:uses_cloud'),
            ('Managed device requirements', 'if:uses_cloud'),
        ]),
        ('Sharing', [
            ('External sharing controlled', 'w2 if:uses_cloud'),
            ('Anonymous sharing links restricted', 'w2 if:uses_cloud'),
            ('Guest accounts reviewed (cloud)', 'if:uses_cloud'),
        ]),
    ],
    'data_protection': [
        ('Data governance', [
            ('Data classification documented', 'w2'),
            ('Sensitive data locations known', 'w2'),
            ('Data residency', ''),
            ('Data retention', ''),
            ('Data access reviews', ''),
            ('Generative AI data handling policy', ''),
        ]),
        ('Data controls', [
            ('DLP coverage', 'area:dlp'),
            ('Encryption at rest', 'w2 area:encryption'),
            ('Encryption in transit', 'w2'),
            ('USB controls', 'area:removable_media'),
            ('Personal cloud storage restricted', ''),
            ('Personal email restricted', ''),
            ('Secure file sharing', ''),
            ('Secure disposal', ''),
        ]),
    ],
    'backup': [
        ('Backups', [
            ('Backup product and ownership documented', 'scope:service'),
            ('Backup frequency meets requirement', 'w2'),
            ('Recent successful backup', 'w3 cov'),
            ('No failed backups', 'w2 cov'),
            ('Backup monitoring', 'w2'),
            ('Backup alert delivery', ''),
            ('Retention meets requirement', ''),
            ('Backup encryption', ''),
            ('Immutable backups', 'w3'),
            ('Offline backups', 'w2'),
            ('Offsite backups', 'w2'),
            ('Geographic separation', ''),
            ('Separate backup credentials', 'w2'),
            ('Backup administrative MFA', 'w2'),
            ('Backup network isolation', ''),
            ('Critical application coverage', 'w3 cov'),
            ('Microsoft 365 backups', 'w2 if:uses_m365'),
            ('SaaS backups', 'if:uses_cloud'),
            ('Firewall configuration backups', ''),
            ('Network device backups', ''),
        ]),
        ('Recovery', [
            ('Recoverable backups for critical systems', 'w5 ovr:no_recoverable_backups_critical'),
            ('Recovery point objective defined', ''),
            ('Recovery time objective defined', ''),
            ('Restore tested recently', 'w3'),
            ('Restore test succeeded', 'w3'),
            ('Full disaster recovery test', 'w2'),
            ('Documented recovery procedures', 'w2'),
            ('Recovery dependencies documented', ''),
        ]),
    ],
    'monitoring': [
        ('Monitoring', [
            ('Centralized logging', 'w2 area:siem_logging'),
            ('SIEM', ''),
            ('SOC', ''),
            ('MDR', ''),
            ('EDR monitoring', 'w2'),
            ('RMM monitoring', ''),
            ('Firewall monitoring', ''),
            ('Cloud monitoring', 'if:uses_cloud'),
            ('Backup monitoring (response)', ''),
            ('Log retention', ''),
            ('Log integrity', ''),
            ('No monitoring failures', 'w2'),
        ]),
        ('Alerting', [
            ('Security alert routing', 'w2'),
            ('Alert acknowledgement', ''),
            ('Emergency escalation', ''),
            ('After-hours coverage', 'w2'),
            ('On-call contacts', ''),
            ('Ticket creation from alerts', ''),
            ('Alert delivery testing', ''),
        ]),
        ('Incident response', [
            ('Incident response procedures', 'w2 area:incident_response'),
            ('Incident response ownership', ''),
            ('Incident response exercises', ''),
            ('Evidence preservation procedures', ''),
            ('Customer notification procedures', ''),
            ('Cyber insurance notification procedures', ''),
            ('Recovery procedures (incident)', ''),
            ('Post-incident reviews', ''),
        ]),
    ],
    'physical': [
        ('Physical security', [
            ('Server room access', 'w2 scope:location if:has_server_room'),
            ('Network closet access', 'scope:location if:has_server_room'),
            ('Door access control', 'scope:location if:has_locations'),
            ('Surveillance', 'scope:location if:has_locations'),
            ('Visitor management', 'scope:location if:has_locations'),
            ('Equipment security', 'scope:location if:has_locations'),
            ('Environmental monitoring', 'scope:location if:has_server_room'),
            ('UPS', 'scope:location if:has_locations'),
            ('Generator', 'scope:location if:has_server_room'),
            ('Fire protection', 'scope:location if:has_locations'),
            ('Equipment disposal', ''),
        ]),
    ],
    'third_party': [
        ('Third-party risk', [
            ('Vendor inventory', 'w2'),
            ('Vendor application access reviewed', 'if:has_vendors'),
            ('Vendor administrative access controlled', 'w2 if:has_vendors'),
            ('Vendor MFA', 'w2 if:has_vendors'),
            ('Vendor remote access reviewed', 'if:has_vendors'),
            ('Vendor security assessments', 'if:has_vendors'),
            ('Contractual responsibilities', 'if:has_vendors'),
            ('Data processing responsibilities', 'if:has_vendors'),
            ('Vendor incident notification', 'if:has_vendors'),
            ('Vendor access expiration', 'if:has_vendors'),
            ('Vendor offboarding', 'if:has_vendors'),
            ('Vendor dependencies documented', 'if:has_vendors'),
            ('Single points of failure identified', ''),
        ]),
    ],
    'human': [
        ('Human risk', [
            ('Security awareness training', 'w2 area:awareness_training'),
            ('Training completion', 'cov'),
            ('Phishing simulations', ''),
            ('Incident reporting', ''),
            ('Password practices', ''),
            ('Social engineering awareness', ''),
            ('Employee policies', ''),
            ('Acceptable use policy', ''),
            ('Personal device policy', ''),
            ('Remote work policy', 'if:has_remote_workers'),
            ('Onboarding and offboarding training', ''),
            ('Policy acknowledgements', 'cov'),
        ]),
    ],
    'governance': [
        ('Governance', [
            ('Cyber insurance', 'area:cyber_insurance'),
            ('Security policies', ''),
            ('Written procedures', ''),
            ('Regulatory requirements identified', 'area:regulatory'),
            ('Risk assessments', ''),
            ('Change management', ''),
            ('Asset management', ''),
            ('Access reviews (governance)', ''),
            ('Incident response planning', ''),
            ('Business continuity planning', ''),
            ('Security review schedule', ''),
            ('Customer-approved exceptions documented', ''),
        ]),
    ],
}

# key -> (name, description, category weight overrides or {}, review days, regulatory notes,
#         control overrides {control_key: {...}})
TEMPLATES = {
    'small_business': ('Small business', 'A general starting point for small organizations.', {}, 365, '', {}),
    'professional_services': ('Professional services', 'Consultancies, agencies and other client-data '
                              'businesses.', {}, 365, '', {}),
    'legal': ('Legal', 'Law firms and legal departments handling privileged information.',
              {'external_exposure': 16, 'identity': 16, 'email': 9, 'data_protection': 5, 'monitoring': 5,
               'cloud_saas': 4, 'endpoint': 11, 'internal_network': 9, 'remote_access': 10, 'backup': 10,
               'third_party': 2, 'human': 2, 'physical': 1}, 365,
              'Professional conduct rules on client confidentiality may apply.',
              {'data-protection-data-classification-documented': {'applicability': 'required'}}),
    'healthcare': ('Healthcare', 'Practices and providers handling protected health information.',
                   {'external_exposure': 16, 'identity': 15, 'endpoint': 12, 'internal_network': 9,
                    'remote_access': 9, 'backup': 12, 'email': 7, 'monitoring': 6,
                    'cloud_saas': 4, 'data_protection': 5, 'third_party': 3, 'human': 1, 'physical': 1}, 180,
                   'Health privacy regulations (for example HIPAA in the United States) may apply.', {}),
    'financial_services': ('Financial services', 'Advisers, lenders, insurers and accountants.',
                           {'external_exposure': 17, 'identity': 17, 'endpoint': 11, 'internal_network': 9,
                            'remote_access': 9, 'backup': 10, 'email': 9, 'monitoring': 7,
                            'cloud_saas': 3, 'data_protection': 4, 'third_party': 2, 'human': 1, 'physical': 1},
                           180, 'Financial privacy and safeguarding rules may apply.', {}),
    'manufacturing': ('Manufacturing', 'Plants and production with operational technology.',
                      {'external_exposure': 16, 'identity': 13, 'endpoint': 12, 'internal_network': 13,
                       'remote_access': 11, 'backup': 12, 'email': 6, 'monitoring': 6,
                       'cloud_saas': 3, 'data_protection': 2, 'third_party': 3, 'human': 2, 'physical': 1}, 365,
                      '', {}),
    'retail': ('Retail', 'Stores and online shops taking card payments.', {}, 365,
               'Payment card industry requirements may apply when cards are processed.', {}),
    'education': ('Education', 'Schools and training providers.', {}, 365,
                  'Student record privacy rules may apply.', {}),
    'government': ('Government', 'Public-sector bodies.', {}, 180,
                   'Government security frameworks may apply.', {}),
    'nonprofit': ('Nonprofit', 'Charities and associations.', {}, 365, '', {}),
    'technology_provider': ('Technology providers', 'Software and technology companies.', {}, 365, '', {}),
    'msp': ('MSPs', 'Managed service providers with privileged access to their customers.',
            {'external_exposure': 16, 'identity': 18, 'endpoint': 11, 'internal_network': 8, 'remote_access': 13,
             'backup': 10, 'email': 6, 'monitoring': 7, 'cloud_saas': 4, 'data_protection': 2,
             'third_party': 3, 'human': 1, 'physical': 1}, 180, '', {}),
    'custom': ('Custom', 'A blank template to tailor.', {}, 365, '', {}),
}


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60]


def control_rows():
    """[(key, field dict)] for every built-in control, in catalog order."""
    rows = []
    order = 0
    for category, groups in CATALOG.items():
        for group, controls in groups:
            for title, opts in controls:
                order += 10
                fields = {'category': category, 'group': group, 'title': title, 'weight': 1,
                          'measures_coverage': False, 'uses_protection_ladder': False, 'customer360_area': '',
                          'critical_override': '', 'default_scope': 'customer', 'applies_when': [],
                          'model_version': MODEL_VERSION, 'sort_order': order}
                for opt in opts.split():
                    if opt.startswith('w'):
                        fields['weight'] = int(opt[1:])
                    elif opt == 'cov':
                        fields['measures_coverage'] = True
                    elif opt == 'lad':
                        fields['uses_protection_ladder'] = True
                    elif opt.startswith('area:'):
                        fields['customer360_area'] = opt[5:]
                    elif opt.startswith('ovr:'):
                        fields['critical_override'] = opt[4:]
                    elif opt.startswith('scope:'):
                        fields['default_scope'] = opt[6:]
                    elif opt.startswith('if:'):
                        fields['applies_when'].append(opt[3:])
                    else:  # pragma: no cover - a typo in the table above
                        raise ValueError(f'{title}: unknown option {opt}')
                rows.append((f'{slug(category)}-{slug(title)}', fields))
    return rows


def seed(apps):
    """Create every missing built-in row. Never changes an existing row."""
    ControlDefinition = apps.get_model('threat_exposure', 'ControlDefinition')
    IndustryTemplate = apps.get_model('threat_exposure', 'IndustryTemplate')
    CriticalOverrideRule = apps.get_model('threat_exposure', 'CriticalOverrideRule')
    ScoringConfig = apps.get_model('threat_exposure', 'ScoringConfig')
    ThreatExposureSettings = apps.get_model('threat_exposure', 'ThreatExposureSettings')

    for key, fields in control_rows():
        ControlDefinition.objects.get_or_create(key=key, defaults=dict(fields, is_builtin=True))
    for order, (key, label) in enumerate(vocab.INDUSTRY_TEMPLATES):
        name, desc, weights, review, notes, overrides = TEMPLATES[key]
        IndustryTemplate.objects.get_or_create(key=key, defaults={
            'name': name, 'description': desc, 'category_weights': dict(weights),
            'review_interval_days': review, 'regulatory_notes': notes, 'control_overrides': dict(overrides),
            'is_builtin': True, 'sort_order': order * 10})
    for key, condition, floor, remediation, suppressed in vocab.DEFAULT_CRITICAL_OVERRIDES:
        CriticalOverrideRule.objects.get_or_create(key=key, defaults={
            'condition': condition, 'floor': floor, 'remediation': remediation,
            'suppressed_by_compensating': suppressed, 'is_builtin': True})
    ScoringConfig.objects.get_or_create(pk=1, defaults={
        'category_weights': dict(vocab.DEFAULT_CATEGORY_WEIGHTS),
        'band_thresholds': dict(vocab.DEFAULT_BAND_THRESHOLDS)})
    ThreatExposureSettings.objects.get_or_create(pk=1)
