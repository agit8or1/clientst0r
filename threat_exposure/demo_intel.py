"""Synthetic threat intelligence demonstration (119.30, spec 27.01 and
27.37-27.39): seven invented customers whose technology reaches Clientst0r
through different paths, one synthetic advisory, and the real pipeline run
over them: inventory -> correlation -> scoring -> campaign -> report.

    Customer 1  manually documented internet-facing IIS service
    Customer 2  IIS reported by a NinjaOne RMM connection
    Customer 3  IIS reported by a Datto RMM connection
    Customer 4  IIS reported by a Rem0te connection (an optional adapter like any other)
    Customer 5  IIS in a generic CSV inventory import (import builder, 119.20)
    Customer 6  an unaffected product only (nginx)
    Customer 7  IIS documented without a version (insufficient information)

Everything is invented and marked: customers are named "Demo TI ..." with a
"DEMO CLIENT" description, RMM connections point at `.example.invalid` hosts
with sync off and no credential, the intelligence source is a disabled
custom source on an `.example.invalid` URL, and the advisory id is
CVE-2099-0001 (a year no real CVE uses). Nothing is fetched, no RMM is called,
no AI is used and nothing is sent. The connections and devices are rows
written directly, the same rows a synchronization stores.

Used by `manage.py seed_threat_intel_demo` and by the end-to-end acceptance
test (threat_exposure/tests/test_ti_ops.py::MixedVendorAcceptanceTests), so
the demo is exactly what the test proves.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

PREFIX = 'Demo TI'
DESCRIPTION = ('DEMO CLIENT — invented data for the threat intelligence demonstration (seed_threat_intel_demo). '
               'Safe to delete.')
SOURCE_KEY = 'demo-synthetic-intel'
ADVISORY_ID = 'CVE-2099-0001'
IIS = 'Internet Information Services'
VULNERABLE = '10.0.20348.1'          # inside the synthetic affected range
FIXED = '10.0.20348.2300'

CUSTOMERS = (
    ('manual', 'Customer 1 · Manual documentation'),
    ('ninjaone', 'Customer 2 · NinjaOne'),
    ('datto_rmm', 'Customer 3 · Datto RMM'),
    ('rem0te', 'Customer 4 · Rem0te'),
    ('csv', 'Customer 5 · CSV import'),
    ('unaffected', 'Customer 6 · Unaffected product'),
    ('insufficient', 'Customer 7 · Insufficient information'),
)
CSV_HEADER = (b'customer_name,device_hostname,manufacturer,product_model,firmware,operating_system,build_number,'
              b'installed_apps,patch_status,security_status\n')


@dataclass
class Demo:
    orgs: dict = field(default_factory=dict)       # scenario key -> Organization
    source: object = None
    threat: object = None
    ingest: object = None
    campaign: object = None


def org_name(key):
    return f'{PREFIX} {dict(CUSTOMERS)[key]}'


def advisory_record(now=None):
    """The synthetic advisory as a feed record (the one ingest API, 119.9)."""
    from .feeds.base import FeedRecord
    return FeedRecord(kind='advisory', source_record_id=ADVISORY_ID, raw_ref='https://intel.example.invalid/demo',
                      payload={
                          'cve_ids': [ADVISORY_ID], 'title': 'Synthetic IIS request handling flaw (demonstration)',
                          'description': 'Invented advisory for the threat intelligence demonstration. A crafted '
                                         'request to an affected Internet Information Services build allows remote '
                                         'code execution.',
                          'cvss_score': '9.8', 'cvss_version': '3.1',
                          'cvss_vector': 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H',
                          'references': ['https://intel.example.invalid/demo/CVE-2099-0001'],
                          'affected': [{'vendor': 'Microsoft', 'product': IIS,
                                        'version_ranges': [{'introduced': '10.0', 'fixed': FIXED}]}]})


def _org(key):
    from core.models import Organization
    name = org_name(key)
    org = Organization.objects.filter(name=name).first()
    if org is not None:
        if not (org.description or '').startswith('DEMO CLIENT'):
            raise ValueError(f'An organization named {name} exists and is not the demo; refusing to touch it.')
        return org
    from django.utils.text import slugify
    return Organization.objects.create(name=name, slug=slugify(name)[:50], description=DESCRIPTION)


def _rmm(org, provider, now):
    from integrations.models import RMMConnection, RMMDevice, RMMSoftware
    # A row only: an invented host and sync off, so the scheduler never tries to reach it.
    conn, _ = RMMConnection.objects.get_or_create(
        organization=org, provider_type=provider, name=f'Demo {provider}',
        defaults={'base_url': f'https://{provider.replace("_", "-")}.example.invalid', 'last_sync_status': 'success',
                  'last_sync_at': now, 'sync_enabled': False})
    dev, _ = RMMDevice.objects.get_or_create(organization=org, connection=conn, external_id='demo-web01',
                                             defaults={'device_name': 'DEMO-WEB01', 'os_version': 'Windows Server 2022'})
    RMMSoftware.objects.get_or_create(organization=org, connection=conn, device=dev, name=IIS,
                                      defaults={'vendor': 'Microsoft', 'version': VULNERABLE})
    return conn


def _service(org, name, version, internet=True):
    from .models import ExternalService
    from .vocab import C
    svc, _ = ExternalService.objects.get_or_create(
        organization=org, name=name,
        defaults={'app_version': version, 'os_name': 'Windows Server 2022' if 'Internet' in name else 'Ubuntu',
                  'exposure': C.EXPOSURE_INTERNET_FACING if internet else C.EXPOSURE_INTERNAL})
    return svc


def _csv_import(org, now):
    """IIS in a generic device inventory file through the import builder."""
    from .connectors import files as F
    from .connectors import mapping as M
    from .models import ConnectorDefinition, MappingTemplate
    data = CSV_HEADER + (f'Demo,DEMO-IIS01,Dell,PowerEdge R650,2.1.0,Windows Server 2022,20348,'
                         f'"{IIS} {VULNERABLE}",Up to date,Protected\n').encode()
    parsed = F.read_upload('demo-inventory.csv', data)
    tpl = MappingTemplate.objects.get(key='generic-device-inventory')
    mapping = M.validate(tpl.mapping, parsed.headers)
    rules = M.validate_customer_rules({'mode': 'fixed', 'organization_id': org.pk}, None)
    ev = M.evaluate(parsed, mapping, rules, 'none', None, now=now)
    conn, _ = ConnectorDefinition.objects.get_or_create(key='demo-csv', defaults={
        'name': 'Demo CSV inventory', 'kind': 'file', 'enabled': False})
    return F.commit_inventory(conn, ev.facts_by_org, now, label='Import: Demo CSV inventory')


def build_inventory(now=None):
    """Customers and their technology records (idempotent)."""
    now = now or timezone.now()
    demo = Demo()
    with transaction.atomic():
        for key, _label in CUSTOMERS:
            demo.orgs[key] = _org(key)
        _service(demo.orgs['manual'], f'{IIS} (client portal)', VULNERABLE)
        for key in ('ninjaone', 'datto_rmm', 'rem0te'):
            _rmm(demo.orgs[key], key, now)
        _service(demo.orgs['unaffected'], 'nginx', '1.24.0')
        _service(demo.orgs['insufficient'], IIS, '')
    _csv_import(demo.orgs['csv'], now)
    return demo


def ensure_source():
    from .models import IntelSource
    src, _ = IntelSource.objects.get_or_create(key=SOURCE_KEY, defaults={
        'label': 'Demo synthetic advisories', 'kind': 'custom', 'url': 'https://intel.example.invalid/demo',
        'enabled': False, 'note': 'Invented advisories for the demonstration; never fetched.'})
    return src


def run_pipeline(demo, user, now=None):
    """inventory -> advisory -> correlation -> scoring -> campaign. Returns demo."""
    from . import intel, recalc, ti_impact
    from .catalog import resolver
    from .intel.affected import resolve_pending
    from .inventory import runner
    from .models import Threat
    from .workflows import campaigns
    now = now or timezone.now()
    org_ids = [o.pk for o in demo.orgs.values()]
    runner.run(lambda *_a, **_k: None, full=True, org_ids=org_ids, now=now)
    demo.source = ensure_source()
    demo.ingest = intel.ingest(demo.source, [advisory_record(now)], now=now)
    demo.threat = Threat.objects.get(canonical_key=ADVISORY_ID)
    resolver.invalidate()
    resolve_pending(now=now)        # the correlation task identifies advisory products in the catalog first
    for org in demo.orgs.values():
        ti_impact.correlate_customer(org, now=now)
        recalc.recalculate(org, force=True, user=user)
    from .models import RemediationCampaign
    demo.campaign = RemediationCampaign.objects.filter(threat=demo.threat).order_by('pk').first()
    if demo.campaign is None:
        demo.campaign = campaigns.create(
            user, demo.threat, priority='high', deadline=(now + timedelta(days=14)).date(),
            instructions=f'Update {IIS} to {FIXED} or later and verify the build.',
            checklist=['Apply the vendor update', 'Confirm the installed build', 'Record the evidence'])
    else:
        campaigns.sync_targets(demo.campaign, user)
    return demo


def build(user, now=None):
    return run_pipeline(build_inventory(now), user, now)
