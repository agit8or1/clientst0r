"""119.7 registration: the ecosystem, vendor and CERT feed fetchers and the
record stores they need, called once from ThreatExposureConfig.ready().

Fetchers (sources.registry, by IntelSource key; built-in definitions in
sources/builtin.py, all disabled until an administrator enables them):

    osv              feeds.osv.OsvConnector          OSV bulk ecosystem exports
    ghsa             feeds.ghsa.GhsaConnector        GitHub Advisory Database REST
    msrc             feeds.msrc.MsrcConnector        MSRC CSAF + CVRF supersedence
    csaf_redhat      feeds.csaf.CsafConnector        Red Hat CSAF
    csaf_siemens     feeds.csaf.CsafConnector        Siemens ProductCERT CSAF
    csaf             feeds.csaf.CsafConnector        any CSAF provider (custom source,
                                                     checkpoint['fetcher'] = 'csaf')
    cert_eu          feeds.certeu.AdvisoryRssConnector  CERT-EU RSS
    cisa_advisories  feeds.certeu.AdvisoryRssConnector  CISA advisories RSS
    fortiguard_psirt feeds.certeu.AdvisoryRssConnector  FortiGuard PSIRT RSS
    advisory_rss     feeds.certeu.AdvisoryRssConnector  any advisory RSS / Atom (custom)
    certcc           feeds.certcc.CertCcConnector    CERT/CC Vulnerability Notes
    endoflife_date   feeds.lifecycle.EndOfLifeConnector endoflife.date lifecycle

Sinks: `lifecycle` and `supersedence` (feeds.lifecycle, the 119.3 catalog
stores). `advisory` / `threat_signal` go to intel.store.ingest (119.9); they
are registered here only when no other package has registered them, so the
119.6 registration (if any) is kept.
"""
from __future__ import annotations


def ingest_sink(source, records, run=None):
    """sources.registry sink over intel.store.ingest -> (new, updated,
    failed). Records of a batch that could not be committed count as
    failed and the reason goes on the fetch run."""
    from ..intel.store import ingest
    res = ingest(source, records, fetch_run=run)
    uncommitted = max(0, res.records_in - res.committed) if not res.ok else 0
    if not res.ok and run is not None:
        run.error = (run.error + ' ' + res.error).strip()[:2000]
    return res.new, res.updated, res.failed + uncommitted


def connectors():
    from .certcc import CertCcConnector
    from .certeu import AdvisoryRssConnector
    from .csaf import CsafConnector
    from .ghsa import GhsaConnector
    from .lifecycle import EndOfLifeConnector
    from .msrc import MsrcConnector
    from .osv import OsvConnector
    return (
        OsvConnector(), GhsaConnector(), MsrcConnector(),
        CsafConnector('csaf_redhat', 'Red Hat CSAF / VEX', vendor_hint='Red Hat'),
        CsafConnector('csaf_siemens', 'Siemens ProductCERT CSAF', vendor_hint='Siemens'),
        CsafConnector('csaf', 'CSAF provider'),
        AdvisoryRssConnector('cert_eu', 'CERT-EU security advisories'),
        AdvisoryRssConnector('cisa_advisories', 'CISA cybersecurity advisories'),
        AdvisoryRssConnector('fortiguard_psirt', 'FortiGuard PSIRT advisories', vendor='Fortinet'),
        AdvisoryRssConnector('advisory_rss', 'Advisory RSS / Atom feed'),
        CertCcConnector(), EndOfLifeConnector(),
    )


def register():
    from ..sources import registry
    from .lifecycle import store_lifecycle, store_supersedence
    for c in connectors():
        registry.register_fetcher(c)
    registry.register_sink('lifecycle', store_lifecycle)
    registry.register_sink('supersedence', store_supersedence)
    for kind in ('advisory', 'threat_signal'):
        if registry.sink_for(kind) is None:
            registry.register_sink(kind, ingest_sink)
