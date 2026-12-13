"""116.20 technology lifecycle findings, computed from the asset record.

Nothing is stored: each finding is worked out from the existing asset fields
with the existing asset logic, the same way the customer operations page
(core.customer_ops.assets_section) and the asset lifecycle report
(reports.views.asset_lifecycle_report, ``Asset.lifecycle_score``) do:

* end of life — ``Asset.get_end_of_life_date()`` (the vendor's announced
  date, otherwise purchase date + expected lifespan); passed, or within
  core.customer_ops.EOL_WINDOW_DAYS;
* end of support — ``vendor_end_of_support`` in the past;
* warranty — ``warranty_expiry`` passed, or within
  core.customer_ops.WARRANTY_WINDOW_DAYS;
* age — when the asset has no end-of-life date and age warnings are on
  (Settings: ``asset_age_warnings_enabled`` / ``asset_age_critical_years``),
  as on the customer operations page;
* unsupported operating system — ``os_name`` / ``os_version`` naming a
  release whose publisher's end of support has passed (OS_END_OF_SUPPORT, the
  only data this module adds, also lists current releases with their future
  date; only a date already passed raises a finding, which says which release
  and since when).

Assets already replaced (``replaced_by`` set) raise no findings. Each finding
carries the asset's lifecycle report score for ordering and the report link.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from django.db.models import Q
from django.utils import timezone

KIND_LABELS = {
    'end_of_life': 'End of life',
    'end_of_life_soon': 'End of life approaching',
    'end_of_support': 'Out of vendor support',
    'warranty_expired': 'Warranty expired',
    'warranty_expiring': 'Warranty expiring',
    'unsupported_os': 'Unsupported operating system',
    'age': 'Age',
}
KINDS = tuple(KIND_LABELS)
_SEVERITY_RANK = {'danger': 0, 'warning': 1, 'info': 2}

# Operating system releases with their publisher's published end-of-support
# date — releases already past it and current releases with a fixed date.
# (pattern over "os_name os_version", lower case; label; end of support)
# Windows: end of extended support. Ubuntu: end of standard support (not
# Ubuntu Pro / ESM). Debian: end of Debian LTS. CentOS: end of life.
# macOS has no published end-of-support policy and stays "unknown".
# Windows 11 ends per feature version and edition: see WINDOWS_11_SERVICING.
# The first matching pattern wins, so a more specific pattern (2012 R2)
# precedes a less specific one (2012).
OS_END_OF_SUPPORT = (
    (r'windows\s+xp\b', 'Windows XP', date(2014, 4, 8)),
    (r'windows\s+vista\b', 'Windows Vista', date(2017, 4, 11)),
    (r'windows\s+7\b', 'Windows 7', date(2020, 1, 14)),
    (r'windows\s+8\.1\b', 'Windows 8.1', date(2023, 1, 10)),
    (r'windows\s+8\b(?!\.)', 'Windows 8', date(2016, 1, 12)),
    # Not "Windows 10.0.17763": that is the NT kernel version every release
    # since Windows 10 reports (Server 2016-2025, Windows 11), not Windows 10.
    (r'windows\s+10\b(?!\.\d)', 'Windows 10', date(2025, 10, 14)),
    (r'windows\s+server\s+2003\b', 'Windows Server 2003', date(2015, 7, 14)),
    (r'windows\s+server\s+2008\b', 'Windows Server 2008', date(2020, 1, 14)),
    (r'windows\s+server\s+2012\s*r2\b', 'Windows Server 2012 R2', date(2023, 10, 10)),
    (r'windows\s+server\s+2012\b', 'Windows Server 2012', date(2023, 10, 10)),
    (r'windows\s+server\s+2016\b', 'Windows Server 2016', date(2027, 1, 12)),
    (r'windows\s+server\s+2019\b', 'Windows Server 2019', date(2029, 1, 9)),
    (r'windows\s+server\s+2022\b', 'Windows Server 2022', date(2031, 10, 14)),
    (r'windows\s+server\s+2025\b', 'Windows Server 2025', date(2034, 10, 10)),
    (r'ubuntu\D*14\.04\b', 'Ubuntu 14.04', date(2019, 4, 30)),
    (r'ubuntu\D*16\.04\b', 'Ubuntu 16.04', date(2021, 4, 30)),
    (r'ubuntu\D*18\.04\b', 'Ubuntu 18.04', date(2023, 5, 31)),
    (r'ubuntu\D*20\.04\b', 'Ubuntu 20.04', date(2025, 5, 31)),
    (r'ubuntu\D*22\.04\b', 'Ubuntu 22.04', date(2027, 4, 30)),
    (r'ubuntu\D*24\.04\b', 'Ubuntu 24.04', date(2029, 4, 30)),
    (r'centos\D*6(?:\.\d+)?\b', 'CentOS 6', date(2020, 11, 30)),
    (r'centos\D*7(?:\.\d+)?\b', 'CentOS 7', date(2024, 6, 30)),
    (r'centos\D*8(?:\.\d+)?\b', 'CentOS 8', date(2021, 12, 31)),
    (r'debian\D*9(?:\.\d+)?\b', 'Debian 9', date(2022, 6, 30)),
    (r'debian\D*10(?:\.\d+)?\b', 'Debian 10', date(2024, 6, 30)),
    (r'debian\D*11(?:\.\d+)?\b', 'Debian 11', date(2026, 8, 31)),
    (r'debian\D*12(?:\.\d+)?\b', 'Debian 12', date(2028, 6, 30)),
)
_OS_PATTERNS = tuple((re.compile(p), label, end) for p, label, end in OS_END_OF_SUPPORT)

# Windows 11 end of servicing per feature version (Microsoft lifecycle,
# second-Tuesday dates): (version, build, Home/Pro end, Enterprise/Education end).
# Home, Pro, Pro Education and Pro for Workstations get 24 months; Enterprise,
# Education and IoT Enterprise 36. A Windows 11 asset matches only when both
# its feature version (e.g. "23H2", or the build "10.0.22631") and its edition
# are in the OS text; anything else (unknown build, no edition, LTSC) stays
# unknown, never healthy.
WINDOWS_11_SERVICING = (
    ('21H2', 22000, date(2023, 10, 10), date(2024, 10, 8)),
    ('22H2', 22621, date(2024, 10, 8), date(2025, 10, 14)),
    ('23H2', 22631, date(2025, 11, 11), date(2026, 11, 10)),
    ('24H2', 26100, date(2026, 10, 13), date(2027, 10, 12)),
    ('25H2', 26200, date(2027, 10, 12), date(2028, 10, 10)),
)
_W11 = re.compile(r'windows\s+11\b')
_W11_LTSC = re.compile(r'\bltsc\b|\bltsb\b')
_W11_BUILD = re.compile(r'(?:\b10\.0\.|\bbuild\s*|\bos build\s*|^|\s)(2\d{4})(?:\.\d+)?\b')
_W11_VERSION = re.compile(r'\b(2\dh[12])\b')
# Order matters: "pro education" before "education", "enterprise" before "pro".
_W11_EDITIONS = (
    (re.compile(r'\bpro\s+education\b'), 'Pro Education', 0),
    (re.compile(r'\bpro\s+for\s+workstations\b'), 'Pro for Workstations', 0),
    (re.compile(r'\benterprise\b'), 'Enterprise', 1),
    (re.compile(r'\beducation\b'), 'Education', 1),
    (re.compile(r'\bpro(?:fessional)?\b'), 'Pro', 0),
    (re.compile(r'\bhome\b'), 'Home', 0),
)


def windows11_release(text):
    """(label, end of servicing) for Windows 11 OS text naming a known feature
    version and edition, else None."""
    if not _W11.search(text) or _W11_LTSC.search(text):
        return None
    row = None
    m = _W11_VERSION.search(text)
    if m:
        row = next((r for r in WINDOWS_11_SERVICING if r[0].lower() == m.group(1)), None)
    if row is None:
        for b in _W11_BUILD.findall(text):
            row = next((r for r in WINDOWS_11_SERVICING if r[1] == int(b)), None)
            if row:
                break
    if row is None:
        return None
    for pattern, edition, long_term in _W11_EDITIONS:
        if pattern.search(text):
            return f'Windows 11 {row[0]} ({edition})', row[3] if long_term else row[2]
    return None

ASSET_FIELDS = ('id', 'organization_id', 'name', 'asset_type', 'purchase_date', 'lifespan_years',
                'vendor_end_of_life', 'vendor_end_of_support', 'warranty_expiry', 'os_name', 'os_version',
                'firmware_version', 'firmware_latest', 'replaced_by_id')


@dataclass
class Finding:
    kind: str
    asset: object
    severity: str
    detail: str
    when: object = None
    score: dict = field(default_factory=dict)

    @property
    def label(self):
        return KIND_LABELS[self.kind]

    @property
    def key(self):
        return f'{self.kind}:{self.asset.pk}'


def os_release(asset):
    """(label, end of support) of the OS_END_OF_SUPPORT release the asset's
    os_name / os_version names — past or future date — or None when it names
    none of them (no OS text, or a release this table does not know)."""
    text = f'{asset.os_name or ""} {asset.os_version or ""}'.lower().strip()
    if not text:
        return None
    for pattern, label, end in _OS_PATTERNS:
        if pattern.search(text):
            return label, end
    return windows11_release(text)


def unsupported_os(asset, today=None):
    """(label, end of support) when the asset runs a release past its end of
    support, otherwise None."""
    hit = os_release(asset)
    if hit is None:
        return None
    today = today or timezone.localdate()
    return hit if hit[1] < today else None


def _settings():
    from core.models import SystemSetting
    return SystemSetting.get_settings_for_request()  # read once per request


def asset_findings(asset, today=None, settings=None):
    """Lifecycle findings of one asset (empty for a replaced asset)."""
    from core.customer_ops import EOL_WINDOW_DAYS, WARRANTY_WINDOW_DAYS
    if getattr(asset, 'replaced_by_id', None):
        return []
    today = today or timezone.localdate()
    settings = settings or _settings()
    out = []

    def add(kind, severity, detail, when):
        out.append(Finding(kind, asset, severity, detail, when))

    eol = asset.get_end_of_life_date()
    if eol:
        days = (eol - today).days
        label = 'End of life' if asset.vendor_end_of_life else 'Estimated end of life'
        if days < 0:
            add('end_of_life', 'danger', f'{label} {eol:%Y-%m-%d} (passed)', eol)
        elif days <= EOL_WINDOW_DAYS:
            add('end_of_life_soon', 'warning', f'{label} in {days} day(s) ({eol:%Y-%m-%d})', eol)
    elif settings.asset_age_warnings_enabled and asset.purchase_date:
        critical = settings.asset_age_critical_years or 5
        age = (today - asset.purchase_date).days / 365.25
        if age >= critical:
            add('age', 'warning', f'{age:.1f} years old (critical age {critical})', asset.purchase_date)
    if asset.vendor_end_of_support and asset.vendor_end_of_support < today:
        add('end_of_support', 'danger', f'Out of vendor support since {asset.vendor_end_of_support:%Y-%m-%d}',
            asset.vendor_end_of_support)
    if asset.warranty_expiry:
        days = (asset.warranty_expiry - today).days
        if days < 0:
            add('warranty_expired', 'danger', f'Warranty expired {asset.warranty_expiry:%Y-%m-%d}',
                asset.warranty_expiry)
        elif days <= WARRANTY_WINDOW_DAYS:
            add('warranty_expiring', 'warning', f'Warranty ends in {days} day(s) ({asset.warranty_expiry:%Y-%m-%d})',
                asset.warranty_expiry)
    os_hit = unsupported_os(asset, today)
    if os_hit:
        add('unsupported_os', 'danger', f'{os_hit[0]} — publisher support ended {os_hit[1]:%Y-%m-%d}', os_hit[1])
    if out:
        score = asset.lifecycle_score()
        for f in out:
            f.score = score
    return out


def candidate_assets(org):
    """The customer's assets that can raise a finding (one query when listed)."""
    from assets.models import Asset
    q = (Q(warranty_expiry__isnull=False) | Q(vendor_end_of_life__isnull=False)
         | Q(vendor_end_of_support__isnull=False) | Q(purchase_date__isnull=False) | ~Q(os_name=''))
    return (Asset.objects.filter(organization=org, replaced_by__isnull=True).filter(q)
            .only(*ASSET_FIELDS).order_by('name'))


