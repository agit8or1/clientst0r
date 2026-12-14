"""116.17 Security and compliance profile.

One `SecurityControl` row per customer and control area. Each row keeps four
things apart, and none of them is ever folded into a single "compliant" flag:

* the **required policy** (`requirement`, `required_level`, `policy_text`,
  `requirement_source`) — what the customer, an insurer, a regulation or the
  MSP's standard asks for;
* the **documented / configured state** (`configured_state`,
  `configured_detail`, `configured_source`, `configured_at`,
  `configured_by`) — what the MSP says is in place, and where that claim
  comes from;
* the **verified compliance** (`verification_result`, `verified_at`,
  `verified_by`, `verification_evidence`, `evidence_document`,
  `verification_valid_days`) — somebody checked it, when, with what evidence;
* **unknown** — the default of every one of them. A customer without rows
  shows every area as unknown; rows are created on the first edit.

The fifth state, **observed**, is never stored here: it is read at display
time from integration records that already exist (customer360.
security_observed), with their source and time, and is "no integration data"
when there are none.

`SecurityException` records an approved deviation (reason, approver, expiry);
`SecurityAssessment` is the assessment history (append-only).
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from core.models import BaseModel, Organization
from core.utils import OrganizationManager

# (key, label, short description shown on the form)
SECURITY_AREAS = [
    ('edr_av', 'EDR / antivirus', 'Endpoint detection and response or antivirus on every endpoint and server.'),
    ('firewall', 'Firewall requirements', 'Perimeter and host firewall requirements.'),
    ('mfa', 'Multi-factor authentication', 'Which accounts and applications require MFA.'),
    ('iam', 'Identity and access management', 'Joiner / mover / leaver process, least privilege, access reviews.'),
    ('password_policy', 'Password policy', 'Length, complexity, rotation and lockout rules.'),
    ('password_manager', 'Password manager', 'Use of a password manager by staff.'),
    ('conditional_access', 'Conditional access', 'Sign-in conditions (location, device, risk).'),
    ('device_compliance', 'Device compliance', 'Device compliance policies (management, encryption, OS level).'),
    ('encryption', 'Encryption', 'Disk, data at rest and data in transit encryption.'),
    ('local_admin', 'Local admin restrictions', 'Who holds local administrator rights on endpoints.'),
    ('app_control', 'Application allow / deny lists', 'Allowed and blocked software.'),
    ('removable_media', 'USB / removable media', 'Use of USB storage and other removable media.'),
    ('dlp', 'Data loss prevention', 'Rules that stop sensitive data leaving the organization.'),
    ('email_security', 'E-mail security', 'Filtering, impersonation protection, SPF / DKIM / DMARC enforcement.'),
    ('dns_web_filtering', 'DNS / web filtering', 'DNS or web content filtering.'),
    # 116.42 network protection areas
    ('dns_security', 'Protective DNS / DNS security',
     'Known-malicious domains blocked at the resolver; devices may only use the approved resolvers '
     '(outbound DNS and DNS-over-HTTPS to other resolvers blocked).'),
    ('ip_reputation_inbound', 'IP reputation blocking (inbound)',
     'Inbound connections from known-malicious, botnet, scanner and anonymizer addresses dropped at the '
     'firewall or edge, from block lists that update automatically.'),
    ('ip_reputation_outbound', 'IP reputation blocking (outbound)',
     'Outbound connections to known command-and-control, malware and other malicious addresses blocked and '
     'logged at the firewall or proxy.'),
    ('geoip_blocking', 'Geo-IP blocking',
     'Inbound traffic, and sign-ins where supported, from countries the customer has no business with blocked.'),
    ('admin_exposure', 'Admin interface exposure',
     'Management interfaces (firewall, VPN, RDP, SSH, hypervisor, NAS, printers, cameras) not reachable from '
     'the internet; administration only over a VPN or remote access tool with MFA.'),
    ('network_segmentation', 'Network segmentation',
     'Guest, IoT and camera networks kept apart from business devices and servers.'),
    ('vulnerability_mgmt', 'Vulnerability management', 'Scanning and remediation of vulnerabilities.'),
    ('patch_mgmt', 'Patch management', 'Operating system and third-party patching.'),
    ('backup_protection', 'Backup protection',
     'Off-site and immutable or offline backup copies, separate backup credentials and regular restore tests '
     '(plans and restore tests are in the Backup & DR tab).'),
    ('awareness_training', 'Security awareness training', 'Staff training and phishing simulation.'),
    ('siem_logging', 'SIEM / logging', 'Log collection, retention and review.'),
    ('incident_response', 'Incident response', 'Incident response plan, contacts and exercises.'),
    ('remote_access', 'Remote access policy', 'VPN, remote desktop and third-party remote access rules.'),
    ('cyber_insurance', 'Cyber insurance requirements', 'Controls the cyber insurance policy requires.'),
    ('regulatory', 'Regulatory obligations', 'Regulations and frameworks the customer must meet.'),
]
AREA_CHOICES = [(k, label) for k, label, _d in SECURITY_AREAS]
AREA_LABELS = dict(AREA_CHOICES)
AREA_HELP = {k: d for k, _l, d in SECURITY_AREAS}


class SecurityControl(BaseModel):
    REQ_UNKNOWN = 'unknown'
    REQ_REQUIRED = 'required'
    REQ_RECOMMENDED = 'recommended'
    REQ_NOT_REQUIRED = 'not_required'
    REQUIREMENT_CHOICES = [
        (REQ_UNKNOWN, 'Unknown'),
        (REQ_REQUIRED, 'Required'),
        (REQ_RECOMMENDED, 'Recommended'),
        (REQ_NOT_REQUIRED, 'Not required'),
    ]
    REQUIREMENT_SOURCE_CHOICES = [
        ('', 'Not recorded'),
        ('msp_standard', 'MSP standard'),
        ('customer_policy', 'Customer policy'),
        ('cyber_insurance', 'Cyber insurance policy'),
        ('regulation', 'Regulation / framework'),
        ('contract', 'Contract'),
        ('other', 'Other'),
    ]

    CFG_UNKNOWN = 'unknown'
    CFG_CONFIGURED = 'configured'
    CFG_PARTIAL = 'partial'
    CFG_NOT_CONFIGURED = 'not_configured'
    CFG_NOT_APPLICABLE = 'not_applicable'
    CONFIGURED_CHOICES = [
        (CFG_UNKNOWN, 'Unknown'),
        (CFG_CONFIGURED, 'Configured'),
        (CFG_PARTIAL, 'Partly configured'),
        (CFG_NOT_CONFIGURED, 'Not configured'),
        (CFG_NOT_APPLICABLE, 'Not applicable'),
    ]
    CONFIGURED_SOURCE_CHOICES = [
        ('', 'Not recorded'),
        ('msp_documentation', 'MSP documentation'),
        ('msp_configured', 'Configured by the MSP'),
        ('customer_statement', 'Customer statement'),
        ('vendor_portal', 'Vendor portal / console'),
        ('imported', 'Imported'),
        ('other', 'Other'),
    ]

    VER_UNVERIFIED = 'unverified'
    VER_COMPLIANT = 'compliant'
    VER_PARTIAL = 'partially_compliant'
    VER_NON_COMPLIANT = 'non_compliant'
    VERIFICATION_CHOICES = [
        (VER_UNVERIFIED, 'Not verified'),
        (VER_COMPLIANT, 'Verified compliant'),
        (VER_PARTIAL, 'Verified partly compliant'),
        (VER_NON_COMPLIANT, 'Verified not compliant'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_security_controls')
    area = models.CharField(max_length=30, choices=AREA_CHOICES)

    # -- required policy
    requirement = models.CharField(max_length=20, choices=REQUIREMENT_CHOICES, default=REQ_UNKNOWN)
    required_level = models.CharField(
        max_length=255, blank=True, help_text='The level asked for, e.g. "MFA for every user, phishing-resistant for admins".')
    policy_text = models.TextField(blank=True, help_text='The policy wording or a summary of it.')
    requirement_source = models.CharField(max_length=20, choices=REQUIREMENT_SOURCE_CHOICES, blank=True, default='')

    # -- documented / configured state (what the MSP says is in place)
    configured_state = models.CharField(max_length=20, choices=CONFIGURED_CHOICES, default=CFG_UNKNOWN)
    configured_detail = models.TextField(
        blank=True, help_text='What is configured: product, policy names, scope, exclusions.')
    configured_source = models.CharField(max_length=20, choices=CONFIGURED_SOURCE_CHOICES, blank=True, default='')
    configured_at = models.DateTimeField(null=True, blank=True, editable=False)
    configured_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+', editable=False)

    # -- verified compliance
    verification_result = models.CharField(max_length=20, choices=VERIFICATION_CHOICES, default=VER_UNVERIFIED)
    verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+', editable=False)
    verification_evidence = models.TextField(blank=True, help_text='What was checked and how.')
    evidence_document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='+')
    verification_valid_days = models.PositiveSmallIntegerField(
        default=365, validators=[MinValueValidator(1), MaxValueValidator(1825)],
        help_text='After this many days the verification has expired and the control reads as not verified.')

    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_security_controls'
        ordering = ['organization', 'area']
        constraints = [models.UniqueConstraint(fields=['organization', 'area'], name='c360_secctl_org_area')]

    def __str__(self):
        return f'{AREA_LABELS.get(self.area, self.area)}'

    @property
    def area_label(self):
        return AREA_LABELS.get(self.area, self.area)

    @property
    def verification_expires_at(self):
        if self.verified_at is None or self.verification_result == self.VER_UNVERIFIED:
            return None
        return self.verified_at + timezone.timedelta(days=int(self.verification_valid_days or 0))

    def verification_expired(self, now=None):
        exp = self.verification_expires_at
        return exp is not None and (now or timezone.now()) >= exp


class SecurityException(BaseModel):
    """An approved deviation from a control. Never deleted: revoking keeps the
    row (and the audit log) as history."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_security_exceptions')
    area = models.CharField(max_length=30, choices=AREA_CHOICES)
    title = models.CharField(max_length=200)
    reason = models.TextField(help_text='Why the control cannot be met.')
    scope = models.TextField(blank=True, help_text='Affected systems, users or locations.')
    compensating_controls = models.TextField(blank=True)
    approver_contact = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                         related_name='+', help_text='Customer contact who approved it')
    approver_name = models.CharField(max_length=150, blank=True,
                                     help_text='Approver, when not one of the customer contacts')
    approved_on = models.DateField()
    expires_on = models.DateField(help_text='Every exception expires; renew it with a new approval.')
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    revoke_reason = models.CharField(max_length=255, blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    EXPIRING_DAYS = 30

    class Meta:
        db_table = 'customer360_security_exceptions'
        ordering = ['-expires_on', '-pk']
        indexes = [models.Index(fields=['organization', 'area'], name='c360_secexc_org_area')]

    def __str__(self):
        return self.title

    @property
    def area_label(self):
        return AREA_LABELS.get(self.area, self.area)

    @property
    def approver(self):
        if self.approver_contact_id:
            c = self.approver_contact
            return f'{c.first_name} {c.last_name}'.strip()
        return self.approver_name

    def status(self, today=None):
        """'revoked' | 'expired' | 'expiring' | 'active'."""
        today = today or timezone.localdate()
        if self.revoked_at:
            return 'revoked'
        if self.expires_on < today:
            return 'expired'
        if (self.expires_on - today).days <= self.EXPIRING_DAYS:
            return 'expiring'
        return 'active'

    def is_active(self, today=None):
        return self.status(today) in ('active', 'expiring')


class SecurityAssessment(BaseModel):
    """One security assessment of the customer (history, append-only)."""
    KIND_CHOICES = [
        ('internal_review', 'Internal review'),
        ('third_party', 'Third-party assessment'),
        ('penetration_test', 'Penetration test'),
        ('vulnerability_scan', 'Vulnerability scan'),
        ('insurance_questionnaire', 'Insurance questionnaire'),
        ('regulatory_audit', 'Regulatory audit'),
        ('other', 'Other'),
    ]
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='c360_security_assessments')
    assessed_on = models.DateField()
    kind = models.CharField(max_length=30, choices=KIND_CHOICES, default='internal_review')
    assessor = models.CharField(max_length=200, help_text='Person or firm that carried out the assessment')
    summary = models.TextField()
    result = models.CharField(max_length=120, blank=True, help_text='Score or overall result, if any')
    document = models.ForeignKey('docs.Document', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                 help_text='The report (a document of this customer)')
    next_due = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_security_assessments'
        ordering = ['-assessed_on', '-pk']
        indexes = [models.Index(fields=['organization', 'assessed_on'], name='c360_secass_org_date')]

    def __str__(self):
        return f'{self.get_kind_display()} {self.assessed_on:%Y-%m-%d}'


