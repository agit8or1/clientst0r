"""Cryptographic Security on the Customer 360 page and on an asset (158).
Both answer nothing, without a query of their own, while the module is off."""
from __future__ import annotations

from . import access, assessment, authorization, findings, policies, readiness
from .models import CryptoException, CryptoRecord, Finding, FindingEvent, ScopeSwitch

SECTION_KEY = 'crypto'
OPEN_LIMIT = 5


def section_visible(request, org):
    from psa.visibility import is_msp_staff
    return is_msp_staff(request.user) and access.has_perm(request.user, org, 'crypto_view')


def _open(organization):
    return Finding.objects.filter(organization=organization).exclude(status__in=Finding.CLOSED)


def section_context(request, org):
    may = {perm: access.has_perm(request.user, org, f'crypto_{perm}') for perm in
           ('view_findings', 'view_inventory', 'import', 'manage_authorization')}
    switch = ScopeSwitch.objects.filter(organization=org, site_key=0).first()
    context = {'org': org, 'may': may, 'on': bool(switch and switch.enabled),
               'assessed_at': switch and switch.assessed_at, 'scopes': authorization.current(org.pk).count()}
    if may['view_findings']:
        report = readiness.report(org)
        context.update(
            exposure=findings.exposure(org), metrics=report['metrics'], coverage=report['coverage'],
            top=_open(org).exclude(status='accepted_risk')[:OPEN_LIMIT],
            deadlines=_open(org).exclude(deadline=None).order_by('deadline', '-points')[:OPEN_LIMIT],
            exceptions=CryptoException.objects.filter(organization=org, status=CryptoException.APPROVED).select_related(
                'finding').order_by('expires_on')[:OPEN_LIMIT],
            changes=FindingEvent.objects.filter(finding__organization=org).select_related('finding')[:OPEN_LIMIT])
    return context


def register():
    from customer360.sections import register_section
    register_section(SECTION_KEY, 'Cryptographic Security', 'fa-lock', 'crypto_security/_customer_section.html',
                     order=98, visible=section_visible, context=section_context, group='operations')


def asset_panel(user, asset):
    """What the asset page shows, or None."""
    org = getattr(asset, 'organization', None)
    if not access.has_perm(user, org, 'crypto_view_inventory'):
        return None
    records = list(CryptoRecord.objects.filter(asset=asset, retired_at=None).select_related('current')[:50])
    show = access.has_perm(user, org, 'crypto_view_findings')
    verdicts = assessment.assess(records, policies.profile_for(org)) if show else {}
    related = Finding.objects.filter(impacts__record__asset=asset, impacts__cleared_at=None).exclude(
        status__in=Finding.CLOSED).distinct()[:20] if show else []
    return {'org': org, 'rows': [{'record': r, 'verdict': verdicts.get(r.pk)} for r in records], 'findings': related}
