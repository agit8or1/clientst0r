"""Customer health signals from the Customer 360 profile (Phase 116.21).

These extend the Phase 78 customer health score (health_score.registry); there
is no second score. Each provider answers for one client, reads only that
client's rows and lists the records behind its value as `refs`, exactly like
the built-in providers (health_score.providers):

technical
  * domain_expiry       — documented / linked / discovered domain registration expiry
  * certificate_expiry  — TLS certificates of the client's domains and website monitors
  * unsupported_hardware — assets past the vendor's end of support or end of life
  * unsupported_os      — assets running an operating system release past its publisher's
                          end of support, or within OS_WARNING_DAYS of it
                          (customer360.lifecycle.OS_END_OF_SUPPORT)
  * vendor_renewals     — vendor contracts and cloud platform renewals ending soon or lapsed
                          (technical, not commercial: dates, no money, so no billing permission)
security
  * dns_findings        — open public DNS / e-mail findings (SPF, DMARC, MTA-STS ...)
  * security_controls   — required controls that are not verified compliant (expired
                          verifications and expired exceptions named in the evidence)
backup
  * backup_coverage     — servers and critical systems without confirmed backup
documentation (the documentation dimension)
  * profile_completeness — how many of the profile areas are documented
  * verification_coverage — records confirmed by a person (116.1 verification)
  * stale_verifications  — verified records whose re-verification is overdue

Rules kept from Phase 78: unknown is never healthy (a record without a date is
listed but not scored; nothing to score is `unknown`), and data that belongs to
a switched-off module contributes nothing (monitoring rows are skipped while
Monitoring is off; documentation readiness is gated in health_score.providers).

Query bound: every provider runs a fixed number of queries per client (one or
two per source, shared through `ctx.extra`), whatever the number of records.
"""
from __future__ import annotations

from django.db.models import Count, Q
from django.urls import NoReverseMatch, reverse

from health_score.registry import Context, ref, result, signal, unknown

MAX_LIST = 25
ASSET_SCAN_LIMIT = 2000

def _url(name, *args, **kwargs):
    try:
        return reverse(name, args=args, kwargs=kwargs or None)
    except NoReverseMatch:
        return ''


def tab_url(org, tab):
    from customer360.completeness import tab_url as _tab
    try:
        return _tab(org, tab)
    except NoReverseMatch:
        return ''


def _memo(ctx, key, loader):
    if key not in ctx.extra:
        ctx.extra[key] = loader()
    return ctx.extra[key]


def _monitoring_on():
    from core.feature_gates import feature_on
    return feature_on('monitoring_enabled')


def _latest(*values):
    values = [v for v in values if v is not None]
    return max(values) if values else None


def _area_ref(org, key, label, tab):
    """Evidence for something that is missing (there is no record to point at)."""
    return {'model': 'customer360.profilearea', 'pk': key, 'label': str(label)[:200], 'url': tab_url(org, tab)}


# ----------------------------------------------------------------- domains

def _domain_data(ctx):
    """(domains, {domain_id: obs_map}, monitoring_on) for the client's active,
    public domains: three queries (plus two prefetches with Monitoring on)."""
    def load():
        from customer360.models import CustomerDomain, DomainObservation
        monitoring = _monitoring_on()
        qs = CustomerDomain.objects.filter(organization=ctx.client, is_archived=False)
        if monitoring:
            qs = qs.select_related('domain_expiration', 'certificate_expiration').prefetch_related(
                'website_monitors')
        domains = [d for d in qs.order_by('name') if not d.is_internal]
        maps = {}
        if domains:
            # The same slots as domain_findings.latest_observations, for every
            # domain in one query over the pruned history.
            for obs in (DomainObservation.objects.filter(domain_id__in=[d.pk for d in domains])
                        .defer('raw').order_by('domain_id', '-observed_at', '-id')):
                slot = maps.setdefault(obs.domain_id, {}).setdefault(obs.source, {'latest': None, 'ok': None})
                if slot['latest'] is None:
                    slot['latest'] = obs
                if slot['ok'] is None and obs.status == 'ok':
                    slot['ok'] = obs
        return domains, maps, monitoring
    return _memo(ctx, 'c360_domains', load)