def findings_for(org, limit=None, today=None):
    """(findings, truncated): every finding for the customer's assets, worst
    first. `limit` caps the assets scanned (core.customer_ops.ASSET_SCAN_LIMIT
    by default)."""
    from core.customer_ops import ASSET_SCAN_LIMIT
    limit = limit or ASSET_SCAN_LIMIT
    rows = list(candidate_assets(org)[:limit + 1])
    truncated = len(rows) > limit
    today = today or timezone.localdate()
    settings = _settings()
    out = []
    for a in rows[:limit]:
        out.extend(asset_findings(a, today, settings))
    out.sort(key=lambda f: (_SEVERITY_RANK.get(f.severity, 9), f.when or date.max, f.asset.name))
    return out, truncated


def find(org, kind, asset_id, today=None):
    """The finding `kind` of the customer's asset `asset_id`, or None."""
    if kind not in KIND_LABELS:
        return None
    asset = candidate_assets(org).filter(pk=asset_id).first()
    if asset is None:
        return None
    return next((f for f in asset_findings(asset, today) if f.kind == kind), None)


def summary(findings):
    counts = {}
    for f in findings:
        counts[f.kind] = counts.get(f.kind, 0) + 1
    return [{'kind': k, 'label': KIND_LABELS[k], 'count': counts[k]} for k in KINDS if k in counts]
