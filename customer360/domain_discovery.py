"""Public DNS, RDAP and certificate discovery for registered domains (116.9).

Runs only from the scheduled task (``customer360_discover_domains``) and from
an explicit, authorized "Check now" POST — never while a page renders. Every
result is stored as a ``DomainObservation`` beside the documented record; the
documented ``CustomerDomain`` fields are never written here.

Fault isolation
* One wall-clock budget per domain (``Budget``): ``CHECK_NOW_BUDGET`` seconds
  for a request, ``SCHEDULED_BUDGET`` for the scheduler. Each lookup gets the
  smaller of its own timeout and what is left; a lookup that no longer fits is
  not started and its source is recorded as ``unavailable``.
* DNS: ``DNS_LOOKUP_TIMEOUT`` per query, one retry on a timeout only.
* HTTPS (RDAP bootstrap, RDAP, MTA-STS policy) through ``core.safe_http.
  fetch_public_url``: public addresses only, size caps, no proxies.
* TLS: one bounded handshake to a validated public address, only when no
  linked website monitor has already read the certificate.
* A failed or timed-out source is ``failed`` / ``unavailable`` with the reason;
  it is never turned into an empty "healthy" answer. Missing values are
  ``None`` (unknown), not ``''`` (checked and absent).

The resolver library (dnspython) is imported lazily. Without it the DNS source
is recorded as ``unavailable`` with ``RESOLVER_MISSING``; RDAP and the
certificate still run.
"""
import json
import logging
import re
import socket
import ssl
import time
from datetime import datetime, timezone as dt_timezone

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger('core')

RESOLVER_MISSING = 'resolver library not installed'
CHECK_NOW_BUDGET = 10.0
SCHEDULED_BUDGET = 20.0
DNS_LOOKUP_TIMEOUT = 3.0
DNS_RETRIES = 1
HTTP_TIMEOUT = 6.0
TLS_TIMEOUT = 5.0
MIN_SLICE = 0.3
KEEP_OBSERVATIONS = 30
SPF_MAX_FETCHES = 15

RDAP_BOOTSTRAP_URL = 'https://data.iana.org/rdap/dns.json'
RDAP_BOOTSTRAP_CACHE_KEY = 'c360:rdap:bootstrap:v1'
RDAP_BOOTSTRAP_TTL = 24 * 3600


class LibraryMissing(Exception):
    pass


class BudgetExhausted(Exception):
    pass


class Budget:
    def __init__(self, seconds):
        self.deadline = time.monotonic() + float(seconds)

    def remaining(self):
        return max(0.0, self.deadline - time.monotonic())

    def slice(self, cap):
        left = self.remaining()
        if left < MIN_SLICE:
            raise BudgetExhausted('time budget exhausted')
        return min(cap, left)


# -- DNS -------------------------------------------------------------------------

def _load_dns():
    try:
        import dns.exception  # noqa: F401
        import dns.flags  # noqa: F401
        import dns.rdatatype  # noqa: F401
        import dns.resolver  # noqa: F401
    except ImportError:
        raise LibraryMissing(RESOLVER_MISSING)
    import dns
    return dns


