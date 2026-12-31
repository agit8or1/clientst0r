"""The report catalog (158): every report is a list of datasets with filters."""
from __future__ import annotations

from dataclasses import dataclass

from . import data, data_work  # noqa: F401 - registers the datasets
from .base import DATASETS

GROUPS = (('executive', 'For management'), ('inventory', 'Inventory'), ('technical', 'Technical'),
          ('policy', 'Policy and compliance'), ('readiness', 'Post-quantum'), ('work', 'Remediation'),
          ('money', 'Costs and budget'), ('audit', 'Operation and audit'))
SERIOUS = ('critical', 'high')
TOP = ('critical', 'high', 'medium')


@dataclass(frozen=True)
class Block:
    dataset: str
    title: str = ''
    columns: tuple = ()
    filters: tuple = ()
    limit: int = 0

    def options(self):
        return dict(self.filters)


@dataclass(frozen=True)
class Report:
    number: int
    title: str
    group: str
    blocks: tuple
    about: str = ''
    customer: bool = False      # may be published to the customer
    portfolio: bool = False     # only makes sense across customers
    unavailable: str = ''       # why it can't be produced

    @property
    def key(self):
        return f'r{self.number}'

    @property
    def needs(self):
        """Permission groups without which the report would be empty."""
        return frozenset().union(*(DATASETS[block.dataset].needs for block in self.blocks))


def b(dataset, title='', columns=(), limit=0, **filters):
    return Block(dataset, title, tuple(columns), tuple(filters.items()), limit)


REPORTS: dict[str, Report] = {}


def _add(group, *rows):
    for number, title, blocks, *rest in rows:
        report = Report(number, title, group, tuple(blocks), **(rest[0] if rest else {}))
        REPORTS[report.key] = report


FIG, WORST = b('figures'), b('findings', 'Most urgent findings', ('Customer', 'Finding', 'Class', 'Policy date', 'What to do'),
                            10, levels=TOP)
NEXT = b('schedule', 'What to do in the next 90 days', ('Customer', 'When', 'By', 'Work', 'Class'), days=90)
OPEN = {'customer': True}


def _about(text, **more):
    return {'about': text, **more}


_add(
    'executive',
    (1, 'Executive cryptographic security summary', (FIG, WORST, NEXT), _about('One page for management.', **OPEN)),
    (2, 'Executive post-quantum readiness', (FIG, b('progress', 'Over time'), b('obstacles')), OPEN),
    (3, 'Customer security posture summary', (FIG, b('distribution', 'By category', by='category'), WORST), OPEN),
    (4, 'Portfolio security summary', (FIG, b('customers')), {'portfolio': True}),
    (5, 'Board-level cryptographic risk', (FIG, b('findings', 'Main risks', ('Customer', 'Finding', 'Class', 'Policy date'), 5,
                                                  levels=TOP), b('exceptions', 'Accepted for now', ('Customer', 'Finding', 'Risk',
                                                                                                   'Until'), statuses=('approved',))), OPEN),
    (6, 'Quarterly business review', (FIG, b('progress'), b('effectiveness'), NEXT), _about('Choose the quarter as the period.', **OPEN)),
    (7, 'Annual cryptographic security review', (FIG, b('progress'), b('effectiveness'), b('exceptions'), b('schedule')),
     _about('Choose the year as the period.', **OPEN)),
    (8, 'Top business risks', (WORST, b('confidentiality', limit=20)), OPEN),
    (9, 'Security investment priorities', (b('costs', 'Work in order of urgency', ('Customer', 'Work', 'Kind', 'By', 'Price')), b('budgets'))),
    (10, 'Migration progress', (b('progress'), b('effectiveness'), b('places', 'Left to migrate', remaining=True)), OPEN),
)
TLS = {'words': ('tls', 'ssl', 'https')}
_add(
    'inventory',
    (11, 'Complete cryptographic inventory', (b('inventory'),)),
    (12, 'Asset cryptographic inventory', (b('inventory', columns=('Customer', 'Asset', 'Component', 'Algorithm', 'Evidence', 'Result')),)),
    (13, 'Customer cryptographic inventory', (FIG, b('distribution', by='category'), b('inventory')), OPEN),
    (14, 'Site cryptographic inventory', (b('inventory'), b('uncovered')), _about('Choose a site.')),
    (15, 'Algorithm usage', (b('distribution'),), OPEN),
    (16, 'Protocol usage', (b('distribution', by='protocol'),), OPEN),
    (17, 'Cryptographic dependencies', (b('inventory', categories=('software',)), b('dependencies'))),
    (18, 'Cryptographic providers', (b('distribution', 'By product', by='provider'),)),
    (19, 'Cryptographic libraries', (b('distribution', 'By library and version', by='provider', categories=('software',)),)),
    (20, 'Hardware security capability', (b('inventory', words=('tpm', 'hsm', 'secure enclave', 'smart card', 'fido', 'yubikey')),)),
    (21, 'Certificate inventory', (b('inventory', 'Recorded certificates', purposes=('certificate',)), b('certificates'))),
    (22, 'Certificate authorities', (b('issuers'),)),
    (23, 'Cryptographic bill of materials', (b('distribution', 'By product and version', by='provider'), b('inventory')), _about('Download it as CycloneDX to use it in other tools.')),
    (24, 'Inventory coverage', (FIG, b('uncovered'), b('sources')), OPEN),
    (25, 'Unknown and unclassified', (b('unknown'), b('uncovered'))),
)