def _domain_expiry(domain, obs_map, monitoring):
    from customer360 import domain_findings as df
    if monitoring:
        return df.effective_domain_expiry(domain, obs_map)
    # Monitoring off: its expiry rows and website monitors contribute nothing.
    if domain.expires_on:
        return df._aware(domain.expires_on), 'documented'
    rdap = (obs_map.get('rdap') or {}).get('ok')
    if rdap and rdap.parsed.get('expires_on'):
        return df._parse_iso(rdap.parsed['expires_on']), 'discovered'
    return None, ''


def _cert_expiry(domain, obs_map, monitoring):
    from customer360 import domain_findings as df
    if monitoring:
        exp, source, _checked = df.effective_cert_expiry(domain, obs_map)
        return exp, source
    tls = (obs_map.get('tls') or {}).get('ok')
    if tls and tls.parsed.get('expires_at'):
        return df._parse_iso(tls.parsed['expires_at']), 'discovered'
    return None, ''


def _expiry_window(kind):
    from customer360 import domain_findings as df
    return df._window(kind)


def _grade_expiry(expires_at, now, window_days, auto_renew=None):
    """(score, problem text or '') for one dated item."""
    days = (expires_at - now).days
    when = expires_at.date() if hasattr(expires_at, 'date') else expires_at
    if expires_at < now:
        if auto_renew:
            return 60.0, f'date passed {when} (auto-renews: confirm and update the date)'
        return 0.0, f'expired {when}'
    if days <= window_days:
        if auto_renew:
            return 80.0, f'renews in {days} day(s) (auto-renew)'
        return 40.0, f'expires in {days} day(s) ({when})'
    return 100.0, ''


def _score_items(ctx, items, src, noun, none_text):
    """items: [(score or None, ref, problem)]. Unknown (None) items are listed
    as evidence but never scored."""
    if not items:
        return unknown(none_text, src)
    dated = [(s, r, p) for s, r, p in items if s is not None]
    undated = [(s, r, p) for s, r, p in items if s is None]
    problems = [r for s, r, p in sorted(dated, key=lambda x: x[0]) if s < 100]
    refs = (problems + [r for _s, r, _p in undated])[:MAX_LIST]
    if not dated:
        return unknown(f'No {noun} has a known expiry date ({len(undated)} without one), so expiry risk is not '
                       'measured.', src, refs=refs)
    value = sum(s for s, _r, _p in dated) / len(dated)
    text = (f'{len(problems)} of {len(dated)} {noun}(s) with a known date expire soon or have expired.'
            if problems else f'None of {len(dated)} {noun}(s) with a known date expires soon.')
    if undated:
        text += f' {len(undated)} {noun}(s) have no known date and are not counted.'
    return result(value, ctx.grade(value), ctx.now, src, refs, text)


@signal('technical', 'domain_expiry', 'Domain registrations', weight=1,
        description='Registration expiry of the domains documented in Customer 360 (documented date first, '
                    'then linked monitoring records, then the last RDAP answer). Domains without a known date '
                    'are listed, not scored.')
def domain_expiry(ctx: Context):
    src = 'Customer 360 domains'
    domains, maps, monitoring = _domain_data(ctx)
    window = _expiry_window('domain') if domains else 30
    items = []
    for d in domains:
        exp, source = _domain_expiry(d, maps.get(d.pk, {}), monitoring)
        url = _url('customer360:domain_detail', pk=d.pk)
        if exp is None:
            items.append((None, ref(d, f'{d.display_name}: expiry date unknown', url), ''))
            continue
        score, problem = _grade_expiry(exp, ctx.now, window, d.auto_renew)
        items.append((score, ref(d, f'{d.display_name}: {problem or "ok"} ({source})', url), problem))
    return _score_items(ctx, items, src, 'domain', 'No public domain is documented for this client.')


