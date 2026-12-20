"""152.80-152.84 Connected services widget: configured install-wide services.

The integration connections come from the status strip (stored integration
health). This module adds the other external services this installation keeps
configuration for, each only when it is configured and switched on:

* Office editor instances (office.EditorInstance, its stored health check),
* the AI provider (OPTIONAL AI: only while psa_ai_enabled is on),
* outgoing mail (SMTP), the SMS provider,
* sign-in services: LDAP, Microsoft Entra ID, OpenID Connect providers,
* website monitors and outbound webhooks,
* threat intelligence feeds and connectors,
* off-host backups, the external audit copy, Snyk.

Rules (the same as the integration tiles):

* nothing here calls a provider or opens a connection: every state is read
  from what is stored (last check, last delivery, last fetch, last run);
* unknown is never green: a service with no stored success is "Configured"
  (grey, not counted as healthy) or "Never synced";
* a bounded number of queries per kind, never one per row, and the list is
  cached for the strip's CACHE_SECONDS per user and view;
* these are install-wide: shown in Global View only, to MSP staff who pass the
  strip's gate, and per kind only to those who may open that service's own
  settings page (most are superuser-only pages); customer users never see
  them.

Peer applications: Rem0te and MeshCentral are RMM connections and come with
the RMM tiles; paired applications (Agit8or Connect) with the Connected
application tiles. OPNMGR, m0nitor and St0r store no configuration in this
application yet (planned), so they have no tile.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from django.core.cache import cache
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

logger = logging.getLogger('integrations.dashboard_more')

STALE_OFFICE = timedelta(hours=48)
STALE_SNYK = timedelta(days=8)
MAX_ROWS = 200

# State -> tone, as status_strip.TONES (plus 'configured': grey, not healthy).
TONES = {'ok': 'healthy', 'failing': 'critical', 'stale': 'warning', 'partial': 'warning',
         'never': 'unknown', 'configured': 'unknown', 'syncing': 'syncing'}


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _superuser(user):
    return bool(user.is_superuser)


def _platform_viewer(user):
    from .ownership import can_view_platform
    return bool(can_view_platform(user))


def _sso_manager(user):
    from oidc_sso.permissions import can_manage_sso
    return bool(can_manage_sso(user))


def _intel_everywhere(user):
    """Threat intelligence health at every customer (feeds are install-wide)."""
    from threat_exposure import access
    if not access.intel_feature_enabled():
        return False
    return access.org_ids(user, 'threat_view_intel') is None


def _sanitize(text):
    from .status_strip import sanitize_error
    return sanitize_error(None, text or '')


def entry(id_, name, provider, state, *, status, last_success_at=None, last_attempt_at=None, error='',
          detail='', href=''):
    return {'id': id_, 'name': name, 'provider': provider, 'state': state, 'status': status,
            'last_success_at': last_success_at, 'last_attempt_at': last_attempt_at,
            'error': _sanitize(error) if error else '', 'detail': detail, 'href': href}


# ---------------------------------------------------------------------------
# Readers: (ctx) -> [entry]. ctx = {'now', 'settings', 'user'}
# ---------------------------------------------------------------------------

def _office_state(inst, at, now):
    if inst.health_status == 'down':
        return 'failing', 'Latest health check failed'
    if inst.health_status == 'degraded':
        return 'partial', 'Latest health check: degraded'
    if inst.health_status == 'ok' and at is not None:
        if now - at > STALE_OFFICE:
            return 'stale', 'Stale: no health check for ' + _age(at, now)
        return 'ok', 'Latest health check passed'
    return 'configured', 'Configured, not checked yet'


def _office(ctx):
    from office.models import EditorInstance
    now = ctx['now']
    out = []
    for inst in EditorInstance.objects.filter(enabled=True).order_by('name')[:MAX_ROWS]:
        version = f' {inst.detected_version}' if inst.detected_version else ''
        provider = (inst.get_provider_display() or 'Office editor') + version
        at = inst.last_check_at
        state, status = _office_state(inst, at, now)
        out.append(entry(inst.pk, inst.name, provider, state, status=status,
                         last_success_at=at if inst.health_status == 'ok' else None, last_attempt_at=at,
                         error=inst.health_detail if state in ('failing', 'partial') else '',
                         href=_url('office:settings')))
    return out


def _ai_provider_names():
    """The install-wide model (when configured) and the usable enabled model profiles."""
    names = []
    try:
        from docs.services.llm_providers import is_llm_configured
        ok, name = is_llm_configured()
        if ok:
            names.append(name)
    except Exception:
        logger.debug('AI provider status unavailable', exc_info=True)
    from psa_ai.models import AIModelProfile
    profiles = [p for p in AIModelProfile.objects.filter(enabled=True).only(
        'pk', 'name', 'provider', 'sealed_api_key', 'base_url')[:MAX_ROWS]
        if p.has_api_key or (p.provider == 'ollama' and p.base_url)]
    if profiles:
        names.append(f'{len(profiles)} model profile{"s" if len(profiles) != 1 else ""}')
    return names


def _ai_last_use(last):
    """(state, status, last success) from the latest finished analysis run."""
    if last is None:
        return 'configured', 'Configured, no recorded use yet', None
    if last.status == 'succeeded':
        return 'ok', 'Last recorded use succeeded', last.finished_at
    return 'failing', 'Latest recorded use failed', None


def _ai_provider(ctx):
    """OPTIONAL AI: only while psa_ai_enabled is on, and only with a provider
    configured (the install-wide model key, or an enabled gateway profile with
    a key or an approved local endpoint)."""
    s = ctx['settings']
    if not getattr(s, 'psa_ai_enabled', False):
        return []
    names = _ai_provider_names()
    if not names:
        return []
    from psa_ai.models import AnalysisRun
    last = (AnalysisRun.objects.filter(status__in=('succeeded', 'failed'), finished_at__isnull=False)
            .order_by('-finished_at').only('status', 'finished_at', 'error').first())
    state, status, success = _ai_last_use(last)
    return [entry(0, 'AI provider', ', '.join(names), state, status=status, last_success_at=success,
                  last_attempt_at=last.finished_at if last else None,
                  error=last.error if last is not None and state == 'failing' else '',
                  detail='OPTIONAL AI', href=_url('core:settings_ai'))]


def _smtp(ctx):
    s = ctx['settings']
    host = (getattr(s, 'smtp_host', '') or '').strip()
    if not (getattr(s, 'smtp_enabled', False) and host):
        return []
    return [entry(0, 'Outgoing mail', 'SMTP', 'configured', status='Configured; delivery is not tracked here',
                  detail=f'{host}:{s.smtp_port}' if getattr(s, 'smtp_port', None) else host,
                  href=_url('core:settings_smtp'))]


def _sms(ctx):
    s = ctx['settings']
    if not (getattr(s, 'sms_enabled', False) and s.sms_account_sid and s.sms_auth_token and s.sms_from_number):
        return []
    try:
        from core.settings_views.sms import SMS_SENDING_PROVIDERS
    except Exception:
        SMS_SENDING_PROVIDERS = ()
    provider = s.get_sms_provider_display() if hasattr(s, 'get_sms_provider_display') else s.sms_provider
    if SMS_SENDING_PROVIDERS and s.sms_provider not in SMS_SENDING_PROVIDERS:
        state, status = 'partial', 'Configured, but this provider cannot send messages from here'
    else:
        state, status = 'configured', 'Configured; delivery is not tracked here'
    return [entry(0, 'SMS', provider or 'SMS', state, status=status, href=_url('core:settings_sms'))]


def _ldap(ctx):
    s = ctx['settings']
    if not (getattr(s, 'ldap_enabled', False) and (s.ldap_server_uri or '').strip()
            and (s.ldap_user_search_base or '').strip()):
        return []
    return [entry(0, 'LDAP sign-in', 'LDAP', 'configured', status='Configured; sign-ins are not tracked here',
                  href=_url('core:settings_directory'))]


def _entra(ctx):
    s = ctx['settings']
    if not (getattr(s, 'azure_ad_enabled', False) and s.azure_ad_tenant_id and s.azure_ad_client_id
            and s.azure_ad_client_secret and s.azure_ad_redirect_uri):
        return []
    return [entry(0, 'Entra ID sign-in', 'Microsoft Entra ID', 'configured',
                  status='Configured; sign-ins are not tracked here', href=_url('core:settings_directory'))]


def _oidc(ctx):
    from django.db.models import Max
    from oidc_sso.models import OIDCIdentity, OIDCProvider
    providers = [p for p in OIDCProvider.objects.filter(enabled=True).order_by('name')[:MAX_ROWS]
                 if (p.issuer or '').strip() and (p.client_id or '').strip()]
    if not providers:
        return []
    last = dict(OIDCIdentity.objects.filter(provider__in=[p.pk for p in providers])
                .values('provider').annotate(at=Max('last_login_at')).values_list('provider', 'at'))
    out = []
    for p in providers:
        at = last.get(p.pk)
        if at:
            state, status = 'ok', 'Last sign-in succeeded'
        else:
            state, status = 'configured', 'Configured, no sign-in yet'
        out.append(entry(p.pk, p.name, 'OpenID Connect', state, status=status, last_success_at=at,
                         last_attempt_at=at, href=_url('oidc_sso:provider_detail', p.pk)))
    return out


def _monitors_state(agg, total, latest, now, stale_after):
    """(state, status, text added to the detail) of the enabled website monitors."""
    if agg['down']:
        return 'failing', f'{agg["down"]} of {total} down', f', {agg["down"]} down'
    if latest is None:
        return 'never', 'Never checked', ''
    if now - latest > stale_after:
        return 'stale', 'Stale: no check for ' + _age(latest, now), ''
    if agg['warning']:
        return 'partial', f'{agg["warning"]} of {total} with a warning', f', {agg["warning"]} warning'
    if agg['never']:
        return 'partial', f'{agg["never"]} of {total} not checked yet', ''
    return 'ok', f'All {total} up at the last check', ''


def _monitors(ctx):
    from django.db.models import Count, Max, Q
    from monitoring.models import WebsiteMonitor
    if not getattr(ctx['settings'], 'monitoring_enabled', True):
        return []
    agg = WebsiteMonitor.objects.filter(is_enabled=True).aggregate(
        total=Count('id'), down=Count('id', filter=Q(status__in=('down', 'error'))),
        warning=Count('id', filter=Q(status='warning')), never=Count('id', filter=Q(last_checked_at__isnull=True)),
        latest=Max('last_checked_at'), interval=Max('check_interval_minutes'))
    total = agg['total'] or 0
    if not total:
        return []
    now = ctx['now']
    latest = agg['latest']
    stale_after = timedelta(minutes=max(60, 3 * int(agg['interval'] or 60)))
    detail = f'{total} monitor{"s" if total != 1 else ""}'
    state, status, more = _monitors_state(agg, total, latest, now, stale_after)
    detail += more
    return [entry(0, 'Website monitors', 'Monitoring', state, status=status,
                  last_success_at=latest if state == 'ok' else None, last_attempt_at=latest, detail=detail,
                  href=_url('monitoring:website_monitor_list'))]


def _webhooks_state(last, failed_24h):
    if last is None:
        return 'configured', 'Configured, nothing delivered yet'
    if last.status == 'failed':
        return 'failing', 'Latest delivery failed'
    if last.status == 'success':
        return ('partial', 'Latest delivery succeeded; some failed in 24 h') if failed_24h else \
            ('ok', 'Latest delivery succeeded')
    return 'configured', 'Latest delivery pending'


def _webhooks(ctx):
    from django.db.models import Count, Q
    from core.models import Webhook, WebhookDelivery
    if not getattr(ctx['settings'], 'webhooks_enabled', True):
        return []
    total = Webhook.objects.filter(is_active=True).count()
    if not total:
        return []
    since = ctx['now'] - timedelta(hours=24)
    recent = WebhookDelivery.objects.filter(webhook__is_active=True)
    last = recent.order_by('-delivered_at').only('status', 'delivered_at', 'error_message').first()
    failed_24h = recent.filter(delivered_at__gte=since).aggregate(n=Count('id', filter=Q(status='failed')))['n']
    detail = f'{total} endpoint{"s" if total != 1 else ""}'
    if failed_24h:
        detail += f', {failed_24h} failed in 24 h'
    state, status = _webhooks_state(last, failed_24h)
    return [entry(0, 'Outbound webhooks', 'Webhooks', state, status=status,
                  last_success_at=last.delivered_at if last is not None and last.status == 'success' else None,
                  last_attempt_at=last.delivered_at if last is not None else None,
                  error=last.error_message if last is not None and last.status == 'failed' else '',
                  detail=detail, href=_url('core:webhook_list'))]


def _intel_feed_counts(states, H):
    """(failing, rate limited, stale, never fetched) feed counts."""
    bad = sum(1 for st in states if st in (H.FAILING, H.NO_FETCHER))
    limited = sum(1 for st in states if st == H.RATE_LIMITED)
    stale = sum(1 for st in states if st == H.STALE)
    never = sum(1 for st in states if st == H.NEVER)
    return bad, limited, stale, never


def _intel_feeds_state(states, n, H):
    """(state, status) from the feeds' health states; the worst condition wins."""
    bad, limited, stale, never = _intel_feed_counts(states, H)
    if bad:
        return 'failing', f'{bad} of {n} feeds failing'
    if stale:
        return 'stale', f'{stale} of {n} feeds stale'
    if limited:
        return 'partial', f'{limited} of {n} feeds rate limited'
    if never == n:
        return 'never', 'Never fetched'
    if never:
        return 'partial', f'{never} of {n} feeds not fetched yet'
    return 'ok', f'All {n} feeds current'