class DnsClient:
    """A thin, bounded wrapper over dnspython. ``query`` never raises for DNS
    errors; it returns ``{'records', 'ad', 'rcode', 'error'}`` where
    ``records is None`` means the lookup did not get an answer."""

    def __init__(self, budget):
        self.budget = budget
        self.dns = _load_dns()
        dns = self.dns
        self.resolver = dns.resolver.Resolver(configure=True)
        self.resolver.cache = None
        # Ask for DNSSEC data and the AD bit from a validating resolver.
        self.resolver.use_edns(0, dns.flags.DO, 1232)
        self.resolver.flags = dns.flags.RD | dns.flags.AD

    def query(self, name, rdtype):
        dns = self.dns
        last_error = 'timeout'
        for _attempt in range(1 + DNS_RETRIES):
            lifetime = self.budget.slice(DNS_LOOKUP_TIMEOUT)
            try:
                answer = self.resolver.resolve(name, rdtype, lifetime=lifetime,
                                               raise_on_no_answer=False, search=False)
            except dns.resolver.NXDOMAIN:
                return {'records': [], 'ad': False, 'rcode': 'NXDOMAIN', 'error': None}
            except dns.resolver.NoAnswer:
                return {'records': [], 'ad': False, 'rcode': 'NOERROR', 'error': None}
            except dns.exception.Timeout:
                last_error = 'timeout'
                continue
            except dns.resolver.NoNameservers:
                return {'records': None, 'ad': False, 'rcode': 'SERVFAIL', 'error': 'servfail'}
            except dns.exception.DNSException as e:
                return {'records': None, 'ad': False, 'rcode': '', 'error': type(e).__name__}
            records = []
            if answer.rrset is not None:
                for rdata in answer.rrset:
                    if rdtype == 'TXT':
                        records.append(b''.join(rdata.strings).decode('utf-8', 'replace'))
                    else:
                        records.append(rdata.to_text())
            ad = bool(answer.response.flags & dns.flags.AD)
            return {'records': records, 'ad': ad, 'rcode': 'NOERROR', 'error': None}
        return {'records': None, 'ad': False, 'rcode': '', 'error': last_error}


SPF_LOOKUP_TERM = re.compile(r'^[+\-~?]?(include:|a$|a:|a/|mx$|mx:|mx/|ptr$|ptr:|exists:)|^redirect=', re.I)


def spf_records(txts):
    return [t for t in (txts or []) if t.lower().startswith('v=spf1') and (len(t) == 6 or t[6] == ' ')]


def spf_pass_all(record):
    terms = record.split()[1:]
    return any(t.lower() in ('+all', 'all') for t in terms)


def count_spf_lookups(record, fetch, *, depth=0, state=None):
    """DNS-querying terms in ``record`` and, best effort, in its include /
    redirect targets. ``fetch(name)`` returns the target's SPF text, '' when it
    has none, or None when the lookup failed. Returns (count, partial)."""
    if state is None:
        state = {'fetches': 0, 'partial': False, 'seen': set()}
    count = 0
    for term in record.split()[1:]:
        if not SPF_LOOKUP_TERM.match(term):
            continue
        count += 1
        low = term.lower().lstrip('+-~?')
        target = None
        if low.startswith('include:'):
            target = term.split(':', 1)[1]
        elif low.startswith('redirect='):
            target = term.split('=', 1)[1]
        if not target:
            continue
        target = target.strip().rstrip('.').lower()
        if '%{' in target or target in state['seen']:
            state['partial'] = state['partial'] or '%{' in target
            continue
        if depth >= 5 or state['fetches'] >= SPF_MAX_FETCHES:
            state['partial'] = True
            continue
        state['seen'].add(target)
        state['fetches'] += 1
        sub = fetch(target)
        if sub is None:
            state['partial'] = True
            continue
        if sub:
            count += count_spf_lookups(sub, fetch, depth=depth + 1, state=state)[0]
    return count, state['partial']


def parse_dmarc(record):
    tags = {}
    for part in record.split(';'):
        if '=' in part:
            k, v = part.split('=', 1)
            tags[k.strip().lower()] = v.strip()
    return tags


def _mx(records):
    out = []
    for r in records or []:
        bits = r.split()
        if len(bits) == 2:
            try:
                pref = int(bits[0])
            except ValueError:
                continue
            out.append({'pref': pref, 'host': bits[1].rstrip('.').lower()})
    return sorted(out, key=lambda m: (m['pref'], m['host']))


