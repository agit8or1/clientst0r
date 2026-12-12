"""Email security pre-fill (118.10) from records Clientst0r already holds.

SPF, DKIM and DMARC come from the customer's documented domains
(``customer360.CustomerDomain``). Two kinds of data are read, and DNS is never
queried here:

* the newest successful public-DNS observation that the existing guarded
  domain discovery job stored (``customer360.DomainObservation``, source
  ``dns``; the job runs from the scheduler with its own query budget). These
  are ``integration_observed``; an absent record in a current observation is a
  confirmed fact, so it can make a control *missing*;
* the records a technician documented on the domain (``spf_record``,
  ``dkim_selectors``, ``dmarc_record``) when discovery has no answer. These are
  ``manual``; a blank documented field is not evidence of absence, so it stays
  unknown.

A domain that publishes no MX record in a current observation does not
receive mail and is left out. The e-mail provider and security provider are
pre-filled on ``EmailSecurityProfile`` from the documented domains and a
linked Microsoft 365 tenant, only where empty. Legacy protocols come from a
Microsoft 365 conditional access policy that blocks legacy clients.
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from . import m365
from .capture import Proposal, coverage_state, source_status

ADAPTER = 'email_local'
DOMAIN_LIMIT = 200


def _latest_dns(domain):
    obs = (domain.observations.filter(source='dns', status='ok').order_by('-observed_at', '-pk').first())
    return obs


def domain_facts(org):
    """[{domain, observation, spf, dkim, dmarc, dmarc_enforced, origin}] where
    each fact is True / False / None (unknown)."""
    from customer360.models import CustomerDomain
    rows = []
    for d in (CustomerDomain.objects.filter(organization=org, is_archived=False, internal_name=False)
              .order_by('name')[:DOMAIN_LIMIT]):
        obs = _latest_dns(d)
        parsed = (obs.parsed or {}) if obs is not None else {}
        facts = {'domain': d, 'observation': obs, 'origin': 'dns' if obs is not None else 'documented'}
        if obs is not None and parsed.get('mx') == [] and not d.email_host:
            facts['receives_mail'] = False
        else:
            facts['receives_mail'] = True
        if obs is not None:
            spf, spfs = parsed.get('spf'), parsed.get('spf_records')
            facts['spf'] = None if spf is None else bool(spf and not parsed.get('spf_pass_all')
                                                         and not (spfs and len(spfs) > 1))
            dmarc = parsed.get('dmarc')
            facts['dmarc'] = None if dmarc is None else bool(dmarc)
            facts['dmarc_enforced'] = None if dmarc is None else bool(
                dmarc and parsed.get('dmarc_policy') in ('quarantine', 'reject'))
            dkim = parsed.get('dkim') or {}
            if dkim and any(v is not None for v in dkim.values()):
                facts['dkim'] = any(bool(v) for v in dkim.values())
            else:
                facts['dkim'] = None
        else:
            facts['spf'] = True if (d.spf_record or '').strip() and '+all' not in d.spf_record else None
            dm = (d.dmarc_record or '').strip().lower().replace(' ', '')
            facts['dmarc'] = True if dm.startswith('v=dmarc1') else None
            facts['dmarc_enforced'] = (True if ('p=quarantine' in dm or 'p=reject' in dm)
                                       else (False if 'p=none' in dm else None)) if dm else None
            facts['dkim'] = None  # selectors alone do not show a published key
        rows.append(facts)
    return rows


def proposals(org, now=None):
    now = now or timezone.now()
    out, sources = [], []
    facts = [f for f in domain_facts(org) if f['receives_mail']]
    dns = [f for f in facts if f['origin'] == 'dns']
    if dns:
        newest = max(f['observation'].observed_at for f in dns)
        sources.append(source_status('Stored DNS discovery results', newest, connected=True,
                                     stale_after=timedelta(hours=48), now=now,
                                     note='looked up by the scheduled domain discovery job'))
    for key, fact, label in (('email-spf', 'spf', 'a valid SPF record'), ('email-dkim', 'dkim', 'a DKIM key'),
                             ('email-dmarc', 'dmarc', 'a DMARC record'),
                             ('email-dmarc-enforcement', 'dmarc_enforced', 'DMARC at quarantine or reject')):
        known = [f for f in facts if f[fact] is not None]
        if not known:
            continue
        num = sum(1 for f in known if f[fact])
        from_dns = [f for f in known if f['origin'] == 'dns']
        documented = len(from_dns) < len(known)
        state = coverage_state(num, len(known), absent_is_confirmed=not documented)
        times = [f['observation'].observed_at for f in from_dns]
        observed = min(times) if times else max(f['domain'].updated_at for f in known)
        names = ', '.join(f['domain'].name for f in known if not f[fact])[:300]
        src = [{'type': 'customer360.CustomerDomain', 'id': f['domain'].pk, 'label': f['domain'].name}
               for f in known][:10]
        out.append(Proposal(
            key, {'state': state, 'coverage_numerator': num, 'coverage_denominator': len(known),
                  'observed_at': observed, 'evidence_source': 'integration' if not documented else 'document',
                  'evidence_confidence': 0.7 if not documented else 0.6},
            src, f'{num} of {len(known)} mail domains have {label}' + (f'; missing on {names}' if names else '') + '.',
            provenance='manual' if documented else 'integration_observed',
            observation_source='clientst0r_record' if documented else 'integration',
            detail={'domains': {f['domain'].name: f[fact] for f in known}}))
    for t in m365.tenants(org, now):
        sources.append(source_status(t.source['label'], t.synced_at, connected=t.connected,
                                     stale_after=m365.STALE_AFTER, now=now))
        hits = [p for p in m365.enabled(t.policies) if m365.blocks_legacy_auth(p)]
        if hits:
            out.append(Proposal('email-legacy-protocols-disabled',
                                {'state': 'enabled_unverified', 'observed_at': t.synced_at,
                                 'source_connected': t.connected, 'evidence_source': 'integration',
                                 'evidence_confidence': 0.7},
                                [t.source], f'Conditional access blocks legacy authentication clients '
                                f'("{str(hits[0].get("displayName") or "")[:60]}").', last_sync_at=t.synced_at))
    return out, sources


def profile_suggestion(org):
    """{'email_provider': str, 'email_security_provider': str, 'sources': [...]}
    from documented domains and Microsoft 365 connections."""
    from customer360.models import CustomerDomain
    from integrations.models import M365Connection
    providers, security, sources = [], [], []
    for d in CustomerDomain.objects.filter(organization=org, is_archived=False).order_by('name')[:DOMAIN_LIMIT]:
        if d.email_host and d.email_host not in providers:
            providers.append(d.email_host)
            sources.append({'type': 'customer360.CustomerDomain', 'id': d.pk, 'label': d.name})
        if d.email_filtering and d.email_filtering not in security:
            security.append(d.email_filtering)
    if not providers and M365Connection.objects.filter(organization=org, is_active=True).exists():
        providers.append('Microsoft 365')
        sources.append({'type': 'integrations.M365Connection', 'id': None, 'label': 'Microsoft 365 connection'})
    return {'email_provider': ', '.join(providers)[:200], 'email_security_provider': ', '.join(security)[:200],
            'sources': sources[:10]}


def apply_profile(org, user, request=None):
    """Fill the empty fields of the customer's EmailSecurityProfile."""
    from .. import audit
    from ..models import EmailSecurityProfile
    sug = profile_suggestion(org)
    prof = EmailSecurityProfile.objects.filter(organization=org).first() or EmailSecurityProfile(
        organization=org, created_by=user)
    changed = {}
    for f in ('email_provider', 'email_security_provider'):
        if not getattr(prof, f) and sug[f]:
            changed[f] = {'from': '', 'to': sug[f]}
            setattr(prof, f, sug[f])
    if changed:
        if prof.provenance in ('unknown', ''):
            prof.set_provenance('manual', sug['sources'])
        prof.updated_by = user
        prof.save()
        if user is not None:
            audit.record(user, 'update', prof, 'E-mail profile pre-filled from documented records',
                         event='threat_email_profile_prefill', organization=org, request=request, changes=changed)
    return prof, changed


def sources(org, now=None):
    return proposals(org, now)[1]
