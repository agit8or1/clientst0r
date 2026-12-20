"""Findings and alerts for registered domains (116.9).

``evaluate(domain)`` derives problems from the documented record and the
latest *fresh, successful* observation of each source. A source with no fresh
successful observation is "not evaluated": its findings are neither raised nor
resolved, so a DNS outage on our side never closes (or invents) a finding.

``sync_findings(domain)`` writes them to ``DomainFinding`` (one row per domain
and code). ``notify_findings(settings)`` e-mails open findings whose key has
not been sent yet, through the same mailer helpers and recipients as the
expiry notifications; the key changes only when the problem changes, so a run
never repeats an alert and a fixed-then-broken-again problem alerts again.

Expiry (domain registration and certificate) is alerted through the existing
expiry path: ``expiry_due`` feeds ``monitoring.expiry_notifications.
collect_domain_due`` / ``collect_ssl_due`` for domains whose expiry is not
already covered by a linked Expiration row or website monitor, so the same
expiry is never mailed twice.
"""
from datetime import datetime, time as dt_time, timedelta

from django.urls import reverse
from django.utils import timezone

EXPIRY_CODES = ('domain_expiry', 'cert_expiry')

# code -> the source whose freshness decides whether it is evaluated.
CODE_SOURCE = {
    'domain_expiry': 'documented',
    'cert_expiry': 'cert',
    'cert_invalid': 'cert',
    'domain_not_found': 'dns',
    'spf_missing': 'dns',
    'spf_multiple': 'dns',
    'spf_pass_all': 'dns',
    'spf_too_many_lookups': 'dns',
    'dmarc_missing': 'dns',
    'dmarc_none': 'dns',
    'dkim_missing': 'dns',
    'dnssec_broken': 'dns',
    'ns_mismatch': 'dns',
    'mta_sts_mismatch': 'mta_sts',
}
SEVERITY_ORDER = {'critical': 0, 'warning': 1, 'info': 2}


def _aware(d):
    if d is None:
        return None
    if isinstance(d, datetime):
        return d if timezone.is_aware(d) else timezone.make_aware(d)
    return timezone.make_aware(datetime.combine(d, dt_time.min))


def _parse_iso(value):
    if not value:
        return None
    try:
        if len(value) == 10:
            return _aware(datetime.strptime(value, '%Y-%m-%d').date())  # noqa: DTZ007 - a calendar date, no instant (117.137)
        return _aware(datetime.fromisoformat(value))
    except ValueError:
        return None


def latest_observations(domain):
    """{source: {'latest': obs, 'ok': latest ok obs}}. One query over the
    pruned history (at most KEEP_OBSERVATIONS per source), without the raw
    answers."""
    out = {}
    for obs in domain.observations.defer('raw').order_by('-observed_at', '-id'):
        slot = out.setdefault(obs.source, {'latest': None, 'ok': None})
        if slot['latest'] is None:
            slot['latest'] = obs
        if slot['ok'] is None and obs.status == 'ok':
            slot['ok'] = obs
    return out


def fresh_ok(obs_map, source):
    slot = obs_map.get(source) or {}
    obs = slot.get('ok')
    if obs is None or obs.is_stale:
        return None
    return obs


def cert_observation(obs_map):
    """The newest fresh certificate reading, from a monitor or a handshake."""
    candidates = [o for o in (fresh_ok(obs_map, 'monitor'), fresh_ok(obs_map, 'tls')) if o]
    return max(candidates, key=lambda o: o.observed_at) if candidates else None


def effective_domain_expiry(domain, obs_map=None):
    """(datetime, source label) — documented first, then linked records, then
    the last successful RDAP answer (labelled as discovered)."""
    if domain.expires_on:
        return _aware(domain.expires_on), 'documented'
    if domain.domain_expiration_id and domain.domain_expiration:
        return domain.domain_expiration.expires_at, 'expiration'
    for m in domain.website_monitors.all():
        if m.domain_expires_at:
            return m.domain_expires_at, 'monitor'
    obs_map = obs_map if obs_map is not None else latest_observations(domain)
    rdap = (obs_map.get('rdap') or {}).get('ok')
    if rdap and rdap.parsed.get('expires_on'):
        return _parse_iso(rdap.parsed['expires_on']), 'discovered'
    return None, ''