def _by_category(number, title, *categories, **filters):
    kept = {'categories': categories} if categories else {}
    return number, title, (b('distribution', 'By algorithm', **kept, **filters), b('inventory', **kept, **filters))


def _by_product(number, title, protocol):
    return number, title, (b('inventory', protocol=protocol), b('deadlines', protocol=protocol))


_add(
    'technical',
    _by_category(26, 'Web hosting configuration', 'web_hosting'),
    (27, 'TLS configuration and lifecycle', (b('inventory', **TLS), b('deadlines', **TLS), b('certificates'))),
    (28, 'Certificate expiration', (b('certificates', 'Within 90 days', within=90), b('certificates', 'All')), OPEN),
    _by_product(29, 'SSH configuration', 'ssh'),
    _by_category(30, 'VPN configuration', 'vpn'),
    (31, 'IPsec readiness', (b('inventory', words=('ipsec', 'ike')), b('deadlines', words=('ipsec', 'ike')))),
    _by_product(32, 'OpenVPN readiness', 'openvpn'),
    (33, 'WireGuard and NetBird readiness', (b('inventory', words=('wireguard', 'netbird')), b('deadlines', words=('wireguard', 'netbird')))),
    (34, 'Firewall readiness', (b('inventory', words=('firewall', 'gateway')), b('deadlines', words=('firewall', 'gateway')))),
    (35, 'Endpoint encryption', (b('inventory', categories=('endpoints',), purposes=('storage_encryption',)), b('uncovered'))),
    _by_category(36, 'Server configuration', 'endpoints'),
    _by_category(37, 'Windows cryptographic policy', words=('windows', 'schannel', 'bitlocker')),
    _by_category(38, 'Linux cryptographic configuration', words=('linux', 'openssl', 'openssh', 'luks')),
    _by_category(39, 'Virtualization readiness', 'virtualization'),
    _by_category(40, 'Storage encryption', purposes=('storage_encryption',)),
    _by_category(41, 'Backup encryption', 'backup'),
    _by_category(42, 'Database encryption', 'database'),
    _by_category(43, 'E-mail configuration', 'email'),
    _by_category(44, 'Authentication readiness', 'identity'),
    _by_category(45, 'Hardware security keys', words=('fido', 'webauthn', 'yubikey', 'security key')),
    _by_category(46, 'Application dependencies', 'software'),
    _by_category(47, 'Software signing', 'software', purposes=('signature',)),
    _by_category(48, 'Cloud services', words=('cloud', 'azure', 'aws', 'microsoft 365', 'google')),
    _by_category(49, 'Network equipment', 'network'),
    (50, 'Key management', (b('inventory', words=('key', 'kms', 'vault', 'hsm')), b('confidentiality'))),
)
OLD = {'outcomes': ('deprecated', 'disallowed')}
_add(
    'policy',
    (51, 'Current policy result', (FIG, b('distribution'), b('inventory', 'Not allowed or being phased out', **OLD)), OPEN),
    (52, 'NIST guidance', (b('distribution', policy='nist'), b('inventory', 'Not allowed or being phased out', policy='nist', **OLD)),
     _about('These dates bind US federal use. For others they are a recommendation.')),
    (53, 'US joint statement', (b('distribution', policy='usg_joint'), b('inventory', 'Named in the statement', policy='usg_joint', **OLD)),
     _about('The statement covers a few algorithms only. The rest is listed as unknown.')),
    (54, 'CNSA guidance', (), {'unavailable': 'The dates of this guidance could not be checked against the publication, so no '
                                              'rules exist for it. You can import your own policy.'}),
    (55, 'Customer policy result', (b('rules'), b('inventory', **OLD)), OPEN),
    (56, 'Organization policy result', (b('customers'), b('rules')), {'portfolio': True}),
    (57, 'Outdated algorithms', (b('distribution', **OLD), b('inventory', **OLD))),
    (58, 'Transition dates', (b('rules'), b('deadlines')), OPEN),
    (59, 'Exception register', (b('exceptions'),)),
    (60, 'Exceptions that end soon', (b('exceptions', 'Within 60 days', statuses=('approved',), within=60),)),
    (61, 'Accepted risks', (b('exceptions', statuses=('approved',)),), OPEN),
    (62, 'Overdue requirements', (b('findings', 'Past the policy date', overdue=True), b('obstacles', 'Dates not met', kind='unmet'))),
    (63, 'Other protection in place', (b('exceptions', statuses=('approved',), compensated=True),)),
    (64, 'Impact of a waiting policy version', (b('policy_impact'), b('versions', waiting=True)), {'portfolio': True}),
    (65, 'Policy version history', (b('versions'),)),
    (66, 'Compliance evidence', (b('sources'), b('evidence'))),
    (67, 'Compliance gaps', (b('findings'), b('unknown'), b('uncovered'))),
    (68, 'Rules, sources and records', (b('rules'),), _about('Which rule rests on which publication, and how many records it judges.')),
)
AVAILABLE = ('verified', 'pq_enabled', 'hybrid_enabled', 'disabled', 'pq_supported', 'hybrid_supported')
NOT_READY = ('unsupported', 'no_roadmap', 'announced', 'preview', 'contacted', 'waiting')
_add(
    'readiness',
    (69, 'Post-quantum capability', (FIG, b('places', statuses=AVAILABLE)), OPEN),
    (70, 'Post-quantum switched on', (b('places', statuses=('verified', 'pq_enabled', 'hybrid_enabled')),), OPEN),
    (71, 'Post-quantum seen in use', (b('places', statuses=('verified',)),), OPEN),
    (72, 'Hybrid readiness', (b('places', statuses=('hybrid_enabled', 'hybrid_supported', 'disabled')),)),
    (73, 'Hybrid switched on', (b('places', statuses=('hybrid_enabled',)), b('inventory', quantum=('hybrid',)))),
    (74, 'Long-term confidentiality', (b('confidentiality'), b('inventory', 'Key establishment that can be broken later',
                                                             purposes=('key_establishment',), quantum=('vulnerable',))), OPEN),
    (75, 'Dependencies of the migration', (b('dependencies'), b('obstacles'))),
    (76, 'Products without support', (b('vendors', statuses=NOT_READY),)),
    (77, 'Vendor readiness', (b('vendors'),)),
    (78, 'Vendor roadmaps', (b('vendors', roadmap=True),)),
    (79, 'Hardware to replace', (b('vendors', hardware=True), b('costs', categories=('hardware',)))),
    (80, 'Migration forecast', (b('schedule'), b('progress')), OPEN),
)