def _intel_feeds(ctx):
    from threat_exposure.models import IntelSource
    from threat_exposure.sources import health as H, registry
    now = ctx['now']
    rows = list(IntelSource.objects.filter(enabled=True)[:MAX_ROWS])
    if not rows:
        return []
    states = [H.source_health(s, now, has_fetcher=registry.fetcher_for(s) is not None).state for s in rows]
    n = len(rows)
    latest = max((s.last_success_at for s in rows if s.last_success_at), default=None)
    attempt = max((s.last_attempt_at for s in rows if s.last_attempt_at), default=None)
    state, status = _intel_feeds_state(states, n, H)
    return [entry(0, 'Threat intel feeds', 'Threat intelligence', state, status=status,
                  last_success_at=latest if state == 'ok' else None, last_attempt_at=attempt,
                  detail=f'{n} enabled feed{"s" if n != 1 else ""}', href=_url('threat_exposure:ti_health'))]


def _intel_connectors(ctx):
    from django.db.models import Count, Max, Q
    from threat_exposure.models import ConnectorDefinition
    agg = ConnectorDefinition.objects.filter(enabled=True).aggregate(
        total=Count('id'), failing=Count('id', filter=Q(consecutive_failures__gt=0)),
        never=Count('id', filter=Q(last_success_at__isnull=True)), latest=Max('last_success_at'),
        attempt=Max('last_run_at'))
    n = agg['total'] or 0
    if not n:
        return []
    if agg['failing']:
        state, status = 'failing', f'{agg["failing"]} of {n} connectors failing'
    elif agg['never'] == n:
        state, status = 'never', 'No successful import yet'
    elif agg['never']:
        state, status = 'partial', f'{agg["never"]} of {n} connectors without a successful import'
    else:
        state, status = 'ok', 'Last import of every connector succeeded'
    return [entry(0, 'Threat connectors', 'Threat intelligence', state, status=status,
                  last_success_at=agg['latest'] if state == 'ok' else None, last_attempt_at=agg['attempt'],
                  detail=f'{n} enabled connector{"s" if n != 1 else ""}', href=_url('threat_exposure:ti_health'))]


