"""Pages of the domains register (116.8) and discovery actions (116.9).

No view here performs a network lookup on GET. "Check now" is a POST, needs
the edit permission, is rate-limited per domain and runs inside a fixed time
budget (``domain_discovery.CHECK_NOW_BUDGET``).
"""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from customer360 import domain_findings as dfind
from customer360.domain_access import can_edit, domain_or_404, org_or_404
from customer360.models import CustomerDomain, DomainObservation
from customer360.models.domains import normalise_nameservers
from customer360.verification import verification_for, verifications_for

CHECK_NOW_COOLDOWN = 60
EXPIRY_SOON_DAYS = 30  # fallback when the install's warning windows cannot be read


def _audit(request, action, domain, description, extra=None):
    from audit.models import AuditLog
    from core.client_ip import get_client_ip
    try:
        ip = get_client_ip(request)
    except Exception:
        ip = None
    AuditLog.log(user=request.user, action=action, organization=domain.organization,
                 object_type='customer360.CustomerDomain', object_id=domain.pk,
                 object_repr=domain.display_name[:255], description=description,
                 ip_address=ip, user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                 path=request.path[:500], extra_data=extra or {})


# -- expiry badges --------------------------------------------------------------------

def expiry_windows():
    """(domain_days, certificate_days): the install's expiry warning windows, the same ones the
    domain findings and expiry e-mails use, read once per request."""
    try:
        from core.models import SystemSetting
        s = SystemSetting.get_settings_for_request()
        return (int(getattr(s, 'domain_expiry_warning_days', 0) or EXPIRY_SOON_DAYS),
                int(getattr(s, 'ssl_expiry_warning_days', 0) or EXPIRY_SOON_DAYS))
    except Exception:
        return EXPIRY_SOON_DAYS, EXPIRY_SOON_DAYS


def badge(expires_at, source='', soon_days=None):
    """{'state', 'label', 'css'} for an expiry datetime (None = unknown). `soon_days` is the
    warning window (see expiry_windows); without it the fixed fallback applies."""
    if expires_at is None:
        return {'state': 'unknown', 'label': 'Unknown', 'css': 'bg-secondary', 'date': None, 'source': ''}
    now = timezone.now()
    days = (expires_at - now).days
    when = timezone.localtime(expires_at).date()
    if expires_at < now:
        state, css, label = 'expired', 'bg-danger', f'Expired {when}'
    elif days <= (soon_days if soon_days is not None else EXPIRY_SOON_DAYS):
        state, css, label = 'soon', 'bg-warning text-dark', f'{when} ({days} d)'
    else:
        state, css, label = 'ok', 'bg-success', str(when)
    if source == 'discovered':
        label += ' · discovered'
    return {'state': state, 'label': label, 'css': css, 'date': when, 'source': source}


# -- documented vs discovered ------------------------------------------------------------

def _date_value(v):
    return v[:10] if v else None


def _discovered(field, obs_map):
    """(value, observation) for one acceptable field from the newest successful
    observation of its source (which may be stale; the caller shows that)."""
    def ok(source):
        return (obs_map.get(source) or {}).get('ok')

    if field in ('registrar', 'registered_on', 'expires_on'):
        obs = ok('rdap')
        if not obs:
            return None, None
        v = obs.parsed.get(field)
        return (_date_value(v) if field != 'registrar' else (v or None)), obs
    if field in ('nameservers', 'dnssec', 'spf_record', 'dmarc_record'):
        obs = ok('dns')
        if not obs:
            return None, None
        p = obs.parsed
        if field == 'nameservers':
            ns = p.get('nameservers')
            return ('\n'.join(ns) if ns else None), obs
        if field == 'dnssec':
            ds = (p.get('dnssec') or {}).get('ds')
            return ({True: 'enabled', False: 'disabled'}.get(ds)), obs
        key = 'spf' if field == 'spf_record' else 'dmarc'
        return (p.get(key) or None), obs
    if field == 'mta_sts_mode':
        dns_obs = ok('dns')
        if not dns_obs or dns_obs.parsed.get('mta_sts_txt') is None:
            return None, None
        if dns_obs.parsed.get('mta_sts_txt') == '':
            return 'absent', dns_obs
        obs = ok('mta_sts')
        if obs and obs.parsed.get('valid'):
            return obs.parsed.get('mode'), obs
        return None, None
    if field == 'tls_provider':
        cands = [o for o in (ok('monitor'), ok('tls')) if o and o.parsed.get('issuer')]
        if not cands:
            return None, None
        obs = max(cands, key=lambda o: o.observed_at)
        return obs.parsed.get('issuer'), obs
    return None, None