def _within(number, title, days):
    return number, title, (b('schedule', '', days=days), b('obstacles', 'Dates not met', kind='unmet')), OPEN


_add(
    'work',
    (81, 'Complete remediation plan', (b('schedule'), b('obstacles'), b('dependencies')), OPEN),
    (82, 'Work in order of urgency', (b('findings'),)),
    (83, 'Immediate action', (b('findings', levels=SERIOUS), b('schedule', 'At once', days=7)), OPEN),
    _within(84, 'Plan for 30 days', 30), _within(85, 'Plan for 90 days', 90), _within(86, 'Plan for 6 months', 183),
    _within(87, 'Plan for 12 months', 365), _within(88, 'Plan for 24 months', 730),
    (89, 'Work by technician', (b('workload'),)),
    (90, 'Work by customer', (b('workload', by='customer'),), {'portfolio': True}),
    (91, 'Work by site', (b('by_site'),)),
    (92, 'Open tickets', (b('tickets'),)),
    (93, 'Overdue work', (b('findings', overdue=True),)),
    (94, 'Completed work', (b('changes', kinds=('status',), after=('resolved',)), b('effectiveness')), OPEN),
    (95, 'Waiting for evidence', (b('findings', statuses=('pending_verification',)),)),
    (96, 'Findings that came back', (b('changes', after=('reopened',)), b('findings', statuses=('reopened',)))),
    (97, 'Results of the work', (b('effectiveness'), b('progress')), OPEN),
    (98, 'Waiting for the customer', (b('findings', statuses=('awaiting_customer', 'awaiting_quote')),
                                      b('exceptions', statuses=('pending',)), b('plans', status='draft'))),
)
_add(
    'money',
    (99, 'Estimated migration costs', (b('costs'),)),
    (100, 'Customer migration budget', (b('budgets'), b('forecast'))),
    (101, 'Portfolio migration budget', (b('budgets'),), {'portfolio': True}),
    (102, 'Hardware budget', (b('costs', categories=('hardware', 'firmware')),)),
    (103, 'Software budget', (b('costs', categories=('patch', 'software', 'os', 'dependency')),)),
    (104, 'Estimated hours', (b('schedule', columns=('Customer', 'By', 'Work', 'Hours')), b('budgets', columns=('Customer', 'Hours')))),
    (105, 'Monthly costs', (b('forecast', columns=('Customer', 'Period', 'New monthly costs')),)),
    (106, 'Capital expenditure', (b('forecast', part='capital', by='year'),)),
    (107, 'Operating expenditure', (b('forecast', part='operating', by='year'),)),
    (108, 'Planned and actual spending', (b('actuals'),)),
    (109, 'Budget difference', (b('budgets'), b('actuals'))),
    (110, 'Open quotes', (b('quotes', statuses=('draft', 'sent')),)),
    (111, 'Approved work', (b('plans', status='approved'), b('quotes', statuses=('accepted',)))),
    (112, 'Contracts', (b('contracts'),)),
    (113, 'Billable and other time', (b('hours'),)),
    (114, 'Approaches compared', (b('approaches'),)),
    (115, 'Budget over several years', (b('forecast', by='year'),)),
)