# -- 116.42 suggested security checklist ---------------------------------------------------

LEVEL_REQUIRED = 'required'
LEVEL_RECOMMENDED = 'recommended'
BASELINE_LEVEL_CHOICES = [(LEVEL_REQUIRED, 'Required'), (LEVEL_RECOMMENDED, 'Recommended')]

# The MSP baseline shipped with the product: {area: (suggested, level, guidance)}. An area without a
# SecurityBaselineSuggestion row follows this; saving the area on the baseline page stores a row.
DEFAULT_BASELINE = {
    'mfa': (True, LEVEL_REQUIRED,
            'MFA on every user account, e-mail, remote access and admin portal; phishing-resistant MFA for '
            'administrators.'),
    'edr_av': (True, LEVEL_REQUIRED,
               'Centrally managed EDR on every workstation and server, with tamper protection on.'),
    'patch_mgmt': (True, LEVEL_REQUIRED,
                   'Operating system patches within 14 days (critical within 72 hours), third-party applications '
                   'patched, unsupported systems replaced.'),
    'backup_protection': (True, LEVEL_REQUIRED,
                          'Daily backups of servers and cloud data with an off-site immutable or offline copy and '
                          'separate credentials; a restore tested at least every quarter.'),
    'email_security': (True, LEVEL_REQUIRED,
                       'Inbound filtering with attachment and link scanning; SPF, DKIM and DMARC at quarantine or '
                       'reject.'),
    'dns_web_filtering': (True, LEVEL_REQUIRED,
                          'DNS or web filtering on every office network and on roaming devices; malware, phishing '
                          'and newly registered domain categories blocked.'),
    'dns_security': (True, LEVEL_RECOMMENDED,
                     'Outbound DNS only to the approved protective resolvers; other resolvers and DNS-over-HTTPS '
                     'bypass blocked at the firewall.'),
    'ip_reputation_inbound': (True, LEVEL_REQUIRED,
                              'Firewall drops inbound traffic from threat-intelligence block lists (known '
                              'attackers, botnets, scanners, Tor exit nodes); the lists update automatically.'),
    'ip_reputation_outbound': (True, LEVEL_REQUIRED,
                               'Firewall blocks and logs outbound traffic to known command-and-control and malware '
                               'addresses; the lists update automatically.'),
    'geoip_blocking': (True, LEVEL_RECOMMENDED,
                       'Inbound traffic and sign-ins from countries the customer has no business with blocked; '
                       'exceptions documented.'),
    'firewall': (True, LEVEL_REQUIRED,
                 'Managed perimeter firewall, default-deny inbound, current firmware and documented rules; host '
                 'firewall on every endpoint.'),
    'admin_exposure': (True, LEVEL_REQUIRED,
                       'No firewall, VPN, RDP, SSH, NAS or hypervisor admin interface open to the internet; admin '
                       'access only over a VPN or remote access tool with MFA.'),
    'encryption': (True, LEVEL_REQUIRED,
                   'Full-disk encryption on every laptop and workstation with the recovery keys escrowed.'),
    'local_admin': (True, LEVEL_REQUIRED,
                    'Users work without local administrator rights; admin rights only on named admin accounts.'),
    'remote_access': (True, LEVEL_RECOMMENDED,
                      'Remote access only through approved tools or a VPN with MFA; third-party access '
                      'time-limited and logged.'),
    'awareness_training': (True, LEVEL_RECOMMENDED,
                           'Security awareness training for every staff member each year and regular phishing '
                           'simulations.'),
    'password_manager': (True, LEVEL_RECOMMENDED,
                         'A business password manager for every staff member; shared passwords kept there.'),
    'vulnerability_mgmt': (True, LEVEL_RECOMMENDED,
                           'Monthly internal and external vulnerability scans; critical findings fixed within 14 '
                           'days.'),
    'conditional_access': (True, LEVEL_RECOMMENDED,
                           'Sign-ins limited by device compliance and location; legacy authentication blocked.'),
    'siem_logging': (True, LEVEL_RECOMMENDED,
                     'Firewall, identity and endpoint logs kept at least 90 days and reviewed for alerts.'),
    'incident_response': (True, LEVEL_RECOMMENDED,
                          'A written incident response plan with contacts and escalation, reviewed every year.'),
    'network_segmentation': (True, LEVEL_RECOMMENDED,
                             'Guest, IoT and camera networks on their own segments, without access to business '
                             'devices and servers.'),
}


class SecurityBaselineSuggestion(models.Model):
    """The MSP's suggestion for one control area, install-wide (one MSP per
    install). Without a row the area follows DEFAULT_BASELINE. A suggestion is
    never a customer requirement by itself: "Apply suggestions" on a customer's
    Security tab records it as an MSP-standard requirement only where that
    customer's requirement is still unknown."""
    area = models.CharField(max_length=30, choices=AREA_CHOICES, unique=True)
    suggested = models.BooleanField(default=False, help_text='Part of the suggested checklist for every customer.')
    level = models.CharField(max_length=20, choices=BASELINE_LEVEL_CHOICES, default=LEVEL_RECOMMENDED)
    guidance = models.CharField(max_length=255, blank=True,
                                help_text='What the MSP suggests, in one or two sentences. Becomes the required '
                                          'level of a control the suggestion is applied to.')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'customer360_security_baseline'
        ordering = ['area']

    def __str__(self):
        return AREA_LABELS.get(self.area, self.area)

    @property
    def area_label(self):
        return AREA_LABELS.get(self.area, self.area)