@signal('technical', 'certificate_expiry', 'TLS certificates', weight=1,
        description="Expiry of the TLS certificates of the client's domains and website monitors (monitor "
                    'readings, certificate expiry records, discovered handshakes). Monitoring sources are '
                    'skipped while Monitoring is switched off.')
def certificate_expiry(ctx: Context):
    src = 'Domains and website monitors'
    domains, maps, monitoring = _domain_data(ctx)
    window = _expiry_window('ssl')
    items = []
    linked_monitors, linked_exp = set(), set()
    for d in domains:
        if monitoring:
            linked_monitors.update(m.pk for m in d.website_monitors.all())
            if d.certificate_expiration_id:
                linked_exp.add(d.certificate_expiration_id)
        exp, source = _cert_expiry(d, maps.get(d.pk, {}), monitoring)
        if exp is None:
            continue            # a domain without a certificate reading is not a certificate
        score, problem = _grade_expiry(exp, ctx.now, window)
        items.append((score, ref(d, f'{d.display_name}: certificate {problem or "ok"} ({source})',
                                 _url('customer360:domain_detail', pk=d.pk)), problem))
    if monitoring:
        from monitoring.models import Expiration, WebsiteMonitor
        for m in (WebsiteMonitor.objects.filter(organization=ctx.client, is_enabled=True, ssl_expires_at__isnull=False)
                  .exclude(pk__in=linked_monitors)):
            score, problem = _grade_expiry(m.ssl_expires_at, ctx.now, window)
            items.append((score, ref(m, f'{m.name}: certificate {problem or "ok"} (monitor)',
                                     _url('monitoring:website_monitor_detail', m.pk)), problem))
        for e in (Expiration.objects.filter(organization=ctx.client, expiration_type='ssl_cert')
                  .exclude(pk__in=linked_exp)):
            score, problem = _grade_expiry(e.expires_at, ctx.now, window, e.auto_renew)
            items.append((score, ref(e, f'{e.name}: {problem or "ok"} (expiry record)',
                                     _url('monitoring:expiration_list')), problem))
    return _score_items(ctx, items, src, 'certificate',
                        'No certificate reading or expiry record exists for this client.')


# ---------------------------------------------------------------- hardware

@signal('technical', 'unsupported_hardware', 'Unsupported hardware', weight=1,
        description="Assets past the vendor's last day of support (asset or equipment model) or past their "
                    'end of life (vendor date, or purchase date plus lifespan), as on Customer operations. '
                    'Assets without any lifecycle date are not counted.')
def unsupported_hardware(ctx: Context):
    from assets.models import Asset
    src = 'Assets'
    base = Asset.objects.filter(organization=ctx.client, replaced_by__isnull=True)
    dated_q = (Q(vendor_end_of_support__isnull=False) | Q(vendor_end_of_life__isnull=False)
               | Q(purchase_date__isnull=False, lifespan_years__isnull=False)
               | Q(equipment_model__eos_date__isnull=False))
    assets = list(base.filter(dated_q).select_related('equipment_model').order_by('name')[:ASSET_SCAN_LIMIT])
    # Counted in the database, not from the scanned list: past ASSET_SCAN_LIMIT
    # the list is truncated and `total - len(assets)` would call dated assets
    # undated (the same approach as unsupported_os).
    counts = base.aggregate(total=Count('id'), dated=Count('id', filter=dated_q))
    total, undated = counts['total'], counts['total'] - counts['dated']
    if not assets:
        if total:
            return unknown(f'None of {total} asset(s) has an end-of-support or end-of-life date, so hardware '
                           'support is not measured.', src)
        return unknown('No assets are recorded for this client.', src)
    today = ctx.today
    scores, flagged = [], []
    for a in assets:
        eos = a.vendor_end_of_support or (a.equipment_model.eos_date if a.equipment_model_id else None)
        eol = a.get_end_of_life_date()
        url = _url('assets:asset_detail', a.pk)
        if eos and eos < today:
            scores.append(0.0)
            flagged.append((0, ref(a, f'{a.name}: out of vendor support since {eos}', url)))
        elif eol and eol < today:
            scores.append(50.0)
            label = 'end of life' if a.vendor_end_of_life else 'estimated end of life'
            flagged.append((1, ref(a, f'{a.name}: past {label} {eol}', url)))
        else:
            scores.append(100.0)
    value = sum(scores) / len(scores)
    refs = [r for _rank, r in sorted(flagged, key=lambda x: x[0])][:MAX_LIST]
    text = (f'{len(flagged)} of {len(assets)} asset(s) with lifecycle dates are out of support or past end of life.'
            if flagged else f'All {len(assets)} asset(s) with lifecycle dates are supported.')
    if undated:
        text += f' {undated} asset(s) have no lifecycle date and are not counted.'
    if counts['dated'] > len(assets):
        text += f' Only the first {ASSET_SCAN_LIMIT} assets with lifecycle dates are checked.'
    return result(value, ctx.grade(value), ctx.now, src, refs, text)