_OFFHOST = {'ok': ('ok', 'Last backup and restore check succeeded'),
            'unverified': ('partial', 'Backups upload; no recent restore check'),
            'not_ready': ('partial', 'Switched on but cannot run'),
            'verify_failed': ('failing', 'Restore verification failed'),
            'stale': ('stale', 'Stale: no recent successful backup')}


def _offhost(ctx):
    from core.models import OffhostBackupConfig
    from core.offhost_backup import service
    h = service.health(ctx['now'])
    mapped = _OFFHOST.get(h.get('state'))
    if mapped is None:          # not configured, or switched off
        return []
    cfg = OffhostBackupConfig.objects.filter(pk=1).only('last_success_at', 'last_backup_at').first()
    state, status = mapped
    return [entry(0, 'Off-host backups', 'Off-host backup', state, status=status,
                  last_success_at=getattr(cfg, 'last_success_at', None) if state == 'ok' else None,
                  last_attempt_at=getattr(cfg, 'last_backup_at', None),
                  error=h.get('detail', '') if state in ('failing', 'stale', 'partial') else '',
                  href=_url('core:offhost_backup'))]


def _audit_copy(ctx):
    from django.db.models import Q
    from audit.models import AuditShipTarget
    out = []
    for t in (AuditShipTarget.objects.filter(enabled=True).filter(~Q(host='') | ~Q(url=''))
              .order_by('name')[:MAX_ROWS]):
        if t.failures and (t.last_ok_at is None or (t.last_attempt_at and t.last_attempt_at >= t.last_ok_at)):
            state, status = 'failing', 'Latest delivery failed'
        elif t.last_ok_at:
            state, status = 'ok', 'Latest delivery succeeded'
        else:
            state, status = 'never', 'Nothing delivered yet'
        out.append(entry(t.pk, t.name, 'External audit copy', state, status=status,
                         last_success_at=t.last_ok_at, last_attempt_at=t.last_attempt_at,
                         error=t.last_error if state == 'failing' else '', href=_url('audit:external_copy')))
    return out


