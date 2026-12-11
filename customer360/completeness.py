"""Documentation completeness of the Customer 360 profile (116.21 / 116.22).

Shared by the health signals (customer360.health_signals, one client) and the
readiness requirement kinds (readiness.c360, many customers at once):

* ``record_states(org_ids, keys=None, now=None)`` — every live, table-backed
  verifiable record of the given customers with its verification state:
  verified / stale / pending / unknown / missing / not_applicable. One query
  per verifiable model plus one for the verification rows, whatever the
  number of customers or records.
* ``profile_areas(client)`` — which profile areas are documented.

Unknown is never verified: a record without a verification row is "unknown".
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from django.utils import timezone

VERIFIED = 'verified'
STALE = 'stale'
STATE_LABELS = {
    VERIFIED: 'verified',
    STALE: 'verification overdue',
    'pending': 'pending verification',
    'unknown': 'never verified',
    'missing': 'marked missing',
    'not_applicable': 'not applicable',
}

# Verifiable record (verification key) -> customer page tab that shows it.
RECORD_TABS = {
    'customer360.customerprofile': 'profile',
    'customer360.contactrole': 'roles',
    'customer360.locationfacility': 'locations',
    'customer360.directoryenvironment': 'infrastructure',
    'customer360.vpnconnection': 'infrastructure',
    'customer360.dhcpscope': 'infrastructure',
    'customer360.hagroup': 'infrastructure',
    'customer360.cloudservice': 'cloud',
    'customer360.businessapplication': 'cloud',
    'customer360.securitycontrol': 'security',
    'customer360.backupplan': 'backup',
    'customer360.disasterrecoveryplan': 'backup',
    'customer360.supportpolicy': 'policy',
    'customer360.customerhostname': 'domains',
    'customer360.hostingservice': 'domains',
    'customer360.phonesystem': 'phone',
    'customer360.phonenumber': 'phone',
    'customer360.phonetrunk': 'phone',
    'customer360.accesscontrolsystem': 'physicalsecurity',
    'customer360.videosurveillancesystem': 'physicalsecurity',
    'customer360.intrusionalarmsystem': 'physicalsecurity',
    'customer360.customerdomain': 'domains',
    'customer360.customervendoraccount': 'vendors',
}

# Related rows a record's label reads (so labelling never queries per record).
_LABEL_RELATED = {
    'customer360.customerprofile': ('organization',),
    'customer360.contactrole': ('contact',),
    'customer360.locationfacility': ('location',),
    'customer360.businessapplication': ('service',),
    'customer360.supportpolicy': ('organization',),    # str() names the customer
    'customer360.customervendoraccount': ('vendor',),
}


def tab_url(org_or_id, tab):
    from django.urls import reverse
    pk = getattr(org_or_id, 'pk', org_or_id)
    return reverse('accounts:organization_detail', args=[pk]) + f'?tab={tab}'


def record_url(org_id, key):
    return tab_url(org_id, RECORD_TABS.get(key, 'profile'))


def org_path(model):
    """The lookup from `model` to its customer, or None."""
    names = {f.name for f in model._meta.get_fields()}
    if 'organization' in names:
        return 'organization'
    if 'service' in names:
        return 'service__organization'
    return None


def live_records(model, org_ids):
    """Current (not archived, active, current version) records of these customers."""
    path = org_path(model)
    if path is None:
        return None
    names = {f.name for f in model._meta.get_fields()}
    qs = model._default_manager.filter(**{f'{path}_id__in': list(org_ids)})
    if 'archived' in names:
        qs = qs.filter(archived=False)
    if 'is_archived' in names:
        qs = qs.filter(is_archived=False)
    if 'is_active' in names:
        qs = qs.filter(is_active=True)
    if 'is_current' in names:
        qs = qs.filter(is_current=True)     # versioned records (support policy): superseded versions are history
    return qs


def verifiable_choices():
    """(key, label) of the table-backed verifiable record kinds."""
    from .verification import registered
    return sorted(((k, r.label) for k, r in registered().items() if r.adapter is None), key=lambda x: x[1])


@dataclass
class RecordState:
    key: str
    label: str            # the record kind, e.g. "Backup plan"
    obj: object
    org_id: int
    state: str
    row: object = None

    @property
    def state_label(self):
        return STATE_LABELS.get(self.state, self.state)

    @property
    def note(self):
        if self.state == STALE and self.row is not None:
            return f'{self.state_label} (last verified {self.row.last_verified_at:%Y-%m-%d})'
        if self.state == VERIFIED and self.row is not None:
            return f'verified {self.row.last_verified_at:%Y-%m-%d}'
        return self.state_label

    @property
    def url(self):
        return record_url(self.org_id, self.key)


def record_states(org_ids, keys=None, now=None):
    """{org_id: [RecordState]} for the table-backed verifiable records of
    `org_ids` (only the record kinds in `keys`, when given)."""
    from django.contrib.contenttypes.models import ContentType

    from .models import RecordVerification as RV
    from .verification import registered, row_is_stale
    now = now or timezone.now()
    org_ids = list(org_ids)
    out = defaultdict(list)
    if not org_ids:
        return out
    regs = {k: r for k, r in registered().items() if r.adapter is None and (keys is None or k in keys)}
    objs = {}
    for key, reg in regs.items():
        qs = live_records(reg.model, org_ids)
        if qs is None:
            continue
        rel = _LABEL_RELATED.get(key)
        if rel:
            qs = qs.select_related(*rel)
        path = org_path(reg.model)
        for obj in qs.order_by('pk'):
            org_id = obj.organization_id if path == 'organization' else obj.service.organization_id
            objs[(key, obj.pk)] = (reg, obj, org_id)
    if not objs:
        return out
    cts = ContentType.objects.get_for_models(*[r.model for r in regs.values()])
    ct_ids = {ct.pk: f'{ct.app_label}.{ct.model}' for ct in cts.values()}
    rows = {}
    for row in RV.objects.filter(organization_id__in=org_ids, content_type_id__in=list(ct_ids)):
        rows[(ct_ids[row.content_type_id], row.object_id)] = row
    for (key, pk), (reg, obj, org_id) in objs.items():
        row = rows.get((key, pk))
        if row is None:
            state = RV.STATUS_UNKNOWN
        elif row.status == RV.STATUS_VERIFIED:
            state = STALE if row_is_stale(row, now, key=key) else VERIFIED
        else:
            state = row.status
        out[org_id].append(RecordState(key=key, label=reg.label, obj=obj, org_id=org_id, state=state, row=row))
    return out


def profile_areas(client):
    """[(key, label, tab, state)] with state True (documented), False
    (missing) or None (does not apply). A fixed number of queries."""
    from locations.models import WAN, Location

    from .models import (AccessControlSystem, BackupPlan, CloudService, ContactRole, CustomerDomain,
                         CustomerProfile, CustomerVendorAccount, DisasterRecoveryPlan, LocationFacility,
                         SecurityControl)

    prof = CustomerProfile.objects.filter(organization=client).first()
    has_profile = bool(prof and (prof.industry or prof.business_type or prof.employee_count is not None
                                 or prof.special_instructions))
    roles = set(ContactRole.objects.filter(organization=client).values_list('role', flat=True).distinct())
    loc_ids = set(Location.objects.filter(organization=client).exclude(status__in=('inactive', 'closed'))
                  .values_list('pk', flat=True))
    fac_ids = set(LocationFacility.objects.filter(organization=client, location_id__in=loc_ids)
                  .values_list('location_id', flat=True)) if loc_ids else set()
    wans = list(WAN.objects.filter(organization=client, status__in=('active', 'down', 'maintenance'))
                .values_list('vendor_account_id', 'vendor_account__archived'))
    # 116.39: badge procedures are part of onboarding and offboarding; the area
    # applies only to customers with an access control system recorded.
    badge = list(AccessControlSystem.objects.filter(organization=client)
                 .values_list('provisioning_procedure', 'deprovisioning_procedure'))
    return [
        ('profile', 'Customer profile (industry, business type, size or instructions)', 'profile', has_profile),
        ('roles', 'IT decision maker and emergency contact roles', 'roles',
         {ContactRole.DECISION_MAKER, ContactRole.EMERGENCY} <= roles),
        ('domains', 'Domains', 'domains',
         CustomerDomain.objects.filter(organization=client, is_archived=False).exists()),
        ('vendors', 'Vendor accounts', 'vendors',
         CustomerVendorAccount.objects.filter(organization=client, archived=False, is_active=True).exists()),
        ('facilities', 'Facility details for every active location', 'locations',
         (loc_ids <= fac_ids) if loc_ids else None),
        ('isp', 'ISP account for every WAN circuit', 'locations',
         all(vid and not archived for vid, archived in wans) if wans else None),
        ('cloud', 'Cloud services', 'cloud',
         CloudService.objects.filter(organization=client, archived=False, is_active=True).exists()),
        ('backup_plan', 'Backup plan', 'backup',
         BackupPlan.objects.filter(organization=client, is_active=True).exists()),
        ('dr_plan', 'Disaster recovery plan', 'backup',
         DisasterRecoveryPlan.objects.filter(organization=client, is_active=True).exists()),
        ('security', 'Security requirements recorded', 'security',
         SecurityControl.objects.filter(organization=client).exclude(requirement=SecurityControl.REQ_UNKNOWN)
         .exists()),
        ('badges', 'Badge provisioning and deprovisioning for every access control system', 'physicalsecurity',
         all((p or '').strip() and (d or '').strip() for p, d in badge) if badge else None),
    ]