# ---------------------------------------------------------- operating systems

OS_FIELDS = ('id', 'organization_id', 'name', 'os_name', 'os_version')
# A release whose end of support is this close scores 50 (warning band);
# further out it scores 100, past it 0.
OS_WARNING_DAYS = 180


@signal('technical', 'unsupported_os', 'Unsupported operating systems', weight=1,
        description="Assets whose operating system (OS name and version) is a release past its publisher's "
                    'end of support (scored 0) or within 180 days of it (scored 50), from the release table of '
                    'the lifecycle findings. Assets without OS text, or naming a release the table does not '
                    'know, are listed or counted, not scored.')
def unsupported_os(ctx: Context):
    from assets.models import Asset
    from customer360.lifecycle import os_release
    src = 'Assets (operating system)'
    base = Asset.objects.filter(organization=ctx.client, replaced_by__isnull=True)
    has_os = ~Q(os_name='', os_version='')          # any OS text counts
    rows = list(base.filter(has_os).only(*OS_FIELDS).order_by('name')[:ASSET_SCAN_LIMIT])
    counts = base.aggregate(total=Count('id'), with_os=Count('id', filter=has_os))
    total, no_text = counts['total'], counts['total'] - counts['with_os']
    today = ctx.today
    scores, flagged, ending, unrecognised = [], [], [], []
    for a in rows:
        url = _url('assets:asset_detail', a.pk)
        hit = os_release(a)
        if hit is None:
            os_text = f'{a.os_name} {a.os_version}'.strip()
            unrecognised.append(ref(a, f'{a.name}: "{os_text}" has no known end-of-support date', url))
            continue
        label, end = hit
        if end < today:
            scores.append(0.0)
            flagged.append((end, ref(a, f'{a.name}: {label}, publisher support ended {end}', url)))
        elif (end - today).days <= OS_WARNING_DAYS:
            scores.append(50.0)
            ending.append((end, ref(a, f'{a.name}: {label}, publisher support ends {end} '
                                       f'(in {(end - today).days} day(s))', url)))
        else:
            scores.append(100.0)
    refs = ([r for _end, r in sorted(flagged, key=lambda x: x[0])]
            + [r for _end, r in sorted(ending, key=lambda x: x[0])] + unrecognised)[:MAX_LIST]
    if not scores:
        if not total:
            return unknown('No assets are recorded for this client.', src)
        if not rows:
            return unknown(f'None of {total} asset(s) records an operating system, so OS support is not '
                           'measured.', src)
        return unknown(f'None of {counts["with_os"]} asset(s) with an operating system names a release with a known '
                       'end-of-support date, so OS support is not measured.', src, refs=refs)
    value = sum(scores) / len(scores)
    if flagged or ending:
        text = f'{len(flagged)} of {len(scores)} asset(s) with a known OS release run one past its end of support.'
        if ending:
            text += (f' {len(ending)} run a release whose support ends within {OS_WARNING_DAYS} days '
                     '(scored half).')
    else:
        text = f'All {len(scores)} asset(s) with a known OS release are supported.'
    if unrecognised:
        text += f' {len(unrecognised)} asset(s) run a release with no known end-of-support date and are not counted.'
    if no_text:
        text += f' {no_text} asset(s) have no operating system recorded and are not counted.'
    if counts['with_os'] > len(rows):
        text += f' Only the first {ASSET_SCAN_LIMIT} assets with an operating system are checked.'
    return result(value, ctx.grade(value), ctx.now, src, refs, text)