def discover_dns(name, selectors, budget, client=None):
    """Returns (status, raw, parsed, error)."""
    client = client or DnsClient(budget)
    raw, errors = {}, {}

    def q(key, qname, rdtype):
        try:
            res = client.query(qname, rdtype)
        except BudgetExhausted:
            res = {'records': None, 'ad': False, 'rcode': '', 'error': 'time budget exhausted'}
        raw[key] = res
        if res['records'] is None:
            errors[key] = res['error']
        return res

    ns = q('ns', name, 'NS')
    a = q('a', name, 'A')
    aaaa = q('aaaa', name, 'AAAA')
    mx = q('mx', name, 'MX')
    txt = q('txt', name, 'TXT')
    dmarc = q('dmarc', f'_dmarc.{name}', 'TXT')
    sts = q('mta_sts', f'_mta-sts.{name}', 'TXT')
    caa = q('caa', name, 'CAA')
    ds = q('ds', name, 'DS')
    dnskey = q('dnskey', name, 'DNSKEY')
    dkim = {}
    for sel in selectors:
        dkim[sel] = q(f'dkim:{sel}', f'{sel}._domainkey.{name}', 'TXT')

    core_keys = ('ns', 'a', 'mx', 'txt')
    if all(k in errors for k in core_keys):
        return 'failed', raw, {'errors': errors}, 'No DNS answers: ' + ', '.join(
            sorted({str(errors[k]) for k in core_keys}))

    def recs(res):
        return res['records']

    parsed = {'errors': errors}
    parsed['exists'] = ns['rcode'] != 'NXDOMAIN'
    parsed['nameservers'] = (sorted({r.rstrip('.').lower() for r in recs(ns)})
                             if recs(ns) is not None else None)
    parsed['a'] = recs(a)
    parsed['aaaa'] = recs(aaaa)
    parsed['mx'] = _mx(recs(mx)) if recs(mx) is not None else None
    parsed['caa'] = recs(caa)

    if recs(txt) is None:
        parsed['spf'] = None
        parsed['spf_records'] = None
    else:
        spfs = spf_records(recs(txt))
        parsed['spf_records'] = spfs
        parsed['spf'] = spfs[0] if spfs else ''
        if spfs:
            parsed['spf_pass_all'] = spf_pass_all(spfs[0])

            def fetch(target):
                try:
                    res = client.query(target, 'TXT')
                except BudgetExhausted:
                    return None
                if res['records'] is None:
                    return None
                found = spf_records(res['records'])
                return found[0] if found else ''

            count, partial = count_spf_lookups(spfs[0], fetch)
            parsed['spf_lookup_count'] = count
            parsed['spf_lookup_count_partial'] = partial

    if recs(dmarc) is None:
        parsed['dmarc'] = None
    else:
        found = [t for t in recs(dmarc) if t.lower().replace(' ', '').startswith('v=dmarc1')]
        parsed['dmarc'] = found[0] if found else ''
        if found:
            parsed['dmarc_policy'] = parse_dmarc(found[0]).get('p', '').lower()

    if recs(sts) is None:
        parsed['mta_sts_txt'] = None
    else:
        found = [t for t in recs(sts) if t.lower().replace(' ', '').startswith('v=stsv1')]
        parsed['mta_sts_txt'] = found[0] if found else ''

    parsed['dkim'] = {}
    for sel, res in dkim.items():
        if res['records'] is None:
            parsed['dkim'][sel] = None
        else:
            hit = [t for t in res['records'] if 'p=' in t.replace(' ', '').lower() or 'v=dkim1' in t.lower()]
            parsed['dkim'][sel] = (hit[0][:300] if hit else '')

    # DNSSEC: DS at the parent says the zone is signed; DNSKEY must answer;
    # a validating resolver failing the zone (SERVFAIL) with a DS is broken.
    ds_present = bool(recs(ds)) if recs(ds) is not None else None
    dnskey_present = bool(recs(dnskey)) if recs(dnskey) is not None else None
    servfail = any(raw[k]['rcode'] == 'SERVFAIL' for k in ('ns', 'a', 'dnskey'))
    if ds_present is None:
        state = None
    elif not ds_present:
        state = 'unsigned'
    elif servfail or dnskey_present is False:
        state = 'broken'
    elif ns.get('ad') or a.get('ad'):
        state = 'validated'
    else:
        state = 'signed'
    parsed['dnssec'] = {'ds': ds_present, 'dnskey': dnskey_present,
                        'ad': bool(ns.get('ad') or a.get('ad')), 'state': state}
    return 'ok', raw, parsed, ''


# -- HTTPS sources -------------------------------------------------------------------

def _fetch(url, budget, *, max_bytes, accept=None):
    from core.safe_http import fetch_public_url
    headers = {'Accept': accept} if accept else None
    return fetch_public_url(url, headers=headers, max_bytes=max_bytes, allowed_content_types=None,
                            total_timeout=budget.slice(HTTP_TIMEOUT))


