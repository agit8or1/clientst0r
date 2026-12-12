"""Internal network security (118.6, section 6): scopes, the protection
coverage matrix, control capture, website category policy rules and the
pre-fill from records Clientst0r already holds.

Everything here reads the local database only. Pre-fill never calls an
outside service: it reads what the integrations' own syncs stored (UniFi
controller data, netconfig configuration backups, firmware checks on assets)
and the network documentation (VLANs, subnets, the firewall asset). Values
keep their provenance (``integration_observed`` for synced data, ``manual``
for documentation), their source record and its sync time; a stale or
disconnected source never reads as healthy, and nothing is invented: where
nothing is known the control stays Unknown.

Pre-fill and derivations only write a control row that is absent, still
Unknown with no recorded answer, or was itself written by a pre-fill and not
touched by a person since. A technician's answer is never overwritten.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import access, audit, vocab

CATEGORY = 'internal_network'
GROUP_FILTERING = 'Internet and content filtering'
GROUP_INFRASTRUCTURE = 'Network infrastructure'
GROUP_SEGMENTATION = 'Network segmentation'
GROUPS = (GROUP_FILTERING, GROUP_INFRASTRUCTURE, GROUP_SEGMENTATION)

VIEW_PERM = 'threat_view_details'
EDIT_PERM = 'threat_edit_assessments'
VERIFY_PERM = 'threat_verify_controls'
SENSITIVE_PERM = 'threat_view_sensitive'

# Integration data older than this is shown as stale and passed to the engine
# with source_connected=False.
SYNC_STALE = timedelta(days=7)
BACKUP_FRESH = timedelta(days=30)

# --- matrix cells (section 6) ---------------------------------------------------------
CELL_LABELS = dict(vocab.COVERAGE_CELL_STATES)
CELL_SHORT = {
    'verified_effective': 'Verified', 'partial': 'Partial', 'monitoring_only': 'Monitoring',
    'missing': 'Missing', 'failed': 'Failed', 'unknown': 'Unknown', 'stale': 'Stale',
    'not_applicable': 'N/A',
}
CELL_BADGE = {
    'verified_effective': 'active', 'partial': 'info', 'monitoring_only': 'warn', 'missing': 'danger',
    'failed': 'danger', 'unknown': 'neutral', 'stale': 'warn', 'not_applicable': 'done',
}
CELL_ICON = {
    'verified_effective': 'fa-circle-check', 'partial': 'fa-circle-half-stroke', 'monitoring_only': 'fa-eye',
    'missing': 'fa-circle-xmark', 'failed': 'fa-triangle-exclamation', 'unknown': 'fa-circle-question',
    'stale': 'fa-clock', 'not_applicable': 'fa-minus',
}


# --- scopes ------------------------------------------------------------------------------

@dataclass
class NetScope:
    kind: str                 # customer / location / zone / remote_workers
    token: str                # URL token: customer, remote_workers, location-<id>, zone-<id>
    label: str
    location: object = None
    zone: object = None

    @property
    def scope_key(self):
        from .models.controls import scope_key_for
        return scope_key_for(self.kind, location_id=getattr(self.location, 'pk', None),
                             zone_id=getattr(self.zone, 'pk', None))

    @property
    def kind_label(self):
        return {'customer': 'Whole customer', 'location': 'Location', 'zone': 'Network / zone',
                'remote_workers': 'Remote workers'}[self.kind]

    def fields(self):
        return {'scope_kind': self.kind, 'location': self.location, 'zone': self.zone}


def customer_locations(org):
    from customer360.sites import customer_locations as _locs
    return _locs(org)


def customer_zones(org):
    from monitoring.models import VLAN
    return VLAN.objects.filter(organization=org).select_related('vlan_group').order_by('vlan_id', 'pk')


def _zone_label(vlan):
    group = f' ({vlan.vlan_group.name})' if vlan.vlan_group_id else ''
    return f'VLAN {vlan.vlan_id} {vlan.name}{group}'


def scope_columns(org, include_customer=False):
    cols = []
    if include_customer:
        cols.append(NetScope('customer', 'customer', 'Whole customer'))
    for loc in customer_locations(org):
        cols.append(NetScope('location', f'location-{loc.pk}', loc.name, location=loc))
    for vlan in customer_zones(org):
        cols.append(NetScope('zone', f'zone-{vlan.pk}', _zone_label(vlan), zone=vlan))
    cols.append(NetScope('remote_workers', 'remote_workers', 'Remote workers'))
    return cols


def parse_scope(org, token):
    """The scope named by a URL token, or ValidationError. A location or
    zone of another customer is refused (the views turn this into a 404)."""
    token = (token or '').strip()
    if token in ('customer', 'remote_workers'):
        return NetScope(token, token, 'Whole customer' if token == 'customer' else 'Remote workers')
    kind, _sep, raw = token.partition('-')
    if not raw.isdigit():
        raise ValidationError('Unknown scope.')
    if kind == 'location':
        loc = customer_locations(org).filter(pk=int(raw)).first()
        if loc is None:
            raise ValidationError('Unknown location.')
        return NetScope('location', token, loc.name, location=loc)
    if kind == 'zone':
        vlan = customer_zones(org).filter(pk=int(raw)).first()
        if vlan is None:
            raise ValidationError('Unknown network.')
        return NetScope('zone', token, _zone_label(vlan), zone=vlan)
    raise ValidationError('Unknown scope.')


def scope_for_row(row):
    """The NetScope of a stored control row or detail record."""
    if row.scope_kind == 'location' and row.location_id:
        return NetScope('location', f'location-{row.location_id}', row.location.name, location=row.location)
    if row.scope_kind == 'zone' and row.zone_id:
        return NetScope('zone', f'zone-{row.zone_id}', _zone_label(row.zone), zone=row.zone)
    if row.scope_kind == 'remote_workers':
        return NetScope('remote_workers', 'remote_workers', 'Remote workers')
    return NetScope('customer', 'customer', 'Whole customer')


# --- controls ----------------------------------------------------------------------------

def network_controls(group=None):
    from .models import ControlDefinition
    qs = ControlDefinition.objects.filter(category=CATEGORY, is_active=True).order_by('sort_order', 'pk')
    if group:
        qs = qs.filter(group=group)
    return qs


def control_applies(control, kind):
    """Whether a control is assessed in a column of the matrix: the remote
    workforce column holds the filtering controls (off-network protection);
    off-network laptop protection is assessed only for remote workers."""
    if kind == 'customer':
        return True
    if kind == 'remote_workers':
        return control.group == GROUP_FILTERING
    return control.default_scope != 'remote_workers'


def control_by_title(category, title):
    from .models import ControlDefinition
    from .seed_data import slug
    return ControlDefinition.objects.filter(key=f'{slug(category)}-{slug(title)}').first()


def cell_state(row):
    """The section 6 cell status of a control row (None = no answer yet).
    Accepted risk keeps the technical state (acceptance is a label)."""
    if row is None:
        return 'unknown'
    state = row.display_state
    if state == 'accepted_risk':
        state = row.state
        if state not in ('unknown', 'not_applicable') and row.source_connected is False:
            state = 'stale'
    return vocab.CELL_FOR_STATE.get(state, 'unknown')


def cell_dict(state, url='', row=None, applies=True):
    return {'state': state, 'label': CELL_LABELS[state], 'short': CELL_SHORT[state], 'badge': CELL_BADGE[state],
            'icon': CELL_ICON[state], 'url': url, 'row': row, 'applies': applies,
            'accepted': bool(row is not None and row.accepted_risk),
            'unconfirmed': bool(row is not None and row.is_unconfirmed)}


def build_matrix(org, group=None, url_for=None):
    """{'columns', 'groups': [(group, [ {control, cells} ])], 'counts'}.
    One query for the control rows; `url_for(control, scope)` builds the
    drill-down link of each cell."""
    from .models import ControlAssessment
    controls = list(network_controls(group))
    rows = {(r.control_id, r.scope_key): r for r in ControlAssessment.objects.filter(
        organization=org, control__category=CATEGORY).select_related('location', 'zone')}
    has_customer = any(k[1] == 'customer' for k in rows)
    columns = scope_columns(org, include_customer=has_customer)
    counts = {k: 0 for k in CELL_LABELS}
    groups = []
    current = None
    for control in controls:
        if current is None or current[0] != control.group:
            current = (control.group, [])
            groups.append(current)
        cells = []
        for col in columns:
            applies = control_applies(control, col.kind)
            row = rows.get((control.pk, col.scope_key))
            state = cell_state(row) if (applies or row is not None) else None
            if state is None:
                cells.append({'applies': False, 'state': None})
                continue
            counts[state] += 1
            cell = cell_dict(state, url_for(control, col) if url_for else '', row, applies)
            cell['scope_label'] = col.label
            cells.append(cell)
        current[1].append({'control': control, 'cells': cells})
    return {'columns': columns, 'groups': groups, 'counts': counts,
            'legend': [{'key': k, 'label': CELL_LABELS[k], 'short': CELL_SHORT[k], 'badge': CELL_BADGE[k],
                        'icon': CELL_ICON[k], 'count': counts[k]} for k in CELL_LABELS]}


def get_row(org, control, scope):
    from .models import ControlAssessment
    return (ControlAssessment.objects.filter(organization=org, control=control, scope_key=scope.scope_key)
            .select_related('exception', 'verified_by', 'not_applicable_by', 'location', 'zone').first())


def cell_context(org, control, scope):
    """Configuration, evidence, exceptions and remediation of one cell."""
    from .models import Finding, Observation, RiskException
    row = get_row(org, control, scope)
    general = Q(control=control, control_assessment__isnull=True, external_service__isnull=True,
                asset__isnull=True)
    obs = Observation.objects.filter(organization=org).filter(
        general | Q(control_assessment=row) if row is not None else general)
    fq = Q(control=control, control_assessment__isnull=True)
    if row is not None:
        fq |= Q(control_assessment=row)
    findings = list(Finding.objects.filter(organization=org).filter(fq)
                    .select_related('ticket', 'project', 'quote').order_by('-pk')[:25])
    exceptions = []
    if row is not None and row.exception_id:
        exceptions.append(row.exception)
    exceptions += list(RiskException.objects.filter(organization=org, finding__in=[f.pk for f in findings])
                       .exclude(pk__in=[e.pk for e in exceptions]))
    observations = list(obs.order_by('-observed_at', '-pk')[:20])
    for o in observations:
        o.status_label = vocab.CONTROL_STATE_LABELS.get(o.normalized_status, o.normalized_status)
    return {'row': row, 'state': cell_state(row), 'observations': observations,
            'findings': findings, 'exceptions': exceptions}


# --- capture (the answer path of every network and remote access control) ----------------

CAPTURE_FIELDS = ('state', 'coverage_numerator', 'coverage_denominator', 'evidence_summary', 'justification',
                  'compensating', 'notes')


def _snapshot(row):
    if row is None:
        return {}
    return {f: getattr(row, f) for f in CAPTURE_FIELDS + ('provenance',)}


def save_control(org, user, control, scope_fields, data, *, request=None, verified=False, assessment=None):
    """Record one control answer (the technician path).

    `data` holds CAPTURE_FIELDS. Not applicable needs a justification and
    the edit permission; verified effective (or ticking "verified") needs the
    verify permission and records who verified it. Returns (row, changes);
    changes is {} when nothing changed (nothing is written then)."""
    from .models import ControlAssessment, Observation
    if not access.has_perm(user, org, EDIT_PERM):
        raise PermissionDenied('Editing assessments needs the "Edit assessments" permission.')
    state = data.get('state') or 'unknown'
    if state not in dict(vocab.TECHNICAL_STATES):
        raise ValidationError({'state': 'Unknown state.'})
    if (verified or state == 'verified_effective') and not access.has_perm(user, org, VERIFY_PERM):
        raise PermissionDenied('Recording a verified control needs the "Verify controls" permission.')
    if state == 'not_applicable' and not (data.get('justification') or '').strip():
        raise ValidationError({'justification': 'Not applicable needs a documented justification.'})
    now = timezone.now()
    with transaction.atomic():
        from .models.controls import scope_key_for
        key = scope_key_for(scope_fields['scope_kind'],
                            location_id=getattr(scope_fields.get('location'), 'pk', None),
                            zone_id=getattr(scope_fields.get('zone'), 'pk', None))
        row = (ControlAssessment.objects.select_for_update()
               .filter(organization=org, control=control, scope_key=key).first())
        before = _snapshot(row)
        if row is None:
            row = ControlAssessment(organization=org, control=control, created_by=user, **scope_fields)
        for f in CAPTURE_FIELDS:
            if f in data:
                value = data[f]
                if f in ('evidence_summary', 'justification', 'notes'):
                    value = (value or '').strip()
                elif f == 'compensating':
                    value = bool(value)
                setattr(row, f, value)
        row.state = state
        provenance = 'technician_verified' if (verified or state == 'verified_effective') else 'manual'
        candidate = dict(_snapshot(row), provenance=provenance)
        changes = audit.diff(before, candidate) if before else audit.diff({}, candidate)
        if before and not changes:
            return row, {}
        row.set_provenance(provenance, [{'type': 'user', 'id': user.pk, 'label': user.get_username()}])
        if provenance == 'technician_verified':
            row.confirmed_by = user
            row.confirmed_at = now
            row.last_verified_at = now
            row.verified_by = user
        row.not_applicable_by = user if state == 'not_applicable' else None
        row.evidence_source = 'technician'
        row.source_connected = None
        row.observed_at = now
        if assessment is not None:
            row.assessment = assessment
        detail = dict(row.detail or {})
        detail.pop('prefill', None)
        detail.pop('derived', None)
        row.detail = detail
        row.updated_by = user
        row.scope_key = row.compute_scope_key()
        row.full_clean()
        row.save()
        previous = Observation.objects.filter(organization=org, control_assessment=row,
                                              superseded_by__isnull=True).order_by('-observed_at', '-pk').first()
        obs = Observation.objects.create(
            organization=org, control=control, control_assessment=row,
            source='technician_verification' if provenance == 'technician_verified' else 'manual',
            observed_at=now, normalized_status=state, confidence=90 if provenance == 'technician_verified' else 70,
            is_confirmed=provenance == 'technician_verified', note=row.evidence_summary[:2000],
            created_by=user, updated_by=user)
        if previous is not None:
            previous.superseded_by = obs
            previous.save(update_fields=['superseded_by', 'updated_at'])
        audit.record(user, 'update' if before else 'create', row,
                     f'{control.title} at {row.scope_key}: {row.get_state_display()}',
                     event='threat_control_saved', organization=org, request=request, changes=changes)
    from . import recalc
    recalc.request(org, 'network or remote access answer changed', user)
    return row, changes


# --- website category policies (section 6) ----------------------------------------------

POLICY_OUTCOMES = {
    'protected': ('Protected', 'active'),
    'partial': ('Partly protected', 'info'),
    'monitoring': ('Monitored only', 'warn'),
    'gap': ('Security gap', 'danger'),
    'allowed_business': ('Allowed for business use', 'neutral'),
    'review': ('Allowed, reason not documented', 'warn'),
    'enforced': ('Restricted as documented', 'active'),
    'unknown': ('Unknown', 'neutral'),
    'not_applicable': ('Not applicable', 'done'),
}


def evaluate_category_policy(kind, policy, justification=''):
    """The outcome of one category policy (section 6). Allowing a threat
    category (malware, phishing, newly registered domains) is a security gap.
    Allowing a security-sensitive or acceptable-use category is a business
    decision, never a failure: with a documented reason it is "allowed for
    business use"; a security-sensitive category without a reason is listed
    for review, still not as a failure."""
    from .models.network import CATEGORY_ACCEPTABLE_USE, CATEGORY_THREAT
    reason = bool((justification or '').strip())
    if policy in ('', None, 'unknown'):
        return 'unknown'
    if policy == 'not_applicable':
        return 'not_applicable'
    if kind == CATEGORY_THREAT:
        return {'block': 'protected', 'warn': 'partial', 'monitor': 'monitoring', 'restricted_group': 'partial',
                'restricted_schedule': 'partial', 'allow': 'gap'}.get(policy, 'unknown')
    if policy == 'allow':
        if reason:
            return 'allowed_business'
        return 'allowed_business' if kind == CATEGORY_ACCEPTABLE_USE else 'review'
    if policy == 'monitor':
        return 'monitoring'
    return 'enforced'


def policy_outcome(p):
    key = evaluate_category_policy(p.kind, p.policy, p.business_justification)
    label, badge = POLICY_OUTCOMES[key]
    return {'key': key, 'label': label, 'badge': badge}


def category_filtering_state(policies):
    """The state of the "Website category filtering" control implied by the
    threat category policies of one scope, or None when they do not say
    enough. Acceptable-use and security-sensitive choices never change it."""
    from .models.network import CATEGORY_THREAT, WEB_CATEGORY_KIND
    threat_keys = [k for k, kind in WEB_CATEGORY_KIND.items() if kind == CATEGORY_THREAT]
    outcomes = {}
    for p in policies:
        if p.category in threat_keys:
            outcomes[p.category] = evaluate_category_policy(CATEGORY_THREAT, p.policy, p.business_justification)
    values = [outcomes.get(k, 'unknown') for k in threat_keys]
    if 'gap' in values:
        return 'misconfigured'
    known = [v for v in values if v not in ('unknown', 'not_applicable')]
    if not known:
        return None
    if all(v == 'protected' for v in known) and len(known) == len(threat_keys):
        return 'enabled_unverified'
    if all(v == 'monitoring' for v in known):
        return 'monitoring_only'
    return 'partially_implemented'


def may_autofill(row, tag):
    """A control row may be written by a pre-fill / derivation `tag` when it
    has no answer yet or was written by that same automatic path and not
    touched by a person since."""
    if row is None:
        return True
    if row.state == 'unknown' and row.provenance == 'unknown':
        return True
    detail = row.detail or {}
    # 118.24: a row an integration adapter pre-filled (dict tag) is still automatic.
    return (detail.get('prefill') == tag or detail.get('derived') == tag
            or (tag.startswith('prefill') and isinstance(detail.get('prefill'), dict))) and row.confirmed_at is None \
        and row.provenance in ('integration_observed', 'manual')


def autofill_control(org, control, scope_fields, *, state, tag, provenance, sources, note, user=None,
                     evidence_source='document', observed_at=None, source_connected=None, coverage=None,
                     observation_source='clientst0r_record', adapter_key=''):
    """Write one automatic answer when `may_autofill` allows it; returns
    the row, or None when a person's answer is kept. Records an observation
    with the source and its sync time."""
    from .models import ControlAssessment, Observation
    from .models.controls import scope_key_for
    key = scope_key_for(scope_fields['scope_kind'], location_id=getattr(scope_fields.get('location'), 'pk', None),
                        zone_id=getattr(scope_fields.get('zone'), 'pk', None))
    with transaction.atomic():
        row = (ControlAssessment.objects.select_for_update()
               .filter(organization=org, control=control, scope_key=key).first())
        if not may_autofill(row, tag):
            return None
        num, den = coverage if coverage else (None, None)
        if row is not None and row.state == state and row.coverage_numerator == num \
                and row.coverage_denominator == den and row.source_connected == source_connected \
                and row.observed_at == observed_at and row.provenance == provenance:
            return row
        if row is None:
            row = ControlAssessment(organization=org, control=control, created_by=user, **scope_fields)
        row.state = state
        row.coverage_numerator, row.coverage_denominator = num, den
        row.set_provenance(provenance, sources)
        row.evidence_source = evidence_source
        row.observed_at = observed_at
        row.source_connected = source_connected
        row.evidence_summary = note[:2000]
        detail = dict(row.detail or {})
        detail.pop('prefill', None)
        detail.pop('derived', None)
        detail['prefill' if tag.startswith('prefill') else 'derived'] = tag
        row.detail = detail
        row.updated_by = user
        row.scope_key = row.compute_scope_key()
        row.full_clean()
        row.save()
        Observation.objects.create(
            organization=org, control=control, control_assessment=row,
            source='integration' if provenance == 'integration_observed' else observation_source,
            adapter_key=adapter_key[:60], observed_at=observed_at or timezone.now(),
            last_sync_at=observed_at if provenance == 'integration_observed' else None,
            normalized_status=state, confidence=60 if provenance == 'integration_observed' else 50,
            is_confirmed=False, raw_status=state, evidence_reference=', '.join(
                f'{s.get("type")}:{s.get("id")}' for s in sources)[:500],
            note=note[:2000], created_by=user, updated_by=user)
    return row


def apply_category_policies(org, scope, user=None):
    """Re-derive "Website category filtering" for one scope after a category
    policy changed (never over a person's answer)."""
    from .models import WebCategoryPolicy
    control = control_by_title(CATEGORY, 'Website category filtering')
    if control is None:
        return None
    policies = list(WebCategoryPolicy.objects.filter(organization=org, scope_key=scope.scope_key))
    state = category_filtering_state(policies)
    if state is None:
        return None
    sources = [{'type': 'threat_exposure.WebCategoryPolicy', 'id': p.pk, 'label': f'{p.label}: {p.policy}'}
               for p in policies]
    return autofill_control(org, control, scope.fields(), state=state, tag='category_policies',
                            provenance='manual', sources=sources, user=user,
                            note='Derived from the documented website category policies (threat categories).')


class NetworkPrefill:
    """Audit target of a pre-fill run (it has no single record)."""
    pk = None

    def __str__(self):
        return 'Internal network pre-fill'


# --- pre-fill ----------------------------------------------------------------------------

@dataclass
class Proposal:
    control_title: str
    scope: NetScope
    state: str
    provenance: str
    source_label: str
    note: str
    sources: list = field(default_factory=list)
    evidence_source: str = 'document'
    observed_at: object = None
    source_connected: object = None
    coverage: object = None
    adapter_key: str = ''

    @property
    def state_label(self):
        return vocab.CONTROL_STATE_LABELS.get(self.state, self.state)

    @property
    def stale(self):
        return self.source_connected is False


@dataclass
class DetailProposal:
    scope: NetScope
    values: dict
    provenance: str
    source_label: str
    sources: list = field(default_factory=list)
    observed_at: object = None

    @property
    def display(self):
        from .models import NetworkScopeDetail
        return [(str(NetworkScopeDetail._meta.get_field(k).verbose_name).capitalize(), v)
                for k, v in self.values.items()]


NETWORK_ASSET_TYPES = ('firewall', 'gateway', 'router', 'switch', 'wireless_controller')
FIREWALL_TYPES = ('firewall', 'gateway')

# VLAN name keyword -> segmentation control (documentation only).
VLAN_KEYWORDS = (
    (('guest',), 'Guest network isolation'),
    (('iot',), 'IoT isolation'),
    (('camera', 'cctv', 'surveillance', 'nvr', 'video'), 'Camera isolation'),
    (('voice', 'voip', 'phone', 'sip'), 'Voice network isolation'),
    (('mgmt', 'management'), 'Management network isolation'),
    (('backup',), 'Backup network isolation'),
    (('server', 'servers'), 'Server isolation'),
)


def _assets_at(org, loc):
    from assets.models import Asset, Relationship
    ids = set(Relationship.objects.filter(organization=org, source_type='asset', target_type='location',
                                          target_id=loc.pk).values_list('source_id', flat=True))
    ids |= set(Relationship.objects.filter(organization=org, source_type='location', source_id=loc.pk,
                                           target_type='asset').values_list('target_id', flat=True))
    return Asset.objects.filter(organization=org, pk__in=ids)


def _src(obj, label=''):
    return {'type': f'{obj._meta.app_label}.{obj.__class__.__name__}', 'id': obj.pk, 'label': (label or str(obj))[:120]}


def _firewall_proposals(org, scope, assets, today, out, details):
    fws = [a for a in assets if a.asset_type in FIREWALL_TYPES]
    fws.sort(key=lambda a: (a.asset_type != 'firewall', a.pk))
    if not fws:
        return
    fw = fws[0]
    values = {'firewall_asset': fw}
    if fw.manufacturer:
        values['firewall_manufacturer'] = fw.manufacturer[:120]
    if fw.model:
        values['firewall_model'] = fw.model[:120]
    if fw.firmware_version:
        values['firmware_version'] = fw.firmware_version[:100]
    if fw.firmware_version and fw.firmware_latest:
        values['firmware_status'] = 'update_available' if fw.has_firmware_update() else 'current'
    if fw.vendor_end_of_support:
        values['firmware_support_ends'] = fw.vendor_end_of_support
        values['support_status'] = ('unsupported' if fw.vendor_end_of_support < today else
                                    'ending_soon' if fw.vendor_end_of_support < today + timedelta(days=365)
                                    else 'supported')
    details.append(DetailProposal(scope, values, 'manual', f'Firewall asset "{fw.name}"', [_src(fw)]))
    if fw.firmware_version and fw.firmware_latest and fw.firmware_checked_at:
        current = not fw.has_firmware_update()
        out.append(Proposal(
            'Firewall firmware current', scope, 'enabled_unverified' if current else 'partially_implemented',
            'integration_observed', f'Firmware check of "{fw.name}"',
            (f'Installed firmware {fw.firmware_version} is the latest known ({fw.firmware_latest}).' if current else
             f'Installed firmware {fw.firmware_version}; {fw.firmware_latest} is available.'),
            [_src(fw)], evidence_source='integration', observed_at=fw.firmware_checked_at,
            source_connected=(timezone.now() - fw.firmware_checked_at) <= SYNC_STALE, adapter_key='asset_firmware'))
    if fw.vendor_end_of_support:
        supported = fw.vendor_end_of_support >= today
        out.append(Proposal(
            'Firewall firmware supported', scope, 'enabled_unverified' if supported else 'failed', 'manual',
            f'Asset record "{fw.name}"',
            f'Vendor end of support {fw.vendor_end_of_support:%Y-%m-%d} '
            + ('(still supported).' if supported else '(passed).'), [_src(fw)]))


def _backup_proposals(org, scope, assets, now, out):
    from netconfig.models import BackupTarget, ConfigBackup
    net = [a for a in assets if a.asset_type in NETWORK_ASSET_TYPES]
    if not net:
        return
    latest = {}
    sources_used = set()
    for b in ConfigBackup.objects.filter(organization=org, asset__in=net).only(
            'id', 'asset_id', 'last_seen_at', 'source').order_by('asset_id', '-last_seen_at'):
        if b.asset_id not in latest:
            latest[b.asset_id] = b
            sources_used.add(b.source)
    if latest:
        fresh = [b for b in latest.values() if now - b.last_seen_at <= BACKUP_FRESH]
        newest = max(b.last_seen_at for b in latest.values())
        integration = bool(sources_used & {'ssh', 'scp', 'api'})
        state = 'enabled_unverified' if len(fresh) == len(net) else 'partially_implemented'
        out.append(Proposal(
            'Configuration backups', scope, state, 'integration_observed' if integration else 'manual',
            'Network configuration backups',
            f'{len(fresh)} of {len(net)} network devices at this scope have a configuration backup from the '
            f'last {BACKUP_FRESH.days} days (newest {newest:%Y-%m-%d}).',
            [_src(b, f'Backup of asset {b.asset_id}') for b in latest.values()][:20],
            evidence_source='integration' if integration else 'document', observed_at=newest,
            source_connected=(now - newest) <= BACKUP_FRESH if integration else None,
            coverage=(len(fresh), len(net)), adapter_key='netconfig'))
    targets = list(BackupTarget.objects.filter(organization=org, asset__in=net, is_enabled=True))
    if targets:
        approved = set(ConfigBackup.objects.filter(organization=org, asset__in=[t.asset_id for t in targets],
                                                   is_approved=True).values_list('asset_id', flat=True))
        last = [t.last_success_at for t in targets if t.last_success_at]
        observed = max(last) if last else None
        state = 'enabled_unverified' if len(approved) == len(targets) else 'partially_implemented'
        out.append(Proposal(
            'Configuration change monitoring', scope, state, 'integration_observed',
            'Configuration collection and drift detection',
            f'{len(targets)} devices are collected on a schedule; {len(approved)} have an approved baseline '
            f'that changes are compared against.', [_src(t, f'Collection target {t.host}') for t in targets][:20],
            evidence_source='integration', observed_at=observed,
            source_connected=bool(observed and now - observed <= SYNC_STALE), coverage=(len(approved), len(targets)),
            adapter_key='netconfig'))


def _vlans_at(org, loc, single_location):
    from monitoring.models import VLAN
    q = Q(vlan_group__site=loc) | Q(subnets__site=loc)
    if single_location:
        q |= Q(vlan_group__isnull=True, subnets__site__isnull=True)
    return list(VLAN.objects.filter(organization=org).filter(q).distinct().order_by('vlan_id'))


def _tokens(text):
    import re
    return [t for t in re.split(r'[^a-z0-9]+', (text or '').lower()) if t]


def _vlan_proposals(org, scope, vlans, out):
    for keywords, title in VLAN_KEYWORDS:
        hits = [v for v in vlans if any(t.startswith(k) for t in _tokens(v.name) for k in keywords)]
        if not hits:
            continue
        names = ', '.join(f'VLAN {v.vlan_id} {v.name}' for v in hits[:5])
        out.append(Proposal(
            title, scope, 'enabled_unverified', 'manual', 'VLAN documentation',
            f'Dedicated network documented ({names}); the isolation rules between networks are not verified.',
            [_src(v) for v in hits[:10]]))


def _unifi_connected(conn, now):
    status = (conn.last_sync_status or '').lower()
    return bool(conn.is_active and conn.last_sync_at and now - conn.last_sync_at <= SYNC_STALE
                and not any(w in status for w in ('error', 'fail')))


def _unifi_proposals(org, by_location, now, out, details):
    from integrations.models import UnifiConnection
    from integrations.network_assets import resolve_unifi_sites
    conns = UnifiConnection.objects.filter(Q(organization=org) | Q(organization__isnull=True))
    for conn in conns:
        sites = [s for s in ((conn.cached_data or {}).get('sites') or []) if isinstance(s, dict)]
        if not sites:
            continue
        try:
            resolved = resolve_unifi_sites(conn, sites)
        except Exception:  # pragma: no cover - a broken mapping must not break the page
            continue
        connected = _unifi_connected(conn, now)
        for res in resolved:
            if not res.importable or res.organization.pk != org.pk:
                continue
            site = next((s for s in sites if str(s.get('id') or '') == res.site_id
                         or (not res.site_id and s.get('name') == res.site_name)), None)
            loc = by_location.get((res.site_name or '').strip().casefold()) if site else None
            if site is None or loc is None:
                continue
            scope = NetScope('location', f'location-{loc.pk}', loc.name, location=loc)
            label = f'UniFi {conn.name}, site {res.site_name}'
            src = [{'type': 'integrations.UnifiConnection', 'id': conn.pk, 'label': label[:120]}]
            wlans = [w for w in (site.get('wlans') or []) if isinstance(w, dict) and w.get('enabled', True)]
            if wlans:
                secured = [w for w in wlans if str(w.get('security') or 'open').lower() not in ('open', '', 'wep')]
                state = 'enabled_unverified' if len(secured) == len(wlans) else 'partially_implemented'
                out.append(Proposal(
                    'Wireless encryption', scope, state, 'integration_observed', label,
                    f'{len(secured)} of {len(wlans)} wireless networks use WPA encryption.', src,
                    evidence_source='integration', observed_at=conn.last_sync_at, source_connected=connected,
                    coverage=(len(secured), len(wlans)), adapter_key='unifi'))
            nets = [n for n in (site.get('vlans') or []) if isinstance(n, dict)]
            guest = [w for w in wlans if w.get('is_guest')] + [n for n in nets if n.get('purpose') == 'guest']
            if guest:
                out.append(Proposal(
                    'Guest network isolation', scope, 'enabled_unverified', 'integration_observed', label,
                    f'{len(guest)} guest network(s) use the controller\'s guest policy; isolation is not verified.',
                    src, evidence_source='integration', observed_at=conn.last_sync_at, source_connected=connected,
                    adapter_key='unifi'))
            gateways = [d for d in (site.get('devices') or []) if isinstance(d, dict) and (
                str(d.get('type') or '').lower() in ('ugw', 'udm', 'uxg', 'gateway')
                or str(d.get('model') or '').upper().startswith(('UDM', 'USG', 'UXG', 'UCG')))]
            if gateways:
                g = gateways[0]
                values = {'firewall_manufacturer': 'Ubiquiti', 'firewall_model': str(g.get('model') or '')[:120],
                          'firmware_version': str(g.get('version') or g.get('firmwareVersion') or '')[:100]}
                upd = g.get('upgradable', g.get('firmwareUpdatable'))
                if upd is not None and values['firmware_version']:
                    values['firmware_status'] = 'update_available' if upd else 'current'
                    out.append(Proposal(
                        'Firewall firmware current', scope,
                        'partially_implemented' if upd else 'enabled_unverified', 'integration_observed', label,
                        f'Gateway firmware {values["firmware_version"]}'
                        + (' has an update available.' if upd else ' reports no update available.'), src,
                        evidence_source='integration', observed_at=conn.last_sync_at, source_connected=connected,
                        adapter_key='unifi'))
                values['centralized_management'] = f'UniFi controller ({conn.name})'
                details.append(DetailProposal(scope, {k: v for k, v in values.items() if v}, 'integration_observed',
                                              label, src, observed_at=conn.last_sync_at))


PROVENANCE_RANK = {'integration_observed': 2, 'manual': 1}


def prefill_proposals(org):
    """What existing records say about the customer's network, as proposals
    (nothing is written). Several sources for one control: the synced one
    wins over documentation."""
    now = timezone.now()
    today = timezone.localdate()
    out, details = [], []
    locations = list(customer_locations(org))
    by_location = {loc.name.strip().casefold(): loc for loc in locations}
    for loc in locations:
        scope = NetScope('location', f'location-{loc.pk}', loc.name, location=loc)
        assets = list(_assets_at(org, loc))
        _firewall_proposals(org, scope, assets, today, out, details)
        _backup_proposals(org, scope, assets, now, out)
        _vlan_proposals(org, scope, _vlans_at(org, loc, len(locations) == 1), out)
    _unifi_proposals(org, by_location, now, out, details)
    best = {}
    for p in out:
        key = (p.control_title, p.scope.token)
        if key not in best or PROVENANCE_RANK.get(p.provenance, 0) > PROVENANCE_RANK.get(best[key].provenance, 0):
            best[key] = p
    return list(best.values()), details


def apply_prefill(org, user, request=None):
    """Write the proposals where no person has answered. Returns
    (written, kept) counts. Audited once per call."""
    from .models import NetworkScopeDetail
    proposals, details = prefill_proposals(org)
    written = kept = 0
    for p in proposals:
        control = control_by_title(CATEGORY, p.control_title)
        if control is None:
            continue
        row = autofill_control(org, control, p.scope.fields(), state=p.state, tag='prefill_network',
                               provenance=p.provenance, sources=p.sources, user=user,
                               evidence_source=p.evidence_source, observed_at=p.observed_at,
                               source_connected=p.source_connected, coverage=p.coverage,
                               note=f'{p.source_label}: {p.note}', adapter_key=p.adapter_key)
        if row is None:
            kept += 1
        else:
            written += 1
    for d in details:
        with transaction.atomic():
            obj = NetworkScopeDetail.objects.select_for_update().filter(
                organization=org, scope_key=d.scope.scope_key).first()
            if obj is None:
                obj = NetworkScopeDetail(organization=org, created_by=user, **d.scope.fields())
            changed = False
            for k, v in d.values.items():
                current = getattr(obj, k + '_id' if k == 'firewall_asset' else k)
                empty = current in (None, '', 'unknown')
                if empty and v not in (None, ''):
                    setattr(obj, k, v)
                    changed = True
            if changed:
                if obj.provenance == 'unknown':
                    obj.set_provenance(d.provenance, d.sources)
                obj.source_observed_at = d.observed_at
                obj.updated_by = user
                obj.full_clean()
                obj.save()
                written += 1
    if written or kept:
        audit.record(user, 'update', NetworkPrefill(),
                     f'Network pre-fill from existing records: {written} written, {kept} kept',
                     event='threat_network_prefill', organization=org, request=request,
                     extra={'written': written, 'kept': kept})
    if written:
        from . import recalc
        recalc.request(org, 'network pre-fill', user)
    return written, kept


# --- engine inputs ------------------------------------------------------------------------

def engine_scopes(org):
    """Scopes of the network categories for the engine: locations and zones
    are internal; the remote workforce is reached remotely."""
    from .models import CriticalityRating
    from .scoring import Scope
    from .scoring import constants as C
    crit = {r.location_id: vocab.CRITICALITY_LEVEL.get(r.criticality, 3)
            for r in CriticalityRating.objects.filter(organization=org, location__isnull=False)}
    scopes = [Scope(scope_id=f'location:{loc.pk}', name=loc.name, kind='location',
                    criticality=crit.get(loc.pk, 3), exposure=C.EXPOSURE_INTERNAL)
              for loc in customer_locations(org)]
    scopes += [Scope(scope_id=f'zone:{v.pk}', name=_zone_label(v), kind='network', exposure=C.EXPOSURE_INTERNAL)
               for v in customer_zones(org)]
    scopes.append(Scope(scope_id='remote_workers', name='Remote workers', kind='population',
                        exposure=C.EXPOSURE_REMOTE_ACCESS))
    return tuple(scopes)


def engine_controls(org, categories=(CATEGORY, 'remote_access'), as_of=None):
    """The stored control rows of the given categories as engine inputs."""
    from .models import ControlAssessment
    rows = ControlAssessment.objects.filter(organization=org, control__category__in=categories,
                                            control__is_active=True).select_related('control')
    return tuple(r.to_control_result(as_of=as_of) for r in rows)


def sensitive_allowed(user, org):
    return access.has_perm(user, org, SENSITIVE_PERM)