# ------------------------------------------------------------ DNS findings

DNS_PENALTY = {'critical': 30, 'warning': 10, 'info': 2}
# Expiry findings are scored by domain_expiry / certificate_expiry.
EXPIRY_CODES = ('domain_expiry', 'cert_expiry')


@signal('security', 'dns_findings', 'DNS and e-mail findings', weight=1,
        description='Open findings of the public DNS checks (SPF, DMARC, MTA-STS, DNSSEC, nameservers, '
                    'certificate validity) on domains checked recently. Expiry findings are scored by the '
                    'expiry signals.')
def dns_findings(ctx: Context):
    from customer360.models import DomainFinding, DomainObservation
    src = 'Domain discovery'
    domains, _maps, _m = _domain_data(ctx)
    if not domains:
        return unknown('No public domain is documented for this client.', src)
    checked = [d for d in domains if d.discovery_enabled and d.last_discovery_ok_at]
    if not checked:
        return unknown('Public DNS checks are not turned on (or have not answered) for any domain.', src)
    cutoff = ctx.now - DomainObservation.STALE_AFTER
    fresh = [d for d in checked if d.last_discovery_ok_at >= cutoff]
    newest = _latest(*[d.last_discovery_ok_at for d in checked])
    if not fresh:
        return unknown('The public DNS checks have not answered recently; their findings cannot be trusted.',
                       src, status='stale', as_of=newest,
                       refs=[ref(d, f'{d.display_name}: last answer {d.last_discovery_ok_at:%Y-%m-%d}',
                                 _url('customer360:domain_detail', pk=d.pk)) for d in checked][:MAX_LIST])
    names = {d.pk: d.display_name for d in fresh}
    findings = list(DomainFinding.objects.filter(organization=ctx.client, status='open', domain_id__in=list(names))
                    .exclude(code__in=EXPIRY_CODES))
    findings.sort(key=lambda f: -DNS_PENALTY.get(f.severity, 0))
    value = max(0.0, 100.0 - sum(DNS_PENALTY.get(f.severity, 0) for f in findings))
    refs = [ref(f, f'{names[f.domain_id]}: {f.message}', _url('customer360:domain_detail', pk=f.domain_id))
            for f in findings][:MAX_LIST]
    text = (f'{len(findings)} open finding(s) on {len(fresh)} checked domain(s).' if findings
            else f'No open finding on {len(fresh)} checked domain(s).')
    if len(fresh) < len(domains):
        text += f' {len(domains) - len(fresh)} domain(s) are not checked recently and are not counted.'
    return result(value, ctx.grade(value), newest, src, refs, text)


# ----------------------------------------------------------------- security

@signal('security', 'security_controls', 'Required security controls', weight=2,
        description='Security control areas recorded as required that are verified compliant (or covered by '
                    'an active approved exception). Unverified, expired verifications and expired exceptions '
                    'count as gaps.')
def security_controls(ctx: Context):
    from customer360.models import SecurityControl, SecurityException
    from customer360.security_profile import profile_rows
    src = 'Customer 360 security profile'
    rows = profile_rows(ctx.client, ctx.now)
    required = [r for r in rows if r.control is not None
                and r.control.requirement == SecurityControl.REQ_REQUIRED]
    if not required:
        return unknown('No security control area is recorded as required for this client.', src)
    expired = {}
    for exc in (SecurityException.objects.filter(organization=ctx.client, revoked_at__isnull=True,
                                                 expires_on__lt=ctx.today).order_by('expires_on')):
        expired[exc.area] = exc
    url = tab_url(ctx.client, 'security')
    satisfied, gaps = 0, []
    for r in required:
        if r.is_compliant:
            satisfied += 1
            continue
        if r.exceptions:
            satisfied += 1          # an approved, unexpired deviation
            continue
        label = f'{r.label}: {r.posture_label}'
        if r.area in expired:
            label += f'; exception expired {expired[r.area].expires_on}'
        gaps.append(ref(r.control, label, url))
    value = 100.0 * satisfied / len(required)
    as_of = _latest(*[r.control.verified_at for r in required]) or ctx.now
    n_expired = sum(1 for r in required if r.verification_expired)
    text = (f'{satisfied} of {len(required)} required control area(s) are verified compliant or excepted.')
    if n_expired:
        text += f' {n_expired} verification(s) have expired.'
    return result(value, ctx.grade(value), as_of, src, gaps[:MAX_LIST], text)