def rdap_bootstrap(budget):
    """{tld: base_url} from the IANA bootstrap file, cached for a day."""
    cached = cache.get(RDAP_BOOTSTRAP_CACHE_KEY)
    if cached:
        return cached
    result = _fetch(RDAP_BOOTSTRAP_URL, budget, max_bytes=1024 * 1024, accept='application/json')
    data = json.loads(result.text)
    table = {}
    for entry in data.get('services', []):
        if len(entry) < 2:
            continue
        tlds, urls = entry[0], entry[1]
        https = [u for u in urls if u.lower().startswith('https://')]
        if not https:
            continue
        for tld in tlds:
            table[tld.lower()] = https[0]
    if table:
        cache.set(RDAP_BOOTSTRAP_CACHE_KEY, table, RDAP_BOOTSTRAP_TTL)
    return table


def _vcard_fn(entity):
    card = entity.get('vcardArray') or []
    if len(card) == 2 and isinstance(card[1], list):
        for prop in card[1]:
            if isinstance(prop, list) and len(prop) >= 4 and prop[0] == 'fn':
                return str(prop[3])
    return ''


def parse_rdap(data):
    parsed = {'registrar': '', 'registered_on': None, 'expires_on': None, 'last_changed': None,
              'nameservers': [], 'status': [], 'delegation_signed': None}
    for ev in data.get('events', []) or []:
        action, date = ev.get('eventAction', ''), (ev.get('eventDate') or '')[:10]
        if action == 'registration':
            parsed['registered_on'] = date or None
        elif action == 'expiration':
            parsed['expires_on'] = date or None
        elif action == 'last changed':
            parsed['last_changed'] = date or None
    for ent in data.get('entities', []) or []:
        if 'registrar' in (ent.get('roles') or []):
            parsed['registrar'] = _vcard_fn(ent) or ent.get('handle', '')
            break
    parsed['nameservers'] = sorted({(n.get('ldhName') or '').lower().rstrip('.')
                                    for n in data.get('nameservers', []) or [] if n.get('ldhName')})
    parsed['status'] = list(data.get('status', []) or [])
    secure = data.get('secureDNS') or {}
    if 'delegationSigned' in secure:
        parsed['delegation_signed'] = bool(secure['delegationSigned'])
    return parsed


def discover_rdap(name, budget):
    from core.safe_http import FetchError, UnsafeURLError
    try:
        table = rdap_bootstrap(budget)
    except (FetchError, UnsafeURLError, ValueError) as e:
        return 'unavailable', {}, {}, f'RDAP bootstrap unavailable ({type(e).__name__})'
    labels = name.split('.')
    base = None
    for i in range(len(labels) - 1, 0, -1):
        base = table.get('.'.join(labels[i:]))
        if base:
            break
    if not base:
        return 'unavailable', {}, {}, f'No RDAP service is registered for .{labels[-1]}'
    # The register answers for the registered domain; walk up from a sub-domain.
    candidate = labels
    last_error = ''
    for _ in range(3):
        if len(candidate) < 2:
            break
        query = '.'.join(candidate)
        url = base.rstrip('/') + '/domain/' + query
        try:
            result = _fetch(url, budget, max_bytes=256 * 1024, accept='application/rdap+json')
        except FetchError as e:
            last_error = str(e)
            if 'HTTP 404' in last_error:
                candidate = candidate[1:]
                continue
            return 'failed', {'url': url}, {}, f'RDAP lookup failed: {last_error[:200]}'
        except UnsafeURLError as e:
            return 'unavailable', {'url': url}, {}, f'RDAP server refused by outbound policy: {e}'
        try:
            data = json.loads(result.text)
        except ValueError:
            return 'failed', {'url': url}, {}, 'RDAP answer was not JSON'
        for noisy in ('notices', 'links', 'remarks'):
            data.pop(noisy, None)
        parsed = parse_rdap(data)
        parsed['queried'] = query
        return 'ok', data, parsed, ''
    return 'failed', {}, {}, 'RDAP has no record of this domain' if 'HTTP 404' in last_error else (
        f'RDAP lookup failed: {last_error[:200]}')