ACCEPTABLE = [
    ('registrar', 'Registrar'),
    ('registered_on', 'Registered'),
    ('expires_on', 'Expires'),
    ('nameservers', 'Nameservers'),
    ('dnssec', 'DNSSEC'),
    ('spf_record', 'SPF'),
    ('dmarc_record', 'DMARC'),
    ('mta_sts_mode', 'MTA-STS mode'),
    ('tls_provider', 'TLS certificate provider'),
]
ACCEPTABLE_FIELDS = dict(ACCEPTABLE)


def _documented(domain, field):
    v = getattr(domain, field)
    if isinstance(v, date):
        return v.isoformat()
    if field == 'dnssec' and v == 'unknown':
        return ''
    return v or ''


def _same(field, documented, discovered):
    if field == 'nameservers':
        return normalise_nameservers(documented.splitlines()) == normalise_nameservers(discovered.splitlines())
    return ' '.join(str(documented).split()).casefold() == ' '.join(str(discovered).split()).casefold()


def comparison(domain, obs_map):
    rows = []
    for field, label in ACCEPTABLE:
        documented = _documented(domain, field)
        value, obs = _discovered(field, obs_map)
        differs = value is not None and documented != '' and not _same(field, documented, value)
        rows.append({
            'field': field, 'label': label, 'documented': documented, 'discovered': value,
            'observed_at': obs.observed_at if obs else None, 'stale': bool(obs and obs.is_stale),
            'source': obs.get_source_display() if obs else '',
            'differs': differs,
            'can_accept': bool(value is not None and obs and not obs.is_stale
                               and (documented == '' or differs)),
        })
    return rows


def _source_rows(obs_map):
    rows = []
    for source, label in DomainObservation.SOURCE_CHOICES:
        slot = obs_map.get(source)
        if not slot:
            continue
        latest, ok = slot['latest'], slot['ok']
        rows.append({'source': source, 'label': label, 'latest': latest, 'ok': ok,
                     'stale': bool(ok and ok.is_stale), 'current': bool(ok and latest and ok.pk == latest.pk
                                                                         and not ok.is_stale)})
    return rows


# -- list / create / edit / archive ------------------------------------------------------

@login_required
def domain_list(request, org_id):
    org = org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    qs = (CustomerDomain.objects.filter(organization=org, is_archived=show_archived)
          .select_related('domain_expiration', 'certificate_expiration')
          .prefetch_related('website_monitors')
          .annotate(open_findings=Count('findings', filter=Q(findings__status='open'))))
    domains = list(qs)
    # Latest successful RDAP / certificate observation per domain, one query.
    obs_by_domain = {}
    if domains:
        for obs in (DomainObservation.objects.filter(domain__in=domains, status='ok',
                                                     source__in=('rdap', 'tls'))
                    .order_by('domain_id', 'source', '-observed_at').only(
                        'id', 'domain_id', 'source', 'status', 'parsed', 'observed_at')):
            slot = obs_by_domain.setdefault(obs.domain_id, {}).setdefault(obs.source, {'latest': obs, 'ok': None})
            if slot['ok'] is None:
                slot['ok'] = obs
    rows = []
    dom_days, cert_days = expiry_windows()
    verifs = verifications_for(domains)   # 116.41, one query
    for d in domains:
        obs_map = obs_by_domain.get(d.pk, {})
        exp, src = dfind.effective_domain_expiry(d, obs_map)
        cert, csrc, _ = dfind.effective_cert_expiry(d, obs_map)
        rows.append({'domain': d, 'domain_badge': badge(exp, src, dom_days), 'cert_badge': badge(cert, csrc, cert_days),
                     'verification': verifs.get(d.pk)})
    return render(request, 'customer360/domain_list.html', {
        'org': org, 'rows': rows, 'show_archived': show_archived, 'can_edit': can_edit(request, org),
        'archived_count': CustomerDomain.objects.filter(organization=org, is_archived=True).count(),
    })


def _form_page(request, org, form, domain=None):
    return render(request, 'customer360/domain_form.html', {
        'org': org, 'form': form, 'domain': domain,
        'action': 'Save changes' if domain else 'Add domain',
    })


@login_required
def domain_create(request, org_id):
    from customer360.domain_forms import CustomerDomainForm
    org = org_or_404(request, org_id, edit=True)
    if request.method == 'POST':
        form = CustomerDomainForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                domain = form.save(commit=False)
                domain.organization = org
                domain.created_by = domain.updated_by = request.user
                domain.save()
                form.save_m2m()
                _audit(request, 'create', domain, f'Domain {domain.name} added to the register')
            messages.success(request, f'{domain.display_name} added.')
            return redirect('customer360:domain_detail', pk=domain.pk)
    else:
        form = CustomerDomainForm(organization=org, user=request.user)
    return _form_page(request, org, form)


