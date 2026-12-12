"""The wizard's sections and their conditions (section 26).

A section is a group of questions. Control sections ask the customer-wide
controls of their categories (location-scope controls are answered per
location on the area pages or through a location profile). Conditions come
from the applicability facts (``inputs.profile_facts``), read from existing
records:

* external services: asked when services exist; with none on record the
  technician confirms "none", and the section is skipped after that
  confirmation;
* Microsoft 365: only when a tenant is linked or documented (``uses_m365``);
* remote access: when remote access exists (an external remote access
  service or a documented remote access method); when unknown, a gating
  question asks first, and "no" files a category not-applicable request
  through ``threat_exposure.applicability`` (justification and approval);
* regulated data: only when a regulated data class is present;
* e-mail and cloud: hidden when the facts say the customer has none.

An unknown fact never hides a scored control from the engine; it only
changes what the wizard asks first.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field

from .. import vocab

SHOW, HIDE, GATE = 'show', 'hide', 'gate'
CONTROL_SCOPES = ('customer', 'remote_workers')


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    kind: str  # profile | classification | external | controls
    summary: str
    categories: tuple = ()
    only_fact: str = ''       # control filter: applies_when must contain this fact
    exclude_fact: str = ''    # control filter: applies_when must not contain this fact
    customer_askable: bool = True
    edit_url: str = ''        # the "edit any time" page (url name taking org_id, area pages take area)
    edit_area: str = ''


SECTIONS = OrderedDict((s.key, s) for s in (
    Section('profile', 'Business profile', 'profile',
            'How the business runs and what downtime costs it. Industry, business type and employee count are read '
            'from the Customer 360 profile.', edit_url='threat_exposure:profile_edit'),
    Section('data', 'Data classification', 'classification',
            'Which kinds of information the customer holds. Regulated classes add requirements later in the wizard.',
            edit_url='threat_exposure:profile'),
    Section('external', 'Internet-facing applications', 'external',
            'Applications and services reachable from the internet. Skipped once you confirm there are none.',
            customer_askable=False, edit_url='threat_exposure:exposure_list'),
    Section('identity', 'Identity and authentication', 'controls', 'Multi-factor authentication, access policy and '
            'account lifecycle.', ('identity',), edit_url='threat_exposure:area', edit_area='identity'),
    Section('endpoint', 'Endpoints and servers', 'controls', 'Protection, patching, hardening and management.',
            ('endpoint',), edit_url='threat_exposure:area', edit_area='endpoint'),
    Section('network', 'Internal network', 'controls', 'Content filtering, network infrastructure and segmentation.',
            ('internal_network',), edit_url='threat_exposure:network_matrix'),
    Section('email', 'Email security', 'controls', 'Domain protection, filtering, mailbox security and procedures.',
            ('email',), edit_url='threat_exposure:area', edit_area='email'),
    Section('m365', 'Microsoft 365', 'controls', 'Asked because the customer uses Microsoft 365.',
            ('cloud_saas', 'backup'), only_fact='uses_m365', edit_url='threat_exposure:area', edit_area='cloud'),
    Section('cloud', 'Cloud and SaaS', 'controls', 'Tenants, SaaS applications and sharing.', ('cloud_saas',),
            exclude_fact='uses_m365', edit_url='threat_exposure:area', edit_area='cloud'),
    Section('remote', 'Remote access', 'controls', 'Access methods, authorized users, safeguards and MFA '
            'enforcement.', ('remote_access',), customer_askable=False, edit_url='threat_exposure:remote_list'),
    Section('backup', 'Backup and recovery', 'controls', 'Backups, restore tests and recovery objectives.',
            ('backup',), exclude_fact='uses_m365', edit_url='threat_exposure:backup_home'),
    Section('monitoring', 'Monitoring and incident response', 'controls', 'Monitoring, alerting and incident '
            'response.', ('monitoring',), edit_url='threat_exposure:monitoring_home'),
    Section('people', 'Physical, third-party and human risk', 'controls', 'Physical security, vendors and '
            'security awareness.', ('physical', 'third_party', 'human'), edit_url='threat_exposure:governance_home'),
    Section('governance', 'Governance', 'controls', 'Policies, procedures and the review schedule. Not weighted: '
            'governance decides applicability, required controls and review frequency.', ('governance',),
            edit_url='threat_exposure:governance_home'),
    Section('regulated', 'Regulated data requirements', 'controls', 'Asked because the customer holds regulated '
            'data: data governance and data controls.', ('data_protection',), edit_url='threat_exposure:area',
            edit_area='cloud'),
))
SECTION_KEYS = tuple(SECTIONS)
CUSTOMER_SECTIONS = tuple(k for k, s in SECTIONS.items() if s.customer_askable)


def get(key):
    return SECTIONS.get(key)


@dataclass
class Facts:
    """What the wizard knows about the customer when it decides what to ask."""
    facts: dict
    services: int = 0
    remote_methods: int = 0
    gates: dict = field(default_factory=dict)  # section -> gating answer ('yes' / 'no' / '')

    @property
    def remote(self):
        if self.remote_methods or self.facts.get('has_remote_access'):
            return True
        return self.facts.get('has_remote_access')


def load_facts(org, gates=None):
    from ..inputs import profile_facts
    from ..models import ExternalService, RemoteAccessMethod
    return Facts(facts=profile_facts(org),
                 services=ExternalService.objects.filter(organization=org, is_archived=False).count(),
                 remote_methods=RemoteAccessMethod.objects.filter(organization=org).count(),
                 gates=dict(gates or {}))


def condition(section, f):
    """(SHOW | HIDE | GATE, reason)."""
    facts = f.facts
    if section.key == 'm365':
        if facts.get('uses_m365'):
            return SHOW, 'Microsoft 365 is linked or documented for this customer.'
        return HIDE, 'No Microsoft 365 tenant is linked or documented.'
    if section.key == 'cloud':
        if facts.get('uses_cloud') is False:
            return HIDE, 'The customer has no cloud services on record.'
    if section.key == 'email' and facts.get('has_email') is False:
        return HIDE, 'The customer has no business e-mail on record.'
    if section.key == 'remote':
        if f.remote:
            return SHOW, 'Remote access exists: record the methods, authorized users, safeguards and MFA.'
        gate = f.gates.get('remote', '')
        if gate == 'yes':
            return SHOW, 'You confirmed the customer has remote access.'
        if gate == 'no':
            return HIDE, 'You confirmed the customer has no remote access.'
        return GATE, 'No remote access is on record. Confirm whether the customer has any.'
    if section.key == 'regulated':
        if facts.get('handles_regulated_data'):
            return SHOW, 'The customer holds regulated data.'
        if facts.get('handles_regulated_data') is False:
            return HIDE, 'The customer holds no regulated data classes.'
        return HIDE, 'Shown once the data classification section records a regulated class.'
    if section.key == 'external':
        if f.services:
            return SHOW, f'{f.services} internet-facing service(s) on record.'
        gate = f.gates.get('external', '')
        if gate == 'no':
            return HIDE, 'You confirmed the customer has no internet-facing applications.'
        return GATE, 'No internet-facing application is on record. Confirm whether there are any.'
    return SHOW, ''


def controls_for(section, facts=None):
    """Active catalog controls asked in a control section, ordered as the catalog."""
    from ..models import ControlDefinition
    if section.kind != 'controls':
        return []
    rows = list(ControlDefinition.objects.filter(category__in=section.categories, is_active=True,
                                                 default_scope__in=CONTROL_SCOPES)
                .order_by('category', 'sort_order', 'pk'))
    out = []
    for c in rows:
        when = list(c.applies_when or [])
        if section.only_fact and section.only_fact not in when:
            continue
        if section.exclude_fact and section.exclude_fact in when:
            continue
        if facts is not None and not c.applies_to(facts):
            continue
        out.append(c)
    return out


def category_labels(section):
    return [vocab.CATEGORY_LABELS.get(c, c) for c in section.categories]
