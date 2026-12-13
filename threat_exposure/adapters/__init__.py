"""Integration adapter registry (118.24, spec section 18).

An adapter maps data that an existing Clientst0r integration has ALREADY
stored (RMM devices, MDM devices, security vendor connections, backup
monitoring, Microsoft 365 sync data, website monitors, domains and DNS
records, network configuration backups, the Customer 360 security profile)
to observations per control and scope. It never calls an outside service,
never scans or probes anything, and never writes a score: it writes
`Observation` rows (source, observed time, last successful sync, raw and
normalized status, confidence, freshness, evidence reference) and fills only
control rows nobody has answered yet (or rows an earlier pre-fill wrote), so a
person's answer is never overwritten. Where an integration disagrees with a
person's answer, `threat_exposure.adapters.conflicts` records a review task.

Most adapters wrap the stage B pre-fill services (118.7-118.14); they are not
re-implemented here.

    REGISTRY                 key -> Adapter (available adapters, in run order)
    SECTION_18               the integrations section 18 lists, each mapped to
                             the adapters that cover it, or labelled planned /
                             not available with the reason
    register(adapter)
    available() -> [Adapter]     enabled adapters (119.4: AdapterSetting rows)
    registered() -> [Adapter]    every adapter, enabled or not (119.4)
    get(key) -> Adapter | None

119.4 (capability registry): every adapter declares the spec section 3
capabilities it supplies (`ADAPTER_CAPABILITIES`, copied onto
`Adapter.capabilities` at registration; threat_exposure.sources reads them),
and `available()` leaves out adapters an administrator switched off with an
`AdapterSetting` row (no row = on, following the module switches). A
switched-off adapter writes nothing; its earlier observations are kept and
age into stale as usual.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

STATE_AVAILABLE = 'available'
STATE_PARTIAL = 'partial'
STATE_PLANNED = 'planned'
STATE_LABELS = {STATE_AVAILABLE: 'Available', STATE_PARTIAL: 'Partly available',
                STATE_PLANNED: 'Planned: not available'}


@dataclass(frozen=True)
class Adapter:
    """One adapter.

    key        the Observation.adapter_key it writes (shared with the stage B
               pre-fill it wraps, so the two never keep parallel histories)
    observe    (org, now) -> [coverage.capture.Proposal]; reads stored records only
    sources    (org, now) -> [source line dict: name, at, connected, stale, note]

    An adapter whose stage B service keeps its own detail records (endpoint
    protection states, Secure Score records, remote access detections)
    refreshes them inside `observe`, as the area page's refresh does.
    """
    key: str
    label: str
    reads: str
    observe: Callable
    sources: Callable
    categories: tuple = ()
    integrations: tuple = field(default_factory=tuple)
    capabilities: tuple = ()   # 119.4: ((capability, status), ...), from ADAPTER_CAPABILITIES


REGISTRY: 'OrderedDict[str, Adapter]' = OrderedDict()


def register(adapter: Adapter) -> Adapter:
    if not adapter.capabilities and adapter.key in ADAPTER_CAPABILITIES:   # 119.4
        from dataclasses import replace
        adapter = replace(adapter, capabilities=tuple(ADAPTER_CAPABILITIES[adapter.key].items()))
    REGISTRY[adapter.key] = adapter
    return adapter


def registered():
    """119.4: every registered adapter, switched off or not."""
    _load()
    return list(REGISTRY.values())


def disabled_keys():
    """119.4: adapter keys switched off by an AdapterSetting row. Fails open
    to "none disabled" only when the table is unreadable (an install that has
    not migrated yet), which keeps the 118.24 behaviour."""
    try:
        from ..models import AdapterSetting
        return set(AdapterSetting.objects.filter(enabled=False).values_list('adapter_key', flat=True))
    except Exception:  # pragma: no cover - table missing before migrate
        return set()


def available():
    """The adapters that run: registered and not switched off (119.4)."""
    _load()
    off = disabled_keys()
    return [a for a in REGISTRY.values() if a.key not in off]


def get(key):
    _load()
    return REGISTRY.get(key)


def _load():
    if not REGISTRY:
        from . import builtin  # noqa: F401  (registers on import)


# 119.4: the spec section 3 capabilities each adapter supplies, as control
# evidence read from stored integration data (status per models.sources
# CAPABILITY_STATUSES). "partial" = only some of the capability's facts are
# stored (each adapter's `reads` text says which).
ADAPTER_CAPABILITIES = {
    'identity_local': {'identity_protection': 'partial', 'mfa_coverage': 'partial'},
    'cloud_local': {'cloud_applications': 'partial'},
    'endpoint_local': {'device_inventory': 'partial', 'patch_status': 'partial', 'endpoint_protection': 'partial',
                       'device_compliance': 'partial', 'security_alerts': 'partial'},
    'email_local': {'email_protection': 'partial'},
    'website_monitor': {'certificate_inventory': 'fully_implemented'},
    'prefill.backup': {'backup_protection': 'partial'},
    'prefill.monitoring': {'security_alerts': 'partial', 'active_incidents': 'partial'},
    'network_local': {'firewall_inventory': 'partial', 'firewall_config': 'partial', 'network_controls': 'partial'},
    'remote_access': {'installed_software': 'partial'},
    'customer360_security': {'dns_filtering': 'partial', 'web_filtering': 'partial', 'email_protection': 'partial'},
}

# Section 18's list. (name, adapter keys, state, note). An empty key list is a
# planned adapter: Clientst0r stores no data from that source, so nothing is
# observed and the controls stay manual (never a fabricated observation).
SECTION_18 = (
    ('Rem0te', ('endpoint_local', 'prefill.monitoring', 'remote_access'), STATE_AVAILABLE,
     'Read as an RMM provider (devices, agent check-in, software inventory) from the stored RMM sync.'),
    ('OPNMGR', (), STATE_PLANNED, 'Clientst0r stores no OPNMGR data; firewall controls stay manual or come from '
                                  'network configuration backups.'),
    ('m0nitor', (), STATE_PLANNED, 'Clientst0r stores no m0nitor data.'),
    ('Microsoft 365', ('identity_local', 'cloud_local', 'email_local'), STATE_AVAILABLE,
     'Conditional access, MFA coverage, Secure Score and domain records from the stored Microsoft 365 sync.'),
    ('Microsoft Entra', ('identity_local', 'endpoint_local'), STATE_AVAILABLE,
     'Conditional access policies and Entra device compliance from the stored Microsoft 365 sync.'),
    ('Microsoft Intune', ('endpoint_local',), STATE_AVAILABLE,
     'Device management connection (Intune provider): enrollment, compliance and encryption.'),
    ('Microsoft Defender', ('prefill.monitoring', 'endpoint_local'), STATE_PARTIAL,
     'Security vendor connection health and open detections; per-device protection state is not stored.'),
    ('SentinelOne', ('prefill.monitoring', 'endpoint_local'), STATE_PARTIAL,
     'Security vendor connection health and open detections; per-device protection state is not stored.'),
    ('NinjaOne', ('endpoint_local', 'prefill.monitoring', 'remote_access'), STATE_AVAILABLE,
     'RMM provider: devices, check-in, patch facts and software inventory from the stored RMM sync.'),
    ('Other RMM platforms', ('endpoint_local', 'prefill.monitoring', 'remote_access'), STATE_AVAILABLE,
     'Every RMM provider Clientst0r syncs (Atera, ConnectWise Automate, Datto RMM, NinjaOne, Rem0te, Tactical RMM).'),
    ('Other EDR platforms', ('prefill.monitoring', 'endpoint_local'), STATE_PARTIAL,
     'Security vendor connections (connection health) and open security alerts; Datto RMM antivirus state.'),
    ('Firewall management platforms', ('prefill.monitoring', 'network_local', 'prefill.backup'), STATE_PARTIAL,
     'Firewall vendor connections, network configuration backups and UniFi controller data.'),
    ('DNS filtering platforms', ('customer360_security',), STATE_PARTIAL,
     'No DNS filtering integration exists; only the documented Customer 360 security profile state is read.'),
    ('Secure web gateways', (), STATE_PLANNED, 'Clientst0r stores no secure web gateway data.'),
    ('Email security providers', ('email_local',), STATE_PARTIAL,
     'Domain records (SPF, DKIM, DMARC, MTA-STS) only; no e-mail security provider integration exists.'),
    ('Backup platforms', ('prefill.backup', 'prefill.monitoring'), STATE_AVAILABLE,
     'Backup monitoring (Proxmox Backup Server, Comet, Veeam, restic, Borg, Kopia): jobs, connections, restore tests.'),
    ('Vulnerability management platforms', (), STATE_PLANNED,
     'No vulnerability scanner integration stores findings; correlation of recorded vulnerabilities is 118.25.'),
    ('SIEM and SOC platforms', ('prefill.monitoring',), STATE_PARTIAL,
     'SIEM webhook endpoints (last event received); no SOC case data is stored.'),
    ('Future WAF integrations', (), STATE_PLANNED, 'No WAF integration exists.'),
    ('Website and certificate monitors', ('website_monitor',), STATE_AVAILABLE,
     'Website monitor certificate checks for the linked external services.'),
    ('Customer 360 security profile', ('customer360_security',), STATE_AVAILABLE,
     'Documented and verified state of each security profile area (a Clientst0r record, not an integration).'),
)