# ------------------------------------------------------------------- backup

@signal('backup', 'backup_coverage', 'Backup coverage', weight=2,
        description='Servers, storage and critical systems (in a DR plan, or a high / critical service depends '
                    'on them) with confirmed backup: in an active backup plan and, where backup monitoring '
                    'reports them, a recent successful run.')
def backup_coverage(ctx: Context):
    from customer360 import backup_coverage as bc
    src = 'Customer 360 backup coverage'
    rows, truncated = bc.coverage(ctx.client, ctx.now)
    if not rows:
        return unknown('No server, storage or critical system is recorded for this client.', src)
    gaps = bc.gaps(rows)
    value = 100.0 * (len(rows) - len(gaps)) / len(rows)
    refs = [ref(r.asset, f'{r.asset.name}: {r.label}', _url('assets:asset_detail', r.asset.pk)) for r in gaps]
    text = (f'{len(gaps)} of {len(rows)} server(s) and critical system(s) lack confirmed backup.' if gaps
            else f'All {len(rows)} server(s) and critical system(s) have confirmed backup.')
    if truncated:
        text += f' Only the first {bc.CANDIDATE_LIMIT} systems are checked.'
    return result(value, ctx.grade(value), _latest(*[r.last_success_at for r in rows]) or ctx.now, src,
                  refs[:MAX_LIST], text)


# ---------------------------------------------------------- vendor renewals

@signal('technical', 'vendor_renewals', 'Vendor, cloud and hosting renewals', weight=1,
        description="Contract end dates of the client's active vendor accounts and renewal dates of its cloud "
                    'platforms and hosting services: lapsed or inside their notice period without auto-renew. Accounts without a '
                    'date are listed, not scored.')
def vendor_renewals(ctx: Context):
    from customer360.models import CloudService, CustomerVendorAccount
    from customer360 import domain_findings as df
    src = 'Customer 360 vendors, cloud and hosting services'
    items = []
    accounts = list(CustomerVendorAccount.objects.filter(organization=ctx.client, archived=False, is_active=True)
                    .select_related('vendor'))
    vurl = tab_url(ctx.client, 'vendors')
    for a in accounts:
        if a.contract_end is None:
            items.append((None, ref(a, f'{a}: no contract end date', vurl), ''))
            continue
        score, problem = _grade_expiry(df._aware(a.contract_end), ctx.now, a.renewal_notice_days, a.auto_renew)
        items.append((score, ref(a, f'{a}: contract {problem or "ok"}', vurl), problem))
    curl = tab_url(ctx.client, 'cloud')
    for s in CloudService.objects.filter(organization=ctx.client, archived=False, is_active=True,
                                         renewal_date__isnull=False):
        score, problem = _grade_expiry(df._aware(s.renewal_date), ctx.now, s.renewal_notice_days, s.auto_renew)
        items.append((score, ref(s, f'{s.name}: renewal {problem or "ok"}', curl), problem))
    from django.urls import reverse
    from customer360.models import HostingService
    for h in HostingService.objects.filter(organization=ctx.client, is_archived=False, renewal_date__isnull=False):
        score, problem = _grade_expiry(df._aware(h.renewal_date), ctx.now, h.renewal_notice_days, h.auto_renew)
        items.append((score, ref(h, f'{h.name}: hosting renewal {problem or "ok"}',
                                 reverse('customer360:hosting_detail', args=[h.pk])), problem))
    return _score_items(ctx, items, src, 'contract',
                        'No active vendor account, cloud or hosting renewal is recorded for this client.')