def _snyk(ctx):
    from core.models import SnykScan
    s = ctx['settings']
    if not (getattr(s, 'snyk_enabled', False) and s.snyk_api_token):
        return []
    last = (SnykScan.objects.filter(status__in=('completed', 'failed', 'timeout'))
            .order_by('-started_at').only('status', 'started_at', 'completed_at', 'error_message').first())
    now = ctx['now']
    if last is None:
        state, status, at = 'configured', 'Configured, no scan yet', None
    else:
        at = last.completed_at or last.started_at
        if last.status != 'completed':
            state, status = 'failing', 'Latest scan failed'
        elif now - at > STALE_SNYK:
            state, status = 'stale', 'Stale: no scan for ' + _age(at, now)
        else:
            state, status = 'ok', 'Latest scan completed'
    return [entry(0, 'Snyk', 'Snyk', state, status=status, last_success_at=at if state in ('ok', 'stale') else None,
                  last_attempt_at=at, error=last.error_message if last is not None and state == 'failing' else '',
                  href=_url('core:settings_snyk'))]


def _age(when, now):
    from django.utils.timesince import timesince
    return timesince(when, now).split(',')[0]


@dataclass(frozen=True)
class Kind:
    key: str
    group: str
    icon: str
    allowed: Callable      # (user) -> bool
    read: Callable         # (ctx) -> [entry]
    verb: str = 'check'    # tile line: "Checked 5 min ago" / "Used …" / "Synced …"