def parse_mta_sts_policy(text):
    policy = {'version': '', 'mode': '', 'mx': [], 'max_age': None}
    for line in text.splitlines():
        if ':' not in line:
            continue
        k, v = line.split(':', 1)
        k, v = k.strip().lower(), v.strip()
        if k == 'version':
            policy['version'] = v
        elif k == 'mode':
            policy['mode'] = v.lower()
        elif k == 'mx':
            policy['mx'].append(v.lower().rstrip('.'))
        elif k == 'max_age':
            policy['max_age'] = int(v) if v.isdigit() else None
    return policy


def mx_matches_policy(host, patterns):
    host = host.lower().rstrip('.')
    for p in patterns:
        if p.startswith('*.'):
            rest = host.split('.', 1)
            if len(rest) == 2 and rest[1] == p[2:]:
                return True
        elif host == p:
            return True
    return False


def discover_mta_sts(name, budget):
    from core.safe_http import FetchError, UnsafeURLError
    url = f'https://mta-sts.{name}/.well-known/mta-sts.txt'
    try:
        result = _fetch(url, budget, max_bytes=64 * 1024)
    except FetchError as e:
        msg = str(e)
        if msg.startswith('Upstream returned HTTP') or msg.startswith('Unexpected upstream status'):
            # The server answered: the policy is missing, which is a finding.
            return 'ok', {'url': url}, {'policy_found': False, 'reason': msg[:200]}, ''
        return 'failed', {'url': url}, {}, f'Policy fetch failed: {msg[:200]}'
    except UnsafeURLError as e:
        return 'unavailable', {'url': url}, {}, f'Policy host refused by outbound policy: {e}'
    if result.url.rstrip('/') != url.rstrip('/'):
        return 'ok', {'url': url}, {'policy_found': False, 'reason': 'policy URL redirects (not allowed)'}, ''
    policy = parse_mta_sts_policy(result.text)
    valid = policy['version'] == 'STSv1' and policy['mode'] in ('none', 'testing', 'enforce')
    parsed = dict(policy, policy_found=True, valid=valid)
    return 'ok', {'url': url, 'text': result.text[:4000]}, parsed, ''


# -- certificate -------------------------------------------------------------------

def _cert_time(value):
    # Certificate times are GMT ('... 2026 GMT').
    return datetime.strptime(value, '%b %d %H:%M:%S %Y %Z').replace(tzinfo=dt_timezone.utc)


def _name_attr(name_tuples, attr):
    for rdn in name_tuples or ():
        for k, v in rdn:
            if k == attr:
                return v
    return ''


def tls_handshake(host, budget):
    """One bounded handshake to a validated public address. Returns
    (status, raw, parsed, error)."""
    from core.safe_http import PUBLIC_WEB, UnsafeURLError, resolve_public_addresses
    try:
        budget.slice(TLS_TIMEOUT)
        address = resolve_public_addresses(host, 443, PUBLIC_WEB)[0]
    except UnsafeURLError as e:
        return 'unavailable', {}, {}, f'Not checked: {e}'
    except OSError as e:
        return 'failed', {}, {}, f'Name did not resolve ({type(e).__name__})'
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with socket.create_connection((address, 443), timeout=budget.slice(TLS_TIMEOUT)) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
    except ssl.SSLCertVerificationError as e:
        return 'ok', {'host': host}, {'host': host, 'valid': False,
                                       'verify_error': str(getattr(e, 'verify_message', '') or e)[:300]}, ''
    except (OSError, ssl.SSLError) as e:
        return 'failed', {'host': host}, {}, f'TLS handshake failed ({type(e).__name__})'
    parsed = {
        'host': host, 'valid': True,
        'issuer': _name_attr(cert.get('issuer'), 'organizationName') or _name_attr(cert.get('issuer'), 'commonName'),
        'subject': _name_attr(cert.get('subject'), 'commonName'),
        'expires_at': _cert_time(cert['notAfter']).isoformat() if cert.get('notAfter') else None,
        'issued_at': _cert_time(cert['notBefore']).isoformat() if cert.get('notBefore') else None,
    }
    return 'ok', {'host': host, 'serial': cert.get('serialNumber', '')}, parsed, ''