@login_required
def domain_edit(request, pk):
    from customer360.domain_forms import CustomerDomainForm
    domain = domain_or_404(request, pk, edit=True)
    org = domain.organization
    if request.method == 'POST':
        before = {f: getattr(domain, f) for f in CustomerDomainForm.Meta.fields if f != 'website_monitors'}
        before_monitors = sorted(domain.website_monitors.values_list('pk', flat=True))
        form = CustomerDomainForm(request.POST, instance=domain, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                domain = form.save(commit=False)
                domain.updated_by = request.user
                domain.save()
                form.save_m2m()
                changed = sorted(f for f, v in before.items() if getattr(domain, f) != v)
                if sorted(domain.website_monitors.values_list('pk', flat=True)) != before_monitors:
                    changed.append('website_monitors')
                _audit(request, 'update', domain, f'Domain {domain.name} updated',
                       {'changed_fields': changed})
            dfind.sync_findings(domain)
            messages.success(request, 'Saved.')
            return redirect('customer360:domain_detail', pk=domain.pk)
    else:
        form = CustomerDomainForm(instance=domain, organization=org, user=request.user)
    return _form_page(request, org, form, domain)


@login_required
@require_POST
def domain_archive(request, pk):
    domain = domain_or_404(request, pk, edit=True)
    archive = request.POST.get('archive', '1') == '1'
    domain.is_archived = archive
    domain.archived_at = timezone.now() if archive else None
    domain.updated_by = request.user
    domain.save(update_fields=['is_archived', 'archived_at', 'updated_by', 'updated_at'])
    _audit(request, 'update', domain, f'Domain {domain.name} {"archived" if archive else "restored"}')
    dfind.sync_findings(domain)
    messages.success(request, f'{domain.display_name} {"archived" if archive else "restored"}.')
    return redirect('customer360:domain_detail', pk=domain.pk)


# -- detail ------------------------------------------------------------------------------

@login_required
def domain_detail(request, pk):
    domain = domain_or_404(request, pk)
    obs_map = dfind.latest_observations(domain)
    exp, src = dfind.effective_domain_expiry(domain, obs_map)
    cert, csrc, cert_checked = dfind.effective_cert_expiry(domain, obs_map)
    credential = None
    if domain.credential_id:
        from vault.permissions import visible_passwords
        credential = visible_passwords(request.user).filter(pk=domain.credential_id).only(
            'id', 'title', 'organization_id').first()
    dns_slot = obs_map.get('dns') or {}
    dom_days, cert_days = expiry_windows()
    return render(request, 'customer360/domain_detail.html', {
        'org': domain.organization, 'domain': domain, 'can_edit': can_edit(request, domain.organization),
        'domain_badge': badge(exp, src, dom_days), 'cert_badge': badge(cert, csrc, cert_days), 'cert_checked_at': cert_checked,
        'monitors': list(domain.website_monitors.all()),
        'findings': dfind.sorted_findings(domain.findings.filter(status='open')),
        'comparison': comparison(domain, obs_map),
        'sources': _source_rows(obs_map),
        'dns_ok': dns_slot.get('ok'),
        'credential': credential, 'credential_hidden': bool(domain.credential_id and credential is None),
        'verification': verification_for(domain), 'next': request.get_full_path(),
    })


# -- discovery actions -------------------------------------------------------------------

@login_required
@require_POST
def domain_check_now(request, pk):
    domain = domain_or_404(request, pk, edit=True)
    if domain.is_archived:
        messages.error(request, 'Archived domains are not checked.')
        return redirect('customer360:domain_detail', pk=domain.pk)
    if not cache.add(f'c360:domain-check:{domain.pk}', 1, CHECK_NOW_COOLDOWN):
        messages.warning(request, 'This domain was checked less than a minute ago. Try again shortly.')
        return redirect('customer360:domain_detail', pk=domain.pk)
    from customer360.domain_discovery import CHECK_NOW_BUDGET, discover_domain
    observations = discover_domain(domain, budget_seconds=CHECK_NOW_BUDGET, triggered_by='check_now')
    summary = {o.source: o.status for o in observations}
    _audit(request, 'update', domain, f'Public discovery run for {domain.name}', {'results': summary})
    bad = [k for k, v in summary.items() if v != 'ok']
    if bad:
        messages.warning(request, 'Check finished; not available or failed: ' + ', '.join(bad) + '.')
    else:
        messages.success(request, 'Check finished.')
    return redirect('customer360:domain_detail', pk=domain.pk)


@login_required
@require_POST
def domain_accept(request, pk):
    domain = domain_or_404(request, pk, edit=True)
    field = request.POST.get('field', '')
    if field not in ACCEPTABLE_FIELDS:
        messages.error(request, 'That value cannot be accepted.')
        return redirect('customer360:domain_detail', pk=domain.pk)
    obs_map = dfind.latest_observations(domain)
    value, obs = _discovered(field, obs_map)
    if value is None or obs is None or obs.is_stale:
        messages.error(request, 'There is no current discovered value to accept. Run a check first.')
        return redirect('customer360:domain_detail', pk=domain.pk)
    old = _documented(domain, field)
    new = value
    if field in ('registered_on', 'expires_on'):
        new = date.fromisoformat(value)
    with transaction.atomic():
        setattr(domain, field, new)
        domain.updated_by = request.user
        domain.save(update_fields=[field, 'updated_by', 'updated_at'])
        _audit(request, 'update', domain, f'Accepted discovered {ACCEPTABLE_FIELDS[field]} for {domain.name}', {
            'field': field, 'old': old, 'new': str(value), 'observation_id': obs.pk,
            'observation_source': obs.source, 'observed_at': obs.observed_at.isoformat(),
        })
    dfind.sync_findings(domain)
    messages.success(request, f'{ACCEPTABLE_FIELDS[field]} updated from the discovered value.')
    return redirect('customer360:domain_detail', pk=domain.pk)


# -- link existing monitors ---------------------------------------------------------------

def _host(url):
    from urllib.parse import urlsplit
    try:
        return (urlsplit(url).hostname or '').lower().rstrip('.')
    except ValueError:
        return ''


def _covers(domain_name, host):
    return bool(host) and (host == domain_name or host.endswith('.' + domain_name))


def link_candidates(org):
    """Existing monitors and expiration rows of ``org`` that belong to a
    registered domain and are not linked yet. Nothing is copied."""
    from monitoring.models import Expiration, WebsiteMonitor
    domains = list(CustomerDomain.objects.filter(organization=org, is_archived=False)
                   .prefetch_related('website_monitors'))
    # Longest name first, so shop.example.com wins over example.com.
    domains.sort(key=lambda d: -len(d.name))
    monitors = list(WebsiteMonitor.objects.filter(organization=org))
    expirations = list(Expiration.objects.filter(organization=org, expiration_type__in=('domain', 'ssl_cert')))
    out = []
    for m in monitors:
        host = _host(m.url)
        d = next((d for d in domains if _covers(d.name, host)), None)
        if d and m not in d.website_monitors.all():
            out.append({'value': f'{d.pk}:monitor:{m.pk}', 'domain': d, 'kind': 'Website monitor',
                        'label': f'{m.name} ({m.url})',
                        'detail': (f'TLS expires {timezone.localtime(m.ssl_expires_at).date()}'
                                   if m.ssl_expires_at else 'no certificate read yet')})
    for e in expirations:
        hosts = [_host(e.related_url)] if e.related_url else []
        from customer360.domain_names import normalize_domain
        try:
            hosts.append(normalize_domain(e.name, allow_internal=True))
        except Exception:
            pass
        d = next((d for d in domains for h in hosts if _covers(d.name, h)), None)
        if d is None:
            continue
        slot = 'domain_expiration' if e.expiration_type == 'domain' else 'certificate_expiration'
        if getattr(d, f'{slot}_id'):
            continue
        out.append({'value': f'{d.pk}:{slot}:{e.pk}', 'domain': d,
                    'kind': e.get_expiration_type_display(), 'label': e.name,
                    'detail': f'expires {timezone.localtime(e.expires_at).date()}'})
    out.sort(key=lambda c: (c['domain'].name, c['kind'], c['label']))
    return out


@login_required
def link_monitors(request, org_id):
    org = org_or_404(request, org_id, edit=True)
    candidates = link_candidates(org)
    if request.method == 'POST':
        allowed = {c['value']: c for c in candidates}
        chosen = [v for v in request.POST.getlist('link') if v in allowed]
        linked, skipped = 0, 0
        with transaction.atomic():
            for value in chosen:
                c = allowed[value]
                d_pk, kind, obj_pk = value.split(':')
                d = CustomerDomain.objects.select_for_update().get(pk=int(d_pk), organization=org)
                if kind == 'monitor':
                    d.website_monitors.add(int(obj_pk))
                elif getattr(d, f'{kind}_id'):
                    skipped += 1
                    continue
                else:
                    setattr(d, f'{kind}_id', int(obj_pk))
                    d.save(update_fields=[f'{kind}', 'updated_at'])
                linked += 1
                _audit(request, 'update', d, f'Linked existing {c["kind"].lower()} "{c["label"]}" to {d.name}',
                       {'link': kind, 'object_id': int(obj_pk)})
        if linked:
            messages.success(request, f'Linked {linked} existing record(s).')
        if skipped:
            messages.warning(request, f'{skipped} skipped: the domain already had a record of that kind linked.')
        if not chosen:
            messages.info(request, 'Nothing selected; nothing linked.')
        return redirect('customer360:domain_list', org_id=org.pk)
    return render(request, 'customer360/domain_link_monitors.html', {'org': org, 'candidates': candidates})