# ------------------------------------------------------------ documentation

@signal('documentation', 'profile_completeness', 'Profile completeness', weight=2,
        description='Share of the Customer 360 profile areas that are documented: profile, key contact roles, '
                    'domains, vendors, facilities, ISP accounts, cloud services, backup and DR plans, security '
                    'requirements, badge procedures. An area that does not apply (no locations, no WAN circuits, '
                    'no access control system) is left out; a '
                    'missing area counts against the score once any area is documented.')
def profile_completeness(ctx: Context):
    from customer360.completeness import profile_areas
    src = 'Customer 360 profile'
    areas = [a for a in profile_areas(ctx.client) if a[3] is not None]
    done = [a for a in areas if a[3]]
    missing = [a for a in areas if not a[3]]
    if not done:
        # Customer 360 not started for this client: listed, not scored (a client
        # with no data at all keeps "no score" rather than a documentation-only 0).
        return unknown('Nothing is documented in the Customer 360 profile yet, so completeness is not scored '
                       'until the first area is documented.', src,
                       refs=[_area_ref(ctx.client, key, f'Missing: {label}', tab)
                             for key, label, tab, _s in missing][:MAX_LIST])
    value = 100.0 * len(done) / len(areas)
    refs = [_area_ref(ctx.client, key, f'Missing: {label}', tab) for key, label, tab, _s in missing]
    text = (f'{len(done)} of {len(areas)} profile areas are documented.' if missing
            else f'All {len(areas)} applicable profile areas are documented.')
    return result(value, ctx.grade(value), ctx.now, src, refs[:MAX_LIST], text)


def _record_states(ctx):
    from customer360.completeness import record_states
    return _memo(ctx, 'c360_record_states', lambda: record_states([ctx.client.pk], now=ctx.now)[ctx.client.pk])


def _state_refs(states):
    return [ref(s.obj, f'{s.label}: {s.obj} ({s.note})', s.url) for s in states[:MAX_LIST]]


@signal('documentation', 'verification_coverage', 'Verified records', weight=1,
        description='Share of the Customer 360 records (profile, contact roles, facilities, infrastructure, '
                    'cloud services, domains, vendor accounts, security controls, backup and DR plans) that a '
                    'person has verified. '
                    'Records marked not applicable are left out; unknown, pending and missing count as not '
                    'verified.')
def verification_coverage(ctx: Context):
    from customer360.completeness import STALE, VERIFIED
    src = 'Customer 360 record verification'
    states = [s for s in _record_states(ctx) if s.state != 'not_applicable']
    if not states:
        return unknown('No Customer 360 record exists to verify for this client.', src)
    verified = [s for s in states if s.state in (VERIFIED, STALE)]
    unverified = [s for s in states if s.state not in (VERIFIED, STALE)]
    value = 100.0 * len(verified) / len(states)
    as_of = _latest(*[s.row.last_verified_at for s in verified])
    text = (f'{len(verified)} of {len(states)} record(s) are verified.' if unverified
            else f'All {len(states)} record(s) are verified.')
    return result(value, ctx.grade(value), as_of, src, _state_refs(unverified), text)


@signal('documentation', 'stale_verifications', 'Verification freshness', weight=1,
        description='Share of the verified Customer 360 records whose re-verification is not overdue '
                    '(each record kind has its own frequency).')
def stale_verifications(ctx: Context):
    from customer360.completeness import STALE, VERIFIED
    src = 'Customer 360 record verification'
    verified = [s for s in _record_states(ctx) if s.state in (VERIFIED, STALE)]
    if not verified:
        return unknown('No Customer 360 record has been verified yet.', src)
    stale = [s for s in verified if s.state == STALE]
    value = 100.0 * (len(verified) - len(stale)) / len(verified)
    as_of = _latest(*[s.row.last_verified_at for s in verified])
    text = (f'{len(stale)} of {len(verified)} verified record(s) are overdue for re-verification.' if stale
            else f'All {len(verified)} verified record(s) are current.')
    return result(value, ctx.grade(value), as_of, src, _state_refs(stale), text)