def effective_cert_expiry(domain, obs_map=None):
    for m in domain.website_monitors.all():
        if m.ssl_expires_at:
            return m.ssl_expires_at, 'monitor', m.last_checked_at
    if domain.certificate_expiration_id and domain.certificate_expiration:
        return domain.certificate_expiration.expires_at, 'expiration', None
    obs_map = obs_map if obs_map is not None else latest_observations(domain)
    tls = (obs_map.get('tls') or {}).get('ok')
    if tls and tls.parsed.get('expires_at'):
        return _parse_iso(tls.parsed['expires_at']), 'discovered', tls.observed_at
    return None, '', None


def _window(kind):
    from core.models import SystemSetting
    s = SystemSetting.get_settings_for_request()
    field = 'domain_expiry_warning_days' if kind == 'domain' else 'ssl_expiry_warning_days'
    return int(getattr(s, field, 30) or 30)


def _finding(code, severity, message, detail=None, key_extra=''):
    return {'code': code, 'severity': severity, 'message': message[:500], 'detail': detail or {},
            'key': f'{code}:{key_extra}'[:200]}


def evaluate(domain, obs_map=None):
    """Returns (findings, evaluated_sources)."""
    obs_map = obs_map if obs_map is not None else latest_observations(domain)
    now = timezone.now()
    findings, evaluated = [], {'documented'}

    expires, source = effective_domain_expiry(domain, obs_map)
    if expires is not None and expires <= now + timedelta(days=_window('domain')):
        phase = 'expired' if expires < now else 'warning'
        what = 'expired' if phase == 'expired' else 'expires'
        findings.append(_finding(
            'domain_expiry', 'critical' if phase == 'expired' else 'warning',
            f'Domain registration {what} {timezone.localtime(expires).date()} ({source}).',
            {'expires_at': expires.isoformat(), 'source': source}, f'{expires.date()}:{phase}'))

    cert = cert_observation(obs_map)
    cert_exp, cert_source, _ = effective_cert_expiry(domain, obs_map)
    if cert is not None or cert_source in ('monitor', 'expiration'):
        evaluated.add('cert')
    if 'cert' in evaluated:
        if cert is not None and cert.parsed.get('valid') is False:
            findings.append(_finding('cert_invalid', 'warning',
                                     f'Certificate for {cert.parsed.get("host")} did not verify: '
                                     f'{cert.parsed.get("verify_error", "")}',
                                     {'host': cert.parsed.get('host')}, cert.parsed.get('host', '')))
        if cert_exp is not None and cert_exp <= now + timedelta(days=_window('ssl')):
            phase = 'expired' if cert_exp < now else 'warning'
            findings.append(_finding(
                'cert_expiry', 'critical' if phase == 'expired' else 'warning',
                f'TLS certificate {"expired" if phase == "expired" else "expires"} '
                f'{timezone.localtime(cert_exp).date()} ({cert_source}).',
                {'expires_at': cert_exp.isoformat(), 'source': cert_source}, f'{cert_exp.date()}:{phase}'))

    dns_obs = fresh_ok(obs_map, 'dns')
    if dns_obs is not None:
        evaluated.add('dns')
        p = dns_obs.parsed
        findings.extend(_dns_findings(domain, p))
        if p.get('mta_sts_txt') is not None:
            sts_obs = fresh_ok(obs_map, 'mta_sts')
            if not p.get('mta_sts_txt') or sts_obs is not None:
                evaluated.add('mta_sts')
                findings.extend(_mta_sts_findings(domain, p, sts_obs))
    return findings, evaluated


