"""The capability registry (119.4, spec sections 3 and 4).

Every provider (an existing integration family, a 118.24 adapter or an
intelligence source) declares what it really supplies, one row per
capability of the spec section 3 vocabulary (`models.sources.CAPABILITIES`),
with an honest status:

* "Fully implemented" / "Partially implemented" only for working code that
  stores the data today (PROVIDERS.md, seeded from the code at 622b651fe);
* "Fixture tested" only when automated tests with recorded or fake
  responses cover it (`tests` names the test classes);
* "Live tested" never from code: only from a recorded manual verification
  (date, by, note) entered on the capability page (the model's check
  constraint refuses a date without both);
* everything else is planned, import, generic connector, unsupported or
  licensing.

`DECLARATIONS` is the code side; `sync_declarations()` writes it into
`CapabilityDeclaration` rows (idempotent; never touches the live-test
record, never deletes a row: a provider dropped from the code is marked
"no longer declared"). The page reads the rows. 118.24's SECTION_18 display
tuple stays for its registry page; the adapter capabilities come from
`adapters.ADAPTER_CAPABILITIES`, so both read one source.

Migration 0013_sources imports this module: keep `DECLARATIONS` and
`sync_declarations`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

FULL, PARTIAL, IMPORT, GENERIC, PLANNED = 'fully_implemented', 'partial', 'import', 'generic', 'planned'
UNSUPPORTED, LICENSING = 'unsupported', 'requires_licensing'
NOT_VERIFIED = 'Stored by the existing sync; field coverage not verified against the vendor API.'


@dataclass(frozen=True)
class ProviderDeclaration:
    key: str
    label: str
    family: str            # rmm / mdm / identity / backup / network / security / vulnerability / monitoring /
                           # adapter / intel / internal
    capabilities: dict     # capability -> status
    code: str = ''         # where the working code lives
    tests: tuple = ()      # fixture test classes ("" = no client tests)
    note: str = ''
    owner: str = ''        # the Phase 119 id that adds the missing parts
    notes: dict = field(default_factory=dict)   # capability -> note


def _p(key, label, family, caps, status=PARTIAL, **kw):
    return ProviderDeclaration(key, label, family, {c: status for c in caps}, **kw)


_RMM_BASE = ('customer_inventory', 'device_inventory', 'os_inventory', 'installed_software', 'software_versions',
             'security_alerts')

PROVIDERS = (
    # --- RMM (integrations/providers/rmm/) -----------------------------------------------------------
    _p('ninjaone', 'NinjaOne', 'rmm', _RMM_BASE + ('hardware_inventory', 'patch_status'),
       code='integrations/providers/rmm/ninjaone.py', tests=('integrations/tests_rmm_association.py::NinjaOneAdapterTests',),
       note='Patch status is reboot-needed only; the static access token has no refresh (63.20), so an expired '
            'token reads stale, never healthy.', owner='119.24'),
    _p('datto_rmm', 'Datto RMM', 'rmm', _RMM_BASE + ('hardware_inventory', 'patch_status', 'endpoint_protection'),
       code='integrations/providers/rmm/datto.py', tests=('integrations/tests_rmm_association.py::DattoAdapterTests',),
       note='Patch status as counts; antivirus product and status from stored raw data.', owner='119.24'),
    _p('cw_automate', 'ConnectWise Automate', 'rmm', _RMM_BASE + ('patch_status',),
       code='integrations/providers/rmm/connectwise_automate.py',
       tests=('integrations/tests_rmm_association.py::AutomateAdapterTests',),
       note='Patch status is the last update date only.', owner='119.24'),
    _p('atera', 'Atera', 'rmm', _RMM_BASE, code='integrations/providers/rmm/atera.py',
       tests=('integrations/tests_rmm_association.py::AteraAdapterTests',), owner='119.24'),
    _p('tactical_rmm', 'Tactical RMM', 'rmm', _RMM_BASE + ('hardware_inventory', 'patch_status'),
       code='integrations/providers/rmm/tactical_rmm.py',
       tests=('integrations/tests_rmm_association.py::TacticalAdapterTests',),
       note='Patch status: pending flag and last install.', owner='119.24'),
    _p('rem0te', 'Rem0te', 'rmm', ('device_inventory', 'os_inventory', 'security_alerts', 'patch_status'),
       code='integrations/providers/rmm/rem0te.py', tests=('integrations/tests_rmm_association.py::Rem0teAdapterTests',),
       note='Optional peer. Software inventory and security findings need the security_findings_v1 contract '
            'capability, which is not agreed (119.26, contract-gated).', owner='119.26'),
    _p('syncro', 'Syncro (PSA)', 'rmm', ('customer_inventory',), code='integrations/providers/syncro.py',
       note='PSA companies only; RMM devices come from the separate Syncro RMM provider (63.26).', owner='119.24'),
    _p('syncro_rmm', 'Syncro RMM', 'rmm', ('customer_inventory', 'device_inventory', 'installed_software',
                                           'software_versions', 'security_alerts'),
       code='integrations/providers/rmm/syncro_rmm.py',
       tests=('integrations/tests_rmm_syncro_rmm.py::SyncroRMMSyncTests',),
       note='OS and hardware only where the agent data the API reference does not describe carries them; alerts '
            'have no severity. Not verified against a live tenant.', owner='119.24'),
    _p('nable_ncentral', 'N-able N-central', 'rmm', ('customer_inventory', 'device_inventory', 'os_inventory',
                                                     'security_alerts'),
       code='integrations/providers/rmm/nable_ncentral.py',
       tests=('integrations/tests_rmm_nable_ncentral.py::NcentralSyncTests',),
       note='No software list. Not verified against a live tenant.', owner='119.24'),
    _p('nable_nsight', 'N-able N-sight', 'rmm', ('customer_inventory', 'device_inventory', 'os_inventory',
                                                 'hardware_inventory', 'security_alerts'),
       code='integrations/providers/rmm/nable_nsight.py',
       tests=('integrations/tests_rmm_nable_nsight.py::NsightSyncTests',),
       note='No software list; at most 60 API calls a minute. Not verified against a live tenant.', owner='119.24'),
    _p('kaseya_vsa', 'Kaseya VSA 10', 'rmm', _RMM_BASE + ('hardware_inventory',),
       code='integrations/providers/rmm/kaseya_vsa.py',
       tests=('integrations/tests_rmm_kaseya_vsa.py::KaseyaVSASyncTests',),
       note='Alerts for the first 1,000 devices per sync (VSA request budget). Not verified against a live tenant.', owner='119.24'),
    _p('connectwise_rmm', 'ConnectWise RMM', 'rmm', ('customer_inventory', 'device_inventory', 'os_inventory',
                                                     'hardware_inventory', 'installed_software', 'software_versions'),
       code='integrations/providers/rmm/connectwise_rmm.py',
       tests=('integrations/tests_rmm_connectwise_rmm.py::ConnectWiseRMMSyncTests',),
       note='The platform API has no alert list. Not verified against a live tenant.', owner='119.24'),
    _p('pulseway', 'Pulseway', 'rmm', _RMM_BASE + ('hardware_inventory',),
       code='integrations/providers/rmm/pulseway.py', tests=('integrations/tests_rmm_pulseway.py::PulsewaySyncTests',),
       note='Not verified against a live tenant.', owner='119.24'),
    _p('meshcentral', 'MeshCentral', 'rmm', ('customer_inventory', 'device_inventory', 'os_inventory'),
       code='integrations/providers/rmm/meshcentral.py',
       tests=('integrations/tests_rmm_meshcentral.py::MeshCentralDeviceTests',),
       note='No alerts or software list. Not verified against a live tenant.', owner='119.24'),
    # --- identity, cloud and device management ------------------------------------------------------
    _p('m365', 'Microsoft 365 / Entra', 'identity',
       ('customer_inventory', 'identity_protection', 'mfa_coverage', 'device_compliance', 'security_alerts',
        'cloud_applications'), code='integrations/providers/m365.py',
       tests=('integrations/tests.py::M365DefenderAlert403Tests', 'licensing/tests.py::M365SyncTests'),
       note='MFA is derived from conditional access policies only. The full sync is manual, so security data '
            'goes stale unless someone syncs (119.24 closes the scheduling gap).', owner='119.24'),
    _p('intune', 'Microsoft Intune', 'mdm', ('device_inventory', 'hardware_inventory', 'os_inventory',
                                             'device_compliance'),
       code='mdm/providers/intune.py', tests=('mdm/tests.py::IntuneProviderTests',),
       note='Detected apps are not read.', owner='119.24'),
    _p('jamf', 'Jamf Pro', 'mdm', ('device_inventory', 'os_inventory', 'device_compliance', 'installed_software'),
       code='mdm/providers/jamf.py', tests=('mdm/tests.py::JamfKandjiProviderTests',)),
    _p('kandji', 'Kandji', 'mdm', ('device_inventory', 'os_inventory', 'device_compliance'),
       code='mdm/providers/kandji.py', tests=('mdm/tests.py::JamfKandjiProviderTests',)),
    _p('android_enterprise', 'Android Enterprise', 'mdm', ('device_inventory', 'os_inventory', 'device_compliance',
                                                           'installed_software'),
       code='mdm/providers/android.py', tests=('mdm/tests.py::AppleAndroidProviderTests',)),
    _p('google_workspace', 'Google Workspace', 'identity', ('customer_inventory',),
       code='licensing/google_workspace.py', note='Licence assignments only.'),
    # --- backup ------------------------------------------------------------------------------------
    _p('veeam', 'Veeam Backup & Replication', 'backup', ('backup_protection', 'software_versions'),
       code='backup_monitoring/providers/veeam.py', tests=('backup_monitoring/tests_coverage.py::VeeamProviderTests',),
       note='Server version from the stored server info.', owner='119.24'),
    _p('backup_other', 'Proxmox Backup Server, Comet, signed push (restic / Borg / Kopia)', 'backup',
       ('backup_protection',), code='backup_monitoring/providers/'),
    # --- network -----------------------------------------------------------------------------------
    _p('netconfig', 'Network configuration backups (FortiGate, Cisco IOS / ASA, MikroTik, Arista, Junos, ProCurve)',
       'network', ('firewall_inventory', 'firmware_versions', 'firewall_config'), code='netconfig/adapters.py',
       tests=('netconfig/tests.py::AdapterTests', 'netconfig/tests.py::FirmwareHistoryTests'),
       note='Configuration is stored as raw text; parsed policy observations are planned (119.25).', owner='119.25'),
    _p('unifi', 'Ubiquiti UniFi', 'network', ('device_inventory', 'hardware_inventory', 'firmware_versions',
                                              'network_controls'),
       code='integrations/providers/unifi.py'),
    _p('omada', 'TP-Link Omada', 'network', ('device_inventory', 'hardware_inventory', 'firmware_versions'),
       code='integrations/providers/omada.py', note='No client tests (only SSRF, authorization and ownership).'),
    _p('grandstream', 'Grandstream GWN', 'network', ('device_inventory', 'firmware_versions'),
       code='integrations/providers/grandstream.py', note='No client tests.'),
    _p('opnmgr', 'OPNMGR', 'network', ('firewall_inventory', 'firmware_versions'), status=PLANNED,
       note='Optional peer over Agit8or Connect; contract capability not agreed.', owner='119.26'),
    # --- security ----------------------------------------------------------------------------------
    _p('security_vendor_webhook', 'Security vendor connections (signed webhook: EDR, firewall, MDR)', 'security',
       ('security_alerts', 'device_inventory'), status=GENERIC, code='security_alerts/models.py',
       tests=('security_alerts/tests.py::WebhookReceiverTests',
              'threat_exposure/tests/test_ti_connector_kinds.py::AlertsConnectorTests'),
       note='Alerts in Clientst0r\'s own JSON format; vendors without an API adapter are labelled webhook only. '
            'Stored alerts feed the technology inventory through an "alerts" connector (119.21).'),
    _p('siem_webhook', 'SIEM and SOC webhook endpoints (CEF, JSON, syslog)', 'security',
       ('security_alerts', 'active_incidents', 'device_inventory', 'software_versions', 'firmware_versions'),
       status=GENERIC, code='security_alerts/models.py',
       tests=('security_alerts/tests.py::SIEMParserTests',
              'threat_exposure/tests/test_ti_connector_kinds.py::AlertsConnectorTests'),
       note='CEF names the reporting product and version; an "alerts" connector (119.21) writes them to the '
            'technology inventory per customer.'),
    # --- vulnerability management ------------------------------------------------------------------
    _p('assets_vulnerability', 'Recorded vulnerabilities (assets)', 'vulnerability', ('vulnerability_findings',),
       code='assets/models.py', note='Manual records, copied into the advisory store by 118.25.'),
    _p('scanner_imports', 'Scanner exports (Tenable, Qualys, Rapid7, Greenbone)', 'vulnerability',
       ('vulnerability_findings',), status=IMPORT, code='threat_exposure/connectors/scanners.py',
       tests=('threat_exposure/tests/test_ti_ingest.py::ScannerImportTests',
              'threat_exposure/tests/test_ti_connector_kinds.py::ScannerEvidenceTests'),
       note='File import of scanner exports (synthetic files only); open findings are correlation evidence. '
            'Native scanner APIs need vendor credentials.', owner='119.23'),
    # --- monitoring --------------------------------------------------------------------------------
    _p('clientst0r_monitors', 'Clientst0r website and certificate monitors', 'monitoring', ('certificate_inventory',),
       status=FULL, code='monitoring/models.py'),
    _p('m0nitor', 'm0nitor', 'monitoring', ('device_inventory',), status=PLANNED,
       note='Optional peer over Agit8or Connect; contract capability not agreed.', owner='119.26'),
    # --- intelligence ------------------------------------------------------------------------------
    _p('endoflife_date', 'endoflife.date (intelligence source)', 'intel', ('end_of_life',), status=PLANNED,
       note='Product lifecycle dates through the catalog.', owner='119.7'),
    # --- generic -----------------------------------------------------------------------------------
    _p('generic_import', 'Generic file import and REST connector', 'generic',
       ('device_inventory', 'installed_software', 'software_versions', 'vulnerability_findings'), status=GENERIC,
       code='threat_exposure/connectors/',
       tests=('threat_exposure/tests/test_ti_imports.py', 'threat_exposure/tests/test_ti_connectors_rest.py'),
       note='Any vendor without a native connector, through the import builder, REST, RSS / Atom and webhook '
            'connectors and the ingestion API.', owner='119.20 / 119.21'),
)


def adapter_declarations():
    """One declaration per registered 118.24 adapter (its control-evidence
    capabilities, from adapters.ADAPTER_CAPABILITIES)."""
    from .. import adapters
    out = []
    for a in adapters.registered():
        caps = dict(a.capabilities)
        if caps:
            out.append(ProviderDeclaration(f'adapter:{a.key}', a.label, 'adapter', caps,
                                           code='threat_exposure/adapters/builtin.py',
                                           tests=('threat_exposure/tests/test_adapters.py',),
                                           note='Reads data the integrations already store (no outside call).'))
    return out


_CATEGORY_FAMILY = {'security_edr': 'security', 'security_av': 'security', 'security_firewall': 'security',
                    'rmm': 'rmm', 'network': 'network', 'backup': 'backup'}


def _load_sdk_providers():
    """The registered SDK providers, or None when they cannot be loaded."""
    try:
        import security_alerts.adapters  # noqa: F401 - registers the vendor adapters
        from integrations.sdk import all_providers
        return all_providers()
    except Exception:   # noqa: BLE001 - a broken optional provider never hides the registry
        log.exception('integration SDK providers could not be loaded for the capability registry')
        return None


def _declared_caps(slug, prov, caps_ok, status_ok):
    """The declared capabilities of an SDK provider inside the vocabulary (a "live tested" claim dropped)."""
    declared = getattr(prov, 'capabilities', None) or {}
    if not isinstance(declared, dict) or not declared:
        return {}
    caps = {c: st for c, st in declared.items() if c in caps_ok and st in status_ok}
    if len(caps) != len(declared):
        log.warning('provider %s declares unknown capabilities or statuses; they are ignored', slug)
    return caps


def _sdk_declaration(slug, prov, caps_ok, status_ok, static):
    """The ProviderDeclaration of one SDK provider, or None when it declares nothing usable."""
    if not (getattr(prov, 'capabilities', None) or {}) or not isinstance(prov.capabilities, dict):
        return None
    key = str(getattr(prov, 'capability_key', None) or slug)[:60]
    if key in static:
        return None
    caps = _declared_caps(slug, prov, caps_ok, status_ok)
    if not caps:
        return None
    family = _CATEGORY_FAMILY.get(getattr(prov, 'category', ''), 'other')
    return ProviderDeclaration(key, str(getattr(prov, 'label', '') or slug)[:160], family, caps,
                               code=type(prov).__module__.replace('.', '/') + '.py',
                               tests=tuple(getattr(prov, 'capability_tests', ()) or ()),
                               note=str(getattr(prov, 'capability_note', '') or '')[:500])


def sdk_declarations(providers=None):
    """One declaration per `integrations.sdk` provider that carries a
    `capabilities` attribute (119.4). A key already declared in PROVIDERS
    keeps that declaration (the static row is the reviewed one); a capability
    or status outside the vocabulary, or a "live tested" claim, is dropped."""
    from ..models.sources import CAPABILITIES, CAPABILITY_STATUSES
    if providers is None:
        providers = _load_sdk_providers()
        if providers is None:
            return []
    caps_ok = {c for c, _l in CAPABILITIES}
    status_ok = {s for s, _l in CAPABILITY_STATUSES} - {'live_tested'}
    static = {d.key for d in PROVIDERS}
    out = []
    for slug, prov in sorted(providers.items()):
        decl = _sdk_declaration(slug, prov, caps_ok, status_ok, static)
        if decl is not None:
            out.append(decl)
    return out


def declarations():
    return list(PROVIDERS) + adapter_declarations() + sdk_declarations()


DECLARATIONS = PROVIDERS   # the static part (the migration seeds it; adapters are added at runtime)


def sync_declarations(model=None, decls=None) -> dict:
    """Write the declarations into CapabilityDeclaration rows (install-wide,
    no connection). Never touches live_tested_* and never deletes."""
    if model is None:
        from ..models import CapabilityDeclaration as model
    retire = decls is None   # only a full pass may mark rows no longer declared
    decls = declarations() if decls is None else decls
    wanted = {}
    for d in decls:
        for cap, status in d.capabilities.items():
            note = (d.notes.get(cap) or d.note or (NOT_VERIFIED if status == PARTIAL else ''))[:500]
            wanted[(d.key, cap)] = {'status': status, 'fixture_tested': bool(d.tests) and status in (FULL, PARTIAL,
                                                                                                     GENERIC),
                                    'note': note, 'docs_url': d.code[:300]}
    rows = {(r.provider_key, r.capability): r for r in model.objects.filter(connection_object_id__isnull=True)}
    created = updated = retired = 0
    for (key, cap), values in wanted.items():
        row = rows.get((key, cap))
        if row is None:
            model.objects.create(provider_key=key, capability=cap, **values)
            created += 1
            continue
        changed = [f for f, v in values.items() if getattr(row, f) != v]
        if changed:
            for f in changed:
                setattr(row, f, values[f])
            row.save(update_fields=changed + ['updated_at'])
            updated += 1
    if retire:
        for (key, cap), row in rows.items():
            if (key, cap) not in wanted and not row.note.startswith('No longer declared'):
                row.note = ('No longer declared by the code. ' + row.note)[:500]
                row.fixture_tested = False
                row.save(update_fields=['note', 'fixture_tested', 'updated_at'])
                retired += 1
    return {'created': created, 'updated': updated, 'retired': retired}


# --- reading (pages) ---------------------------------------------------------------------------------------

def matrix(rows):
    """Group CapabilityDeclaration rows into providers for the page:
    [{key, label, family, owner, note, caps: [{row, ...}], live, fixture}]."""
    from ..models.sources import CAPABILITIES, CAPABILITY_STATUSES
    cap_labels = dict(CAPABILITIES)
    status_labels = dict(CAPABILITY_STATUSES)
    meta = {d.key: d for d in declarations()}
    providers = {}
    for r in rows:
        d = meta.get(r.provider_key)
        p = providers.setdefault(r.provider_key, {
            'key': r.provider_key, 'label': d.label if d else r.provider_key, 'family': d.family if d else '',
            'owner': d.owner if d else '', 'note': d.note if d else '', 'code': d.code if d else '',
            'tests': d.tests if d else (), 'caps': [], 'declared': d is not None})
        p['caps'].append({'row': r, 'label': cap_labels.get(r.capability, r.capability),
                          'status_label': status_labels.get(r.status, r.status)})
    out = sorted(providers.values(), key=lambda p: (p['family'], p['label'].lower()))
    for p in out:
        p['live'] = sum(1 for c in p['caps'] if c['row'].live_tested)
        p['fixture'] = sum(1 for c in p['caps'] if c['row'].fixture_tested)
    return out


# Existing connection models discovered and reused (spec 3: no second set of credentials).
CONNECTION_MODELS = (
    ('rmm', 'integrations', 'RMMConnection', 'RMM connections'),
    ('mdm', 'mdm', 'MdmConnection', 'Device management connections'),
    ('identity', 'integrations', 'M365Connection', 'Microsoft 365 connections'),
    ('backup', 'backup_monitoring', 'BackupConnection', 'Backup monitoring connections'),
    ('network', 'integrations', 'UnifiConnection', 'UniFi controllers'),
    ('network', 'integrations', 'OmadaConnection', 'Omada controllers'),
    ('network', 'integrations', 'GrandstreamConnection', 'Grandstream controllers'),
    ('network', 'netconfig', 'BackupTarget', 'Network configuration backup targets'),
    ('security', 'security_alerts', 'SecurityVendorConnection', 'Security vendor connections'),
    ('security', 'security_alerts', 'SIEMWebhookEndpoint', 'SIEM webhook endpoints'),
    ('psa', 'integrations', 'PSAConnection', 'PSA connections (customers only)'),
)


def discover_connections():
    """Existing connections, counted from local rows (no outside call):
    [{family, label, total, customers, msp_wide}]. MSP-wide = no customer."""
    from django.apps import apps
    from django.db.models import Count, Q
    out = []
    for family, app_label, model_name, label in CONNECTION_MODELS:
        try:
            model = apps.get_model(app_label, model_name)
        except LookupError:
            continue
        try:
            agg = model.objects.aggregate(total=Count('pk'), customers=Count('organization', distinct=True),
                                          msp_wide=Count('pk', filter=Q(organization__isnull=True)))
        except Exception:   # a missing table on a partial install never breaks the page
            continue
        out.append(dict(agg, family=family, label=label, model=f'{app_label}.{model_name}'))
    return out
