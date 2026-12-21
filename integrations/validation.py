"""59.14 Integration validation register: catalogue, latest runs and recording.

The catalogue is every integration the install can configure: each available
provider of every provider screen category (RMM, PSA, accounting, distributors,
warranty, security vendors, MDM, backup, payments, tax, SMS, AI, office) plus the
single-provider network and Microsoft 365 integrations. An integration is
shown as verified only when a ValidationRun exists for it; without one it
carries UNVERIFIED_LABEL. Nothing here calls a provider.
"""
from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

UNVERIFIED_LABEL = 'Built from the vendor documentation, not yet verified against a live account'

# Single-provider integrations that have no provider screen category.
SINGLE_INTEGRATIONS = (
    ('unifi', 'UniFi', 'Network', 'fa-network-wired'),
    ('omada', 'Omada', 'Network', 'fa-network-wired'),
    ('grandstream', 'Grandstream', 'Network', 'fa-wifi'),
    ('m365', 'Microsoft 365', 'Microsoft 365', 'fa-cloud'),
)
SINGLE_KEYS = {k: (k, lbl, grp) for k, lbl, grp, _i in SINGLE_INTEGRATIONS}

# Model class name -> provider screen category key, for connection cards.
CONNECTION_CATEGORY = {
    'PSAConnection': 'psa', 'RMMConnection': 'rmm', 'DistributorConnection': 'distributors',
    'AccountingConnection': 'accounting',
}
CONNECTION_SINGLE = {
    'UnifiConnection': 'unifi', 'OmadaConnection': 'omada', 'GrandstreamConnection': 'grandstream',
    'M365Connection': 'm365',
}


@dataclass(frozen=True)
class Entry:
    key: str          # '<category>:<provider>' or the single integration key
    group: str
    label: str
    icon: str = 'fa-plug'
    docs_url: str = ''


def _categories():
    from core.settings_provider_screens import AI, SMS
    from backup_monitoring.provider_screens import BACKUP
    from mdm.provider_screens import MDM
    from office.provider_screens import OFFICE
    from payments.provider_screens import PAYMENTS
    from security_alerts.provider_screens import SECURITY
    from tax.provider_screens import TAX
    from . import provider_catalog as pc
    return (pc.RMM, pc.PSA, pc.ACCOUNTING, pc.DISTRIBUTORS, pc.WARRANTY, SECURITY, MDM, BACKUP, PAYMENTS, TAX,
            SMS, AI, OFFICE)


def catalogue() -> list:
    """Every integration of the install, ordered by group then label."""
    out = []
    for cat in _categories():
        for spec in cat.available:
            out.append(Entry(f'{cat.key}:{spec.key}', cat.label, spec.label, spec.icon, spec.docs_url))
    for key, label, group, icon in SINGLE_INTEGRATIONS:
        out.append(Entry(key, group, label, icon))
    return sorted(out, key=lambda e: (e.group.lower(), e.label.lower()))


def catalogue_keys() -> set:
    return {e.key for e in catalogue()}


def key_for_connection(conn):
    """The catalogue key of a stored connection ('' when it has none)."""
    name = type(conn).__name__
    if name in CONNECTION_SINGLE:
        return CONNECTION_SINGLE[name]
    cat = CONNECTION_CATEGORY.get(name)
    provider = getattr(conn, 'provider_type', '') or ''
    return f'{cat}:{provider}' if cat and provider else ''


def latest_runs(keys=None) -> dict:
    """{integration_key: newest ValidationRun}, one query."""
    from .models import ValidationRun
    qs = ValidationRun.objects.all()
    if keys is not None:
        qs = qs.filter(integration_key__in=list(keys))
    latest = {}
    for run in qs.order_by('-run_date', '-created_at', '-pk'):
        latest.setdefault(run.integration_key, run)
    return latest


def run_counts() -> dict:
    from django.db.models import Count
    from .models import ValidationRun
    return dict(ValidationRun.objects.values_list('integration_key').annotate(n=Count('pk')))


def badge(run):
    """Compact status of an integration from its latest run (None = no run)."""
    if run is None:
        return {'state': 'unverified', 'tone': 'neutral', 'short': 'Not verified', 'label': UNVERIFIED_LABEL}
    kind = run.get_kind_display().lower()
    when = run.run_date.isoformat()
    if run.result == run.RESULT_PASSED:
        return {'state': 'passed', 'tone': 'done', 'short': f'Verified ({run.kind})',
                'label': f'Passed a {kind} run on {when}'}
    if run.result == run.RESULT_PARTIAL:
        return {'state': 'partial', 'tone': 'warn', 'short': f'Partly verified ({run.kind})',
                'label': f'Partly passed a {kind} run on {when}'}
    return {'state': 'failed', 'tone': 'danger', 'short': f'Last run failed ({run.kind})',
            'label': f'Failed a {kind} run on {when}'}


def can_record(user) -> bool:
    from .ownership import can_manage_platform
    return bool(user.is_authenticated and can_manage_platform(user))


def can_view(user) -> bool:
    from .ownership import can_view_platform
    return bool(user.is_authenticated and can_view_platform(user))


class ValidationError(ValueError):
    pass


def _check_run(integration_key, kind, run_date, provider_version, result, evidence_url, ValidationRun):
    """Raise ValidationError for the first invalid field, in the order the form shows them."""
    if integration_key not in catalogue_keys():
        raise ValidationError('Unknown integration.')
    if kind not in dict(ValidationRun.KIND_CHOICES):
        raise ValidationError('Kind must be live or sandbox.')
    if result not in dict(ValidationRun.RESULT_CHOICES):
        raise ValidationError('Result must be passed, partial or failed.')
    if not (provider_version or '').strip():
        raise ValidationError('The provider or product version is required.')
    if run_date > timezone.localdate():
        raise ValidationError('The run date cannot be in the future.')
    if evidence_url and not evidence_url.lower().startswith(('https://', 'http://')):
        raise ValidationError('The evidence link must be an http or https address.')


def _saved_user(user):
    """The user when it is a saved account, else None."""
    return user if user is not None and user.pk else None


def record_run(*, integration_key, kind, run_date, provider_version, result, user=None, notes='',
               evidence_url='', evidence_reference='', request=None, recorded_by_name=''):
    """Append one run and audit it, atomically. Raises ValidationError."""
    from audit.models import AuditLog
    from .models import ValidationRun
    _check_run(integration_key, kind, run_date, provider_version, result, evidence_url, ValidationRun)
    actor = _saved_user(user)
    with transaction.atomic():
        run = ValidationRun.objects.create(
            integration_key=integration_key, kind=kind, run_date=run_date,
            provider_version=provider_version.strip()[:100], result=result, notes=notes or '',
            evidence_url=evidence_url or '', evidence_reference=(evidence_reference or '')[:255],
            recorded_by=actor,
            recorded_by_name=recorded_by_name or (actor.get_username() if actor is not None else ''))
        AuditLog.log(
            user=actor, action='create',
            object_type='integration_validation_run', object_id=run.pk, object_repr=integration_key,
            description=f'Recorded a {kind} validation run of {integration_key}: {result} '
                        f'(version {run.provider_version}, {run_date.isoformat()}).',
            path=getattr(request, 'path', '') or '',
            ip_address=_ip(request), success=True,
            extra_data={'integration': integration_key, 'kind': kind, 'result': result,
                        'run_date': run_date.isoformat(), 'provider_version': run.provider_version})
    return run

def _ip(request):
    if request is None:
        return None
    from core.client_ip import get_client_ip
    return get_client_ip(request)
