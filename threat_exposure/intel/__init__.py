"""Threat intelligence (118.25 correlation, Phase 119 advisory processing).

119.9 turned the 118.25 module `threat_exposure/intel.py` into this package.
Every name it exposed is re-exported here, so `from threat_exposure import
intel`, `from .intel import engine_matches` and `intel.correlate_org(...)` keep
working unchanged.

    correlation  the 118.25 correlation, engine hook, technician actions and
                 local advisory store (moved unchanged; 119.10 replaces the
                 correlation body)
    store        ingest(source, records) -> IngestResult: the one write path for
                 every feed (119.9)
    merge        multi-source merge into threats, provenance, CVE-assignment
                 merge, withdrawal of matches (119.9)
    revisions    material-change detection and the revision diff (119.9)
"""
from .correlation import (  # noqa: F401  (118.25 public names, re-exported)
    AFFECTED, IMPORT_FIELDS, MANAGE_PERM, MAX_IMPORT_BYTES, MAX_IMPORT_ROWS, NEW_ADVISORY_DAYS, OPEN_STATUSES,
    RMM_STALE_DAYS, SEVERITY_FROM_VULN, STATUS_TONE, STORE_PERM, SWITCH, VIEW_PERM, AdvisoryMatch_update,
    clean_references, clear_manual_status, correlate_all, correlate_org, customers_to_correlate, enabled, engine_matches,
    evaluate, import_file, import_vulnerabilities, inventory, new_advisory_matches, norm, parse_import, parse_version,
    raise_finding, set_manual_status, validate_ranges, version_affected,
)
from .correlation import _advisories_for, _cmp, _satisfies, _vendor_state  # noqa: F401  (used by tests / helpers)
from .store import (  # noqa: F401  (119.9)
    IngestResult, changed_threat_ids_since, ingest, material_change, on_material_change,
)