def _dns_findings(domain, p):
    out = []
    if p.get('exists') is False:
        out.append(_finding('domain_not_found', 'critical', 'The domain does not exist in public DNS (NXDOMAIN).'))
        return out
    spf, spfs = p.get('spf'), p.get('spf_records')
    if spf is not None:
        if not spf:
            out.append(_finding('spf_missing', 'warning', 'No SPF record is published.'))
        else:
            if spfs and len(spfs) > 1:
                out.append(_finding('spf_multiple', 'warning',
                                    f'{len(spfs)} SPF records are published; receivers treat this as an error.',
                                    key_extra=str(len(spfs))))
            if p.get('spf_pass_all'):
                out.append(_finding('spf_pass_all', 'critical',
                                    'SPF ends in +all: every server on the internet may send as this domain.'))
            count = p.get('spf_lookup_count') or 0
            if count > 10:
                partial = ' (at least; some includes could not be read)' if p.get('spf_lookup_count_partial') else ''
                out.append(_finding('spf_too_many_lookups', 'warning',
                                    f'SPF needs {count} DNS lookups{partial}; the limit is 10.',
                                    {'count': count}, str(count)))
    dmarc = p.get('dmarc')
    if dmarc is not None:
        if not dmarc:
            out.append(_finding('dmarc_missing', 'warning', 'No DMARC record is published at _dmarc.'))
        elif p.get('dmarc_policy') in ('none', ''):
            out.append(_finding('dmarc_none', 'warning',
                                'DMARC policy is p=none: failing mail is reported but still delivered.'))
    missing = sorted(sel for sel, rec in (p.get('dkim') or {}).items() if rec == '')
    if missing:
        out.append(_finding('dkim_missing', 'warning',
                            'No DKIM key found for selector(s): ' + ', '.join(missing) + '.',
                            {'selectors': missing}, ','.join(missing)))
    dnssec = (p.get('dnssec') or {}).get('state')
    if dnssec == 'broken':
        out.append(_finding('dnssec_broken', 'critical',
                            'DNSSEC is broken: the parent publishes a DS record but the zone does not validate.'))
    documented = domain.nameserver_list()
    discovered = p.get('nameservers')
    if documented and discovered and documented != sorted(discovered):
        out.append(_finding('ns_mismatch', 'warning',
                            'Nameservers differ from the documented ones. Discovered: ' + ', '.join(discovered),
                            {'documented': documented, 'discovered': discovered}, ','.join(discovered)))
    return out


def _mta_sts_findings(domain, p, sts_obs):
    problems = []
    txt = p.get('mta_sts_txt')
    documented = domain.mta_sts_mode
    if not txt:
        if documented in ('none', 'testing', 'enforce'):
            problems.append(f'documented mode is {documented} but no _mta-sts record is published')
    else:
        policy = sts_obs.parsed if sts_obs else {}
        if not policy.get('policy_found'):
            problems.append('_mta-sts record is published but the policy file is missing '
                            f'({policy.get("reason", "not found")})')
        elif not policy.get('valid'):
            problems.append('the policy file is not a valid STSv1 policy')
        else:
            mode = policy.get('mode')
            if documented and documented != mode:
                problems.append(f'policy mode is {mode}, documented {documented}')
            mx_hosts = [m['host'] for m in (p.get('mx') or []) if m.get('host') and m['host'] != '.']
            uncovered = [h for h in mx_hosts if not _mx_ok(h, policy.get('mx') or [])]
            if uncovered and mode in ('testing', 'enforce'):
                problems.append('MX host(s) not covered by the policy: ' + ', '.join(uncovered))
    if not problems:
        return []
    return [_finding('mta_sts_mismatch', 'warning', 'MTA-STS mismatch: ' + '; '.join(problems) + '.',
                     {'problems': problems}, '|'.join(problems))]


def _mx_ok(host, patterns):
    from customer360.domain_discovery import mx_matches_policy
    return mx_matches_policy(host, patterns)


def sync_findings(domain):
    """Upsert open findings for the evaluated sources; resolve the ones that
    went away. Returns the open findings."""
    from customer360.models import DomainFinding
    now = timezone.now()
    existing = {f.code: f for f in DomainFinding.objects.filter(domain=domain)}
    if domain.is_archived:
        for f in existing.values():
            if f.status == 'open':
                f.status, f.resolved_at, f.notified_key = 'resolved', now, ''
                f.save(update_fields=['status', 'resolved_at', 'notified_key'])
        return []
    findings, evaluated = evaluate(domain)
    seen = set()
    for item in findings:
        seen.add(item['code'])
        row = existing.get(item['code'])
        if row is None:
            DomainFinding.objects.create(
                organization_id=domain.organization_id, domain=domain, code=item['code'],
                severity=item['severity'], message=item['message'], detail=item['detail'], key=item['key'],
                first_seen_at=now, last_seen_at=now)
            continue
        if row.status != 'open':
            row.status, row.first_seen_at, row.resolved_at = 'open', now, None
        row.severity, row.message, row.detail, row.key = (item['severity'], item['message'],
                                                          item['detail'], item['key'])
        row.last_seen_at = now
        row.save()
    for code, row in existing.items():
        if code in seen or row.status != 'open':
            continue
        if CODE_SOURCE.get(code) in evaluated:
            row.status, row.resolved_at, row.notified_key = 'resolved', now, ''
            row.save(update_fields=['status', 'resolved_at', 'notified_key'])
    return list(DomainFinding.objects.filter(domain=domain, status='open'))


def sorted_findings(qs):
    return sorted(qs, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.code))


# -- alerts --------------------------------------------------------------------------