def monitor_certificate(domain):
    """The certificate a linked website monitor already read, if it is fresh."""
    from customer360.models import DomainObservation
    cutoff = timezone.now() - DomainObservation.STALE_AFTER
    best = None
    for m in domain.website_monitors.all():
        if m.ssl_expires_at and m.last_checked_at and m.last_checked_at >= cutoff:
            if best is None or m.last_checked_at > best.last_checked_at:
                best = m
    if best is None:
        return None
    parsed = {
        'host': best.url, 'valid': True, 'monitor_id': best.pk, 'issuer': best.ssl_issuer,
        'subject': best.ssl_subject, 'expires_at': best.ssl_expires_at.isoformat(),
        'issued_at': best.ssl_issued_at.isoformat() if best.ssl_issued_at else None,
    }
    return best.last_checked_at, parsed


# -- one run -------------------------------------------------------------------------

def discover_domain(domain, *, budget_seconds=SCHEDULED_BUDGET, triggered_by='schedule', dns_client=None):
    """Run every source for ``domain`` within one time budget and store the
    observations. Returns the list of saved observations."""
    from customer360.models import DomainObservation

    now = timezone.now()
    observations = []

    def record(source, status, raw=None, parsed=None, error='', observed_at=None):
        observations.append(DomainObservation(
            domain=domain, source=source, status=status, raw=raw or {}, parsed=parsed or {},
            error=(error or '')[:500], observed_at=observed_at or timezone.now(), triggered_by=triggered_by))

    if domain.is_internal:
        record('dns', 'unavailable', error='Internal name: public discovery does not apply')
    else:
        budget = Budget(budget_seconds)
        name = domain.name
        dns_parsed = {}

        def guarded(source, fn):
            try:
                return fn()
            except LibraryMissing as e:
                return 'unavailable', {}, {}, str(e)
            except BudgetExhausted as e:
                return 'unavailable', {}, {}, f'Not checked: {e}'
            except Exception as e:  # one broken source never stops the others
                logger.warning('customer360 discovery %s failed for %s: %s', source, name, e, exc_info=True)
                return 'failed', {}, {}, f'{type(e).__name__}'

        status, raw, parsed, error = guarded(
            'dns', lambda: discover_dns(name, domain.dkim_selector_list(), budget, client=dns_client))
        record('dns', status, raw, parsed, error)
        if status == 'ok':
            dns_parsed = parsed

        if dns_parsed.get('mta_sts_txt'):
            record('mta_sts', *guarded('mta_sts', lambda: discover_mta_sts(name, budget)))

        record('rdap', *guarded('rdap', lambda: discover_rdap(name, budget)))

        from_monitor = monitor_certificate(domain)
        if from_monitor is not None:
            checked_at, parsed = from_monitor
            record('monitor', 'ok', {}, parsed, '', observed_at=checked_at)
        else:
            host = name
            if dns_parsed and not (dns_parsed.get('a') or dns_parsed.get('aaaa')):
                host = f'www.{name}'
            record('tls', *guarded('tls', lambda: tls_handshake(host, budget)))

    with transaction.atomic():
        DomainObservation.objects.bulk_create(observations)
        fields = {'last_discovery_at': now}
        if any(o.status == 'ok' and o.source != 'monitor' for o in observations):
            fields['last_discovery_ok_at'] = now
        type(domain).objects.filter(pk=domain.pk).update(**fields)
        for k, v in fields.items():
            setattr(domain, k, v)
        _prune(domain)

    from customer360.domain_findings import sync_findings
    sync_findings(domain)
    return observations


def _prune(domain):
    from customer360.models import DomainObservation
    for source, _label in DomainObservation.SOURCE_CHOICES:
        old = list(DomainObservation.objects.filter(domain=domain, source=source)
                   .order_by('-observed_at', '-id').values_list('pk', flat=True)[KEEP_OBSERVATIONS:])
        if old:
            DomainObservation.objects.filter(pk__in=old).delete()