KINDS = (
    Kind('office', 'Office editor', 'fa-file-word', _superuser, _office),
    Kind('ai', 'AI provider', 'fa-robot', _superuser, _ai_provider, verb='use'),
    Kind('smtp', 'Outgoing mail', 'fa-paper-plane', _superuser, _smtp),
    Kind('sms', 'SMS', 'fa-comment-sms', _superuser, _sms),
    Kind('ldap', 'Sign-in', 'fa-address-book', _superuser, _ldap),
    Kind('entra', 'Sign-in', 'fa-id-badge', _superuser, _entra),
    Kind('oidc', 'Sign-in', 'fa-id-badge', _sso_manager, _oidc, verb='use'),
    Kind('monitors', 'Monitoring', 'fa-heart-pulse', _platform_viewer, _monitors),
    Kind('webhooks', 'Webhooks', 'fa-satellite-dish', _superuser, _webhooks, verb='deliver'),
    Kind('intel', 'Threat intelligence', 'fa-tower-broadcast', _intel_everywhere, _intel_feeds, verb='sync'),
    Kind('intel_conn', 'Threat intelligence', 'fa-tower-broadcast', _intel_everywhere, _intel_connectors,
         verb='sync'),
    Kind('offhost', 'Backup', 'fa-server', _superuser, _offhost, verb='sync'),
    Kind('auditcopy', 'Audit copy', 'fa-user-shield', _superuser, _audit_copy, verb='deliver'),
    Kind('snyk', 'Code scanning', 'fa-shield-halved', _superuser, _snyk),
)
KINDS_BY_KEY = {k.key: k for k in KINDS}