def _events(number, title, *events):
    return number, title, (b('audit', events=events),)


_add(
    'audit',
    (116, 'Sources and their condition', (b('sources'), b('imports', failed=True))),
    (117, 'Collection coverage', (FIG, b('scopes', current=True), b('uncovered'))),
    (118, 'Failed imports', (b('imports', failed=True),)),
    (119, 'Expired evidence', (b('evidence', stale=True),)),
    (120, 'Weak evidence', (b('evidence', confidence=('low', 'unknown')),)),
    (121, 'Authorizations', (b('scopes'),)),
    (122, 'Authorizations that end soon', (b('scopes', 'Within 60 days', within=60),)),
    (123, 'Assessments', (b('progress'),)),
    _events(124, 'Changes to settings', 'crypto_settings_changed', 'crypto_weights_changed', 'crypto_customer_switched',
            'crypto_policy_chosen'),
    (125, 'Changes to findings', (b('changes'),)),
    (126, 'Administrative activity', (b('audit'),)),
    _events(127, 'Report access', 'crypto_report_viewed', 'crypto_report_downloaded', 'crypto_report_published'),
    _events(128, 'Exports', 'crypto_inventory_exported', 'crypto_report_downloaded'),
    (129, 'Policy approvals', (b('versions'), b('audit', events=('crypto_policy_active', 'crypto_policy_rejected', 'crypto_policy_imported')))),
    (130, 'Emergency stops and failed imports', (b('audit', events=('crypto_suspended', 'crypto_resumed')), b('imports', failed=True))),
)


def available(report, sees):
    return not report.unavailable and report.needs <= sees


__all__ = ['GROUPS', 'REPORTS', 'Block', 'Report', 'available']