def notify_findings(settings, log=None):
    """E-mail open, not-yet-sent findings (except expiry, which the expiry path
    sends), grouped by customer. Returns {'due', 'notified', 'skipped'}."""
    from core.mailer import (brand_name, default_from_email, get_smtp_connection,
                             send_to_recipients, site_url)
    from customer360.models import DomainFinding

    def say(msg):
        if log:
            log(msg)

    rows = list(DomainFinding.objects.filter(status='open', domain__is_archived=False)
                .exclude(code__in=EXPIRY_CODES).select_related('domain', 'organization'))
    counts = {'due': len(rows), 'notified': 0, 'skipped': 0}
    outstanding = []
    for f in rows:
        if f.notified_key == f.key:
            counts['skipped'] += 1
        else:
            outstanding.append(f)
    if not outstanding:
        say(f'    No new domain findings to send ({counts["due"]} open, all already sent)')
        return counts
    connection = get_smtp_connection(settings)
    if connection is None:
        say(f'    SMTP not configured — {len(outstanding)} domain finding(s) not sent')
        return counts
    from_email, base, brand = default_from_email(settings), site_url(settings), brand_name(settings)
    by_org = {}
    for f in outstanding:
        by_org.setdefault(f.organization_id, []).append(f)
    for org_id, items in by_org.items():
        recipients = staff_recipients(org_id)
        if not recipients:
            say(f'    No recipients for organization {org_id} — {len(items)} finding(s) not sent')
            continue
        org_name = items[0].organization.name
        items = sorted_findings(items)
        n = len(items)
        subject = f'[{brand}] {n} domain / DNS issue{"s" if n != 1 else ""} — {org_name}'
        lines = [f'Domain and DNS checks for {org_name} found:', '']
        for f in items:
            path = reverse('customer360:domain_detail', args=[f.domain_id])
            lines.append(f'  • [{f.severity}] {f.domain.display_name}: {f.message}')
            lines.append(f'      → {base}{path}' if base else f'      → {path}')
        body = '\n'.join(lines)
        sent = send_to_recipients(connection, from_email, recipients, subject, body)
        if sent:
            for f in items:
                DomainFinding.objects.filter(pk=f.pk).update(notified_key=f.key)
            counts['notified'] += len(items)
            say(f'    Notified {sent} recipient(s) about {len(items)} domain finding(s) for {org_name}')
        else:
            say(f'    No recipient accepted the domain findings for {org_name}')
    return counts


def expiry_due(kind, global_days, now, due_cls):
    """Due items for monitoring.expiry_notifications. ``kind`` is 'domain' or
    'ssl'. Skips domains whose expiry a linked record already alerts on."""
    from customer360.models import CustomerDomain
    out = []
    qs = (CustomerDomain.objects.filter(is_archived=False)
          .select_related('organization', 'domain_expiration', 'certificate_expiration')
          .prefetch_related('website_monitors'))
    for d in qs:
        monitors = list(d.website_monitors.all())
        if kind == 'domain':
            if d.domain_expiration_id or any(m.notify_on_domain_expiry and m.domain_expires_at for m in monitors):
                continue
            expires, source = effective_domain_expiry(d)
            key_field, label = 'expiry_notified_key', 'domain registration'
            extra = d.registrar
        else:
            if any(m.ssl_enabled and m.notify_on_ssl_expiry and m.ssl_expires_at for m in monitors):
                continue
            expires, source, _ = effective_cert_expiry(d)
            key_field, label = 'cert_expiry_notified_key', 'TLS certificate'
            extra = d.tls_provider
        if expires is None or expires > now + timedelta(days=global_days):
            continue
        if source == 'discovered':
            label += ' (discovered)'
        out.append(due_cls(obj=d, key_field=key_field, org_id=d.organization_id,
                           label=f'{d.display_name} — {label}', expires_at=expires,
                           path=reverse('customer360:domain_detail', args=[d.pk]), extra=extra or ''))
    return out


def staff_recipients(org_id):
    """Who is mailed about a customer's DNS findings: the usual expiry
    recipients (superusers, the customer's admins and owners) limited to MSP
    staff. DNS findings are internal operational detail, so the customer's
    own administrators are not mailed."""
    from django.contrib.auth import get_user_model
    from core.mailer import notification_recipients
    from psa.visibility import msp_staff_q
    emails = notification_recipients(org_id)
    if not emails:
        return []
    staff = set(get_user_model().objects.filter(is_active=True, email__in=emails)
                .filter(msp_staff_q()).values_list('email', flat=True))
    return [e for e in emails if e in staff]