def _item(kind, e):
    state = e['state']
    return {
        'key': f'svc_{kind.key}:{e["id"]}',
        'source': f'svc_{kind.key}',
        'pk': e['id'],
        'name': e['name'],
        'provider': e['provider'],
        'abbr': e['name'],
        'group': kind.group,
        'owner': 'Installation',
        'icon': kind.icon,
        'state': state,
        'tone': TONES.get(state, 'unknown'),
        'status': e['status'],
        'problem': state in ('failing', 'stale', 'partial'),
        'last_success_at': e['last_success_at'],
        'last_attempt_at': e['last_attempt_at'],
        'last_failure_at': e['last_attempt_at'] if state == 'failing' else None,
        'error': e['error'],
        'detail': e['detail'],
        'verb': kind.verb,
        'stats': {},
        'detail_url': e['href'],
        'portal_url': '',
        'can_retry': False,
        'retry_url': '',
        'configured': True,
        'extra': True,
    }


def visible_kinds(request):
    """The kinds this request may see (Global View, the strip's gate, the
    kind's own settings permission)."""
    from . import status_strip
    if getattr(request, 'current_organization', None) is not None:
        return []
    if not status_strip.gate_strip(request):
        return []
    user = request.user
    out = []
    for kind in KINDS:
        try:
            if kind.allowed(user):
                out.append(kind)
        except Exception:
            logger.debug('services widget: %s permission check failed', kind.key, exc_info=True)
    return out


def _cache_key(request):
    """User, view (customer or Global View) and the access generations, as
    status_strip._cache_key: an access change shows at the next read."""
    from accounts import authz_cache
    org = getattr(request, 'current_organization', None)
    try:
        gen = authz_cache.local_generation()
    except Exception:
        gen = 0
    shared = authz_cache.shared_generation(request)
    return f'services-more:v1:{request.user.pk}:{getattr(org, "pk", "g")}:{gen}:{shared}'


def items(request, now=None):
    """Tiles for the configured install-wide services this request may see,
    from stored state only; cached per user and view (status_strip
    CACHE_SECONDS)."""
    from . import status_strip
    kinds = visible_kinds(request)
    if not kinds:
        return []
    key = _cache_key(request)
    cached = cache.get(key)
    if cached is not None:
        return cached
    from core.models import SystemSetting
    ctx = {'now': now or timezone.now(), 'settings': SystemSetting.get_settings_for_request(),
           'user': request.user}
    out = []
    for kind in kinds:
        try:
            out.extend(_item(kind, e) for e in kind.read(ctx))
        except Exception:
            logger.exception('services widget: %s status unavailable', kind.key)
    cache.set(key, out, status_strip.CACHE_SECONDS)
    return out
