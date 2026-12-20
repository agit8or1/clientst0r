"""
Suspicious vault access detection (roadmap 151.13, WP-09; ARCHITECTURE.md section 6).

Flow
  1. Inside the disclosure transaction (vault.disclosure.disclose) the
     disclosure is counted: record_disclosure() adds one to the actor's own
     metric (human_disclosure, extension_totp or automated_use) and, for a
     human disclosure, the customer touch. A disclosure that cannot be counted
     is not made (the exception rolls the transaction back: fail closed).
  2. After commit (transaction.on_commit, robust) the rules that metric feeds
     are evaluated: evaluate_disclosure(). Failed step-ups
     (record_stepup_failure), refused requests (record_denied) and emergency
     access (emergency_access) feed their own rules the same way.
  3. A rule at its threshold opens an incident (or counts one more
     occurrence of the open one: one incident and one notification per
     burst, however many workers evaluate at once: the unique dedupe key
     decides), and in enforce mode a suspension or throttle.

Mode: every rule is seeded in monitor mode (migration 0029). Monitor records
the incident and notifies; only enforce suspends. Rules that never suspend
(alerts, incidents, notifications) behave the same in both modes.

DoS: a suspension is opened only from the user's OWN suspendable counters
(vault.counters.suspendable_count refuses metrics anyone else can drive), so
refused attempts by someone else against a victim never suspend the victim.
Automated server-side use (breach checks, sync, scheduled scans) is counted
as automated_use and feeds no rule.

Nothing here reads, logs or stores a secret: incidents carry rule, actor,
customer, entry id and counts only.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional, Tuple

from django.db import DEFAULT_DB_ALIAS, IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from . import counters

logger = logging.getLogger('vault')

KIND_COUNT = 'count'      # SUM of metrics in the window >= threshold
KIND_SPREAD = 'spread'    # distinct customers in the window >= threshold
KIND_EVENT = 'event'      # each matching event

ACTION_ALERT = 'alert'
ACTION_INCIDENT = 'incident'
ACTION_SUSPEND = 'suspend'
ACTION_THROTTLE = 'throttle'
ACTION_NOTIFY = 'notify'

SEVERITY_RANK = {'low': 0, 'medium': 1, 'high': 2, 'critical': 3}

# Refusal codes that are unauthorized attempts (not normal flow such as an
# approval or step-up being asked for).
DENIED_CODES = frozenset({'reveal_denied', 'permission_denied', 'channel_not_allowed'})


@dataclass(frozen=True)
class RuleDef:
    key: str
    label: str
    description: str
    kind: str
    action: str
    metrics: Tuple[str, ...] = ()
    enforceable: bool = False
    threshold: int = 1
    window_seconds: int = 300
    suspend_seconds: int = 0
    severity: str = 'medium'
    unit: str = 'events'


RULES = {r.key: r for r in (
    RuleDef('reveal_burst_alert', 'Many disclosures (alert)',
            'A user reveals or copies many secrets in a short time: administrator alert.',
            KIND_COUNT, ACTION_ALERT, ('human_disclosure',), threshold=10, window_seconds=300,
            severity='medium', unit='disclosures'),
    RuleDef('reveal_burst_suspend', 'Many disclosures (suspend)',
            "A user reveals very many secrets in a short time: in enforce mode the user's vault "
            'disclosures are suspended for the suspension time (sign-in and browsing the vault keep working).',
            KIND_COUNT, ACTION_SUSPEND, ('human_disclosure',), enforceable=True, threshold=25,
            window_seconds=900, suspend_seconds=900, severity='high', unit='disclosures'),
    RuleDef('customer_spread', 'Many customers',
            "A user discloses secrets from many different customers' vaults in a short time: security incident.",
            KIND_SPREAD, ACTION_INCIDENT, ('human_disclosure',), threshold=5, window_seconds=300,
            severity='high', unit='customers'),
    RuleDef('unlock_failures', 'Failed vault unlocks',
            'Repeated failed identity confirmations before a disclosure (step-up, host-proof vault unlock): '
            "in enforce mode the user's disclosures are throttled for the suspension time and the user's "
            'vault confirmations are ended, so they must authenticate again.',
            KIND_COUNT, ACTION_THROTTLE, ('stepup_failure', 'hp_unlock_failure'), enforceable=True,
            threshold=5, window_seconds=600, suspend_seconds=600, severity='medium', unit='failures'),
    RuleDef('extension_totp_volume', 'Browser extension TOTP volume',
            'Unusually many TOTP codes generated through the browser extension (counted separately from '
            'reveals): administrator alert.',
            KIND_COUNT, ACTION_ALERT, ('extension_totp',), threshold=30, window_seconds=300,
            severity='medium', unit='codes'),
    RuleDef('denied_attempts', 'Unauthorized attempts',
            'Many refused vault requests by one user or address (wrong customer, missing permission, '
            "blocked channel). Counted against whoever made them, never the target; never suspends.",
            KIND_COUNT, ACTION_INCIDENT, ('denied_attempt', 'unauthenticated_attempt'), threshold=20,
            window_seconds=600, severity='medium', unit='refusals'),
    RuleDef('critical_after_hours', 'Critical credential after hours',
            'A Critical credential is disclosed outside business hours: immediate notification '
            '(Critical credentials already need approval by default).',
            KIND_EVENT, ACTION_NOTIFY, ('human_disclosure',), threshold=1, window_seconds=3600,
            severity='high'),
    RuleDef('new_device', 'Unrecognised device',
            'A user discloses a secret from a device not seen before for them (the first device a user is '
            'seen with is recorded without an alert): notification. In enforce mode a browser session on an '
            'unrecognised device must also confirm its identity (step-up) before the disclosure; the device '
            'is recognised from then on. Bearer tokens (extension, API, mobile) are notified only.',
            KIND_EVENT, ACTION_NOTIFY, ('human_disclosure',), enforceable=True, threshold=1,
            window_seconds=3600, severity='low'),
    RuleDef('rapid_copy', 'Rapid copying',
            'Many secrets copied to the clipboard from the vault pages in a short time (reported by the '
            "page's copy buttons, so only where the browser lets the page observe it): administrator alert.",
            KIND_COUNT, ACTION_ALERT, ('copy_event',), threshold=10, window_seconds=120,
            severity='medium', unit='copies'),
    RuleDef('privilege_change', 'Vault privilege change',
            'A role, membership or account change that gives someone vault permissions that reveal or '
            'administer secrets (reveal, approve, access rules, extension, vault security, superuser): '
            'notification.',
            KIND_EVENT, ACTION_NOTIFY, (), threshold=1, window_seconds=300, severity='high'),
    RuleDef('policy_change', 'Vault policy change',
            'A change to classification policies, access rules, detection rules, hardware-key settings or '
            'vault security settings: notification (switching this rule off is reported too).',
            KIND_EVENT, ACTION_NOTIFY, (), threshold=1, window_seconds=300, severity='medium'),
    RuleDef('key_change', 'Encryption key change',
            'A root key added, retired or changed, a key rotation or migration job started, envelope or '
            'integration-secret writes switched, legacy reads finalized, or the lockdown recovery code '
            'replaced: notification.',
            KIND_EVENT, ACTION_NOTIFY, (), threshold=1, window_seconds=300, severity='high'),
    RuleDef('emergency_access', 'Emergency access',
            'Break-glass access and other emergency access: immediate notification to security administrators.',
            KIND_EVENT, ACTION_NOTIFY, (), threshold=1, window_seconds=60, severity='critical'),
)}

RULE_ORDER = tuple(RULES)


@dataclass(frozen=True)
class RuleConfig:
    key: str
    enabled: bool
    mode: str
    threshold: int
    window_seconds: int
    suspend_seconds: int
    severity: str

    @property
    def definition(self) -> RuleDef:
        return RULES[self.key]

    @property
    def enforcing(self) -> bool:
        return self.definition.enforceable and self.mode == 'enforce'


def _default_config(key) -> RuleConfig:
    d = RULES[key]
    return RuleConfig(key, True, 'monitor', d.threshold, d.window_seconds, d.suspend_seconds, d.severity)


def rule_configs(using=None) -> dict:
    """{key: RuleConfig}: the stored row, or the built-in default (monitor
    mode) for a rule without one."""
    from .models_detection import VaultDetectionRule
    rows = {r.key: r for r in VaultDetectionRule.objects.using(using or DEFAULT_DB_ALIAS).all()}
    out = {}
    for key in RULE_ORDER:
        row = rows.get(key)
        if row is None:
            out[key] = _default_config(key)
        else:
            out[key] = RuleConfig(key, row.enabled, row.mode, max(1, int(row.threshold)),
                                  max(60, int(row.window_seconds)), int(row.suspend_seconds), row.severity)
    return out


# --- step 1: counting (inside the disclosure transaction) -------------------------

def disclosure_metric(access, *, channel, field, action) -> str:
    """Which metric a disclosure counts toward. Server-side use is automated;
    TOTP codes through the extension have their own metric."""
    if action == 'check' or (access is not None and (getattr(access, 'purpose', 'human') == 'automated'
                                                      or getattr(access, 'action', '') == 'server_use')):
        return 'automated_use'
    if channel == 'extension' and field == 'totp_code':
        return 'extension_totp'
    return 'human_disclosure'


def record_disclosure(request, password, *, access=None, channel, field, action, using=None) -> None:
    """Count one disclosure for the signed-in actor (in the caller's
    transaction) and schedule the rule evaluation for after commit. Raises
    when the counter cannot be written (the caller's transaction then rolls
    back and nothing is disclosed)."""
    user = getattr(request, 'user', None)
    user_id = getattr(user, 'pk', None) if getattr(user, 'is_authenticated', False) else None
    if not user_id:
        return
    alias = using or DEFAULT_DB_ALIAS
    metric = disclosure_metric(access, channel=channel, field=field, action=action)
    now = timezone.now()
    counters.increment(metric, actor_id=user_id, at=now, using=alias)
    org_id = getattr(password, 'organization_id', None)
    if metric == 'human_disclosure' and org_id:
        counters.touch_customer(user_id, org_id, at=now, using=alias)
    if metric == 'automated_use':
        return  # feeds no rule
    try:
        from audit.vault_fields import device_id
        device = device_id(request) or ''
    except Exception:  # noqa: BLE001 - no device id, no device rule
        device = ''
    context = {
        'user_id': int(user_id), 'metric': metric, 'organization_id': org_id,
        'password_id': getattr(password, 'pk', None),
        'classification': getattr(password, 'classification', '') or '',
        'device_id': device, 'channel': channel, 'at': now,
    }
    transaction.on_commit(lambda: _safe(evaluate_disclosure, context, using=alias), using=alias, robust=True)


def record_stepup_failure(user, *, using=None) -> None:
    """The user's own failed identity confirmation (step-up)."""
    _record_event('stepup_failure', user, using=using)


def record_unlock_failure(user, *, using=None) -> None:
    """The user's own failed host-proof vault unlock (151.16 calls this)."""
    _record_event('hp_unlock_failure', user, using=using)


def _record_event(metric, user, *, using=None):
    user_id = int(getattr(user, 'pk', user) or 0)
    if not user_id:
        return
    alias = using or DEFAULT_DB_ALIAS
    try:
        counters.increment(metric, actor_id=user_id, using=alias)
    except Exception:  # noqa: BLE001 - never turns a refusal into an error
        logger.warning('Vault detection could not count %s', metric)
        return
    context = {'user_id': user_id, 'metric': metric, 'at': timezone.now()}
    transaction.on_commit(lambda: _safe(evaluate_metric_rules, context, using=alias), using=alias, robust=True)


def record_denied(req, decision, *, using=None) -> None:
    """A refused vault request, counted against whoever made it: the signed-in
    actor, else the source address. Never against the credential's owner."""
    if decision is None or decision.allowed or decision.code not in DENIED_CODES:
        return
    alias = using or DEFAULT_DB_ALIAS
    user = getattr(req, 'user', None)
    user_id = getattr(user, 'pk', None) if getattr(user, 'is_authenticated', False) else None
    source = ''
    if not user_id:
        request = getattr(req, 'request', None)
        try:
            from core.client_ip import get_client_ip
            source = (get_client_ip(request) or '') if request is not None else ''
        except Exception:  # noqa: BLE001
            source = (getattr(request, 'META', {}) or {}).get('REMOTE_ADDR', '') if request is not None else ''
        if not source:
            return
    metric = 'denied_attempt' if user_id else 'unauthenticated_attempt'
    try:
        counters.increment(metric, actor_id=user_id or 0, source=source, using=alias)
    except Exception:  # noqa: BLE001
        logger.warning('Vault detection could not count a refused request')
        return
    context = {'user_id': int(user_id or 0), 'source': source, 'metric': metric, 'at': timezone.now()}
    transaction.on_commit(lambda: _safe(evaluate_metric_rules, context, using=alias), using=alias, robust=True)


def emergency_access(*, user, kind, organization=None, password=None, reference='', using=None):
    """Emergency access (break-glass, an exemption, a lockdown recovery):
    always an incident and an immediate notification. `reference` makes the
    incident unique (for example the reveal request id). Returns the
    incident or None."""
    alias = using or DEFAULT_DB_ALIAS
    try:
        config = rule_configs(alias)['emergency_access']
        if not config.enabled:
            return None
        user_id = int(getattr(user, 'pk', user) or 0) or None
        org_id = getattr(organization, 'pk', organization) or getattr(password, 'organization_id', None)
        who = _username(user_id, alias)
        target = f' on entry #{password.pk}' if password is not None else ''
        summary = f'{kind.replace("_", " ").capitalize()} used by {who}{target}.'
        key = f'emergency_access:{kind}:{reference or timezone.now().timestamp()}'
        incident, created = _open_incident(key, config, actor_id=user_id, organization_id=org_id,
                                           summary=summary, using=alias)
        return incident
    except Exception:  # noqa: BLE001 - the emergency action itself already happened and was audited
        logger.error('Vault detection could not record emergency access (%s)', kind)
        return None


def record_copy_event(user, password, *, using=None) -> None:
    """A secret copied from a vault page (the page's copy button reported it).
    Counted for the actor only, alert only (rapid_copy)."""
    user_id = int(getattr(user, 'pk', user) or 0)
    if not user_id:
        return
    alias = using or DEFAULT_DB_ALIAS
    counters.increment('copy_event', actor_id=user_id, using=alias)
    context = {'user_id': user_id, 'metric': 'copy_event', 'at': timezone.now(),
               'organization_id': getattr(password, 'organization_id', None)}
    transaction.on_commit(lambda: _safe(evaluate_metric_rules, context, using=alias), using=alias, robust=True)


def change_event(rule_key, *, summary, actor_id=None, organization_id=None, reference='', force=False,
                 using=None):
    """A monitored change (privilege_change, policy_change, key_change, see
    vault.monitors): one incident and notification per reference. `force`
    reports even when the rule is off (the change that switched it off).
    Returns the incident or None. Never raises."""
    alias = using or DEFAULT_DB_ALIAS
    try:
        config = rule_configs(alias)[rule_key]
        if not config.enabled and not force:
            return None
        key = f'{rule_key}:{reference or timezone.now().timestamp()}'
        incident, _created = _open_incident(key, config, actor_id=actor_id or None,
                                            organization_id=organization_id, summary=summary[:1000],
                                            using=alias)
        return incident
    except Exception as exc:  # noqa: BLE001 - the change itself already happened and was audited
        logger.error('Vault detection could not record %s (%s)', rule_key, type(exc).__name__)
        return None


# --- step 2: evaluation (after commit) -------------------------------------------

def _safe(fn, context, *, using=None):
    try:
        return fn(context, using=using)
    except Exception as exc:  # noqa: BLE001 - logged without values; the disclosure stays audited
        logger.error('Vault detection evaluation failed (%s)', type(exc).__name__)
        return None


def _rules_for_metric(metric):
    return [key for key in RULE_ORDER
            if RULES[key].kind in (KIND_COUNT, KIND_SPREAD) and metric in RULES[key].metrics]


def evaluate_metric_rules(context, *, using=None):
    """Evaluate every count / spread rule the context's metric feeds. Returns
    the list of (rule key, incident, created, suspension)."""
    alias = using or DEFAULT_DB_ALIAS
    configs = rule_configs(alias)
    now = context.get('at') or timezone.now()
    results = []
    for key in _rules_for_metric(context['metric']):
        config = configs[key]
        if not config.enabled:
            continue
        outcome = _evaluate_count_rule(config, context, now, alias)
        if outcome is not None:
            results.append(outcome)
    return results


def evaluate_disclosure(context, *, using=None):
    """After a human disclosure (or extension TOTP code): the count rules,
    then the event rules (critical after hours, unrecognised device)."""
    alias = using or DEFAULT_DB_ALIAS
    results = evaluate_metric_rules(context, using=alias)
    if context.get('metric') != 'human_disclosure':
        return results
    configs = rule_configs(alias)
    now = context.get('at') or timezone.now()
    config = configs['critical_after_hours']
    if config.enabled and context.get('classification') == 'critical' and not in_business_hours(
            now, context.get('organization_id'), using=alias):
        hour = int(now.timestamp()) // config.window_seconds * config.window_seconds
        who = _username(context['user_id'], alias)
        summary = (f'{who} disclosed Critical entry #{context.get("password_id")} outside business hours '
                   f'({timezone.localtime(now):%Y-%m-%d %H:%M}, channel {context.get("channel")}).')
        incident, created = _open_incident(
            f'critical_after_hours:{context["user_id"]}:{context.get("organization_id")}:{hour}', config,
            actor_id=context['user_id'], organization_id=context.get('organization_id'),
            summary=summary, using=alias, now=now)
        results.append(('critical_after_hours', incident, created, None))
    config = configs['new_device']
    device = context.get('device_id') or ''
    if config.enabled and device and _is_new_device(context['user_id'], device, now, alias):
        who = _username(context['user_id'], alias)
        summary = (f'{who} disclosed a secret from a device not seen before for this account '
                   f'(device {device[:8]}, channel {context.get("channel")})'
                   + ('; enforce mode: the browser session confirmed its identity first.'
                      if config.enforcing and context.get('channel') == 'web' else '.'))
        incident, created = _open_incident(f'new_device:{context["user_id"]}:{device}', config,
                                           actor_id=context['user_id'], summary=summary, using=alias, now=now)
        results.append(('new_device', incident, created, None))
    return results


def _window_count(config, context, now, alias) -> int:
    d = config.definition
    if d.kind == KIND_SPREAD:
        return counters.distinct_customers(context['user_id'], config.window_seconds, now=now, using=alias)
    total = 0
    for metric in d.metrics:
        if context.get('user_id'):
            total += counters.window_sum(metric, actor_id=context['user_id'], window_seconds=config.window_seconds,
                                         now=now, using=alias) if metric != 'unauthenticated_attempt' else 0
        elif context.get('source') and metric == 'unauthenticated_attempt':
            total += counters.window_sum(metric, source=context['source'], window_seconds=config.window_seconds,
                                         now=now, using=alias)
    return total


def _evaluate_count_rule(config, context, now, alias):
    count = _window_count(config, context, now, alias)
    if count < config.threshold:
        return None
    d = config.definition
    user_id = context.get('user_id') or None
    who = _username(user_id, alias) if user_id else f'address {context.get("source")}'
    minutes = max(1, config.window_seconds // 60)
    summary = f'{who}: {count} {d.unit} in {minutes} minutes (threshold {config.threshold}).'
    if d.enforceable and not config.enforcing:
        summary += (f' Monitor mode: no {"throttle" if d.action == ACTION_THROTTLE else "suspension"} applied '
                    f'(enforce mode would block disclosures for {max(1, config.suspend_seconds // 60)} minutes).')
    actor_key = user_id or f'src:{context.get("source")}'
    incident, created = _open_incident(None, config, actor_id=user_id, source=context.get('source') or '',
                                       summary=summary, using=alias, now=now, actor_key=actor_key)
    suspension = None
    if config.enforcing and user_id:
        suspension = _open_suspension(user_id, config, incident, now, alias)
    return (config.key, incident, created, suspension)


def _open_suspension(user_id, config, incident, now, alias):
    """Suspend the user's disclosures (enforce mode). The count is re-read
    from the user's OWN suspendable counters (counters.suspendable_count
    refuses any metric someone else can drive), never taken from the
    caller. One suspension per (rule, user, window)."""
    from .models_security import VaultSuspension
    d = config.definition
    total = sum(counters.suspendable_count(user_id, m, config.window_seconds, now=now, using=alias)
                for m in d.metrics)
    if total < config.threshold:
        return None
    window_start = int(now.timestamp()) // config.window_seconds * config.window_seconds
    dedupe_key = f'{config.key}:{user_id}:{window_start}'
    manager = VaultSuspension.objects.db_manager(alias)
    expires = now + timedelta(seconds=config.suspend_seconds) if config.suspend_seconds else None
    reason = (f'{d.label}: {total} {d.unit} in {max(1, config.window_seconds // 60)} minutes '
              f'(threshold {config.threshold}).')
    try:
        with transaction.atomic(using=alias):
            suspension = manager.create(user_id=user_id, rule_key=config.key, channels=[], reason=reason,
                                        dedupe_key=dedupe_key, incident=incident, created_at=now, last_seen=now,
                                        expires_at=expires)
            if d.action == ACTION_THROTTLE:
                # Require authentication again: end the user's vault confirmations.
                from .generation import bump_session_generation
                bump_session_generation('user', user_id, using=alias)
        return suspension
    except IntegrityError:
        manager.filter(dedupe_key=dedupe_key).update(occurrences=F('occurrences') + 1, last_seen=now)
        return manager.filter(dedupe_key=dedupe_key).first()


def _open_incident(dedupe_key, config, *, actor_id=None, source='', organization_id=None, summary='',
                   using=None, now=None, actor_key=None):
    """Create the incident, or count one more occurrence of the open one.

    For threshold rules (dedupe_key None) an open or acknowledged incident of
    the same rule and actor seen within the window is continued; otherwise a
    new one is created under `rule:actor:window_start`. Concurrent evaluators
    race on the unique key: exactly one creates it and only the creator
    notifies (one notification per incident)."""
    from .models_security import VaultSecurityIncident as Incident
    alias = using or DEFAULT_DB_ALIAS
    now = now or timezone.now()
    if dedupe_key is None:
        open_qs = (Incident.objects.using(alias)
                   .filter(rule_key=config.key, status__in=(Incident.STATUS_OPEN, Incident.STATUS_ACK),
                           last_seen__gte=now - timedelta(seconds=config.window_seconds)))
        open_qs = open_qs.filter(actor_id=actor_id) if actor_id else open_qs.filter(actor_id__isnull=True,
                                                                                    source=source)
        existing = open_qs.order_by('-last_seen').values_list('dedupe_key', flat=True).first()
        if existing:
            dedupe_key = existing
        else:
            window_start = int(now.timestamp()) // config.window_seconds * config.window_seconds
            dedupe_key = f'{config.key}:{actor_key}:{window_start}'
    org = None
    if organization_id:
        from core.models import Organization
        org = Organization.objects.using(alias).filter(pk=organization_id).first()
    incident, created = Incident.record(dedupe_key[:191], rule_key=config.key, severity=config.severity,
                                        actor_id=actor_id, source=source, organization=org,
                                        summary=summary, now=now, using=alias)
    if not created and summary:
        Incident.objects.using(alias).filter(pk=incident.pk).update(summary=summary)
    from . import notify
    if created:
        notify.incident_opened(incident.pk, using=alias)
    else:
        notify.digest_due(using=alias)  # repeats: one digest per 15 minutes at most
    return incident, created


def _is_new_device(user_id, device, now, alias) -> bool:
    """Record the device; True when the user already had another device (the
    first device an account is seen with is enrolled silently)."""
    from .models_detection import VaultKnownDevice
    manager = VaultKnownDevice.objects.db_manager(alias)
    if manager.filter(user_id=user_id, device_id=device).update(last_seen=now):
        return False
    had_other = manager.filter(user_id=user_id).exists()
    try:
        with transaction.atomic(using=alias):
            manager.create(user_id=user_id, device_id=device, first_seen=now, last_seen=now)
    except IntegrityError:
        return False  # a concurrent disclosure from the same device recorded it
    return had_other


def _username(user_id, alias) -> str:
    if not user_id:
        return 'unknown user'
    from django.contrib.auth import get_user_model
    name = get_user_model().objects.using(alias).filter(pk=user_id).values_list('username', flat=True).first()
    return name or f'user #{user_id}'


# --- business hours -------------------------------------------------------------

def in_business_hours(moment, organization_id=None, *, using=None) -> bool:
    """The customer's SLA calendar when configured to use it and one applies,
    else the fixed hours of VaultDetectionSettings (install time zone)."""
    from .models_detection import VaultDetectionSettings
    settings = VaultDetectionSettings.get_solo(using=using)
    if settings.business_hours_source == VaultDetectionSettings.HOURS_CALENDAR:
        try:
            from core.models import Organization
            from psa.sla_calendar import in_business_hours as calendar_hours
            org = Organization.objects.filter(pk=organization_id).first() if organization_id else None
            answer = calendar_hours(moment, org)
            if answer is not None:
                return bool(answer)
        except Exception:  # noqa: BLE001 - no calendar: the fixed hours decide
            pass
    local = timezone.localtime(moment)
    days = settings.business_days or []
    if local.weekday() not in days:
        return False
    start, end = settings.business_start, settings.business_end
    now_t = local.time()
    if start <= end:
        return start <= now_t < end
    return now_t >= start or now_t < end  # overnight shift


# --- administration ---------------------------------------------------------------

def lift_suspension(suspension, *, by, using=None) -> bool:
    """Lift an active suspension (bumps the policy generation through the
    model signal, so every worker allows disclosures again at once)."""
    if suspension.lifted_at is not None:
        return False
    suspension.lifted_at = timezone.now()
    suspension.lifted_by = by
    suspension.save(update_fields=['lifted_at', 'lifted_by'])
    return True


def active_suspensions_for_incident(incident):
    now = timezone.now()
    return [s for s in incident.suspensions.all() if s.is_active_at(now)]


def visible_incidents(user, *, permission='vault_security_view'):
    """Incidents `user` may see: every incident with the permission
    install-wide, otherwise the customer-scoped incidents of the customers
    where they hold it. None when they may see none."""
    from accounts.permission_utils import orgs_with_perm
    from .models_security import VaultSecurityIncident as Incident
    from .policy_state import can_admin_vault_security, can_view_vault_security
    check = can_admin_vault_security if permission == 'vault_security_admin' else can_view_vault_security
    if check(user):
        return Incident.objects.all()
    from accounts.permission_utils import is_msp_staff
    if not is_msp_staff(user):
        return None  # customer users never see incidents about the MSP's staff
    org_ids = set()
    for perm in ({permission, 'vault_security_admin'} if permission == 'vault_security_view' else {permission}):
        try:
            ids = orgs_with_perm(user, perm)
        except Exception:  # noqa: BLE001 - fail closed
            ids = set()
        if ids is None:
            return Incident.objects.all()
        org_ids |= set(ids or ())
    if not org_ids:
        return None
    return Incident.objects.filter(organization_id__in=org_ids)


def open_counts():
    from .models_security import VaultSecurityIncident as Incident, VaultSuspension
    now = timezone.now()
    open_qs = Incident.objects.filter(status__in=(Incident.STATUS_OPEN, Incident.STATUS_ACK))
    return {
        'open': open_qs.count(),
        'open_high': open_qs.filter(severity__in=('high', 'critical'), status=Incident.STATUS_OPEN).count(),
        'suspensions': VaultSuspension.objects.filter(lifted_at__isnull=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now)).count(),
    }


def system_warnings():
    """core.system_warnings provider: open high / critical incidents and
    active disclosure suspensions (no secrets, counts and ids only)."""
    from django.urls import reverse
    from .models_security import VaultSecurityIncident as Incident
    counts = open_counts()
    url = reverse('vault:security_incidents')
    out = []
    if counts['open_high']:
        latest = (Incident.objects.filter(status=Incident.STATUS_OPEN, severity__in=('high', 'critical'))
                  .order_by('-last_seen').first())
        out.append({
            'id': f'vault_incident:{latest.pk}',
            'severity': 'critical' if latest.severity == 'critical' else 'high',
            'category': 'vault_security',
            'title': f'Vault security incidents open ({counts["open_high"]} high or critical)',
            'detail': f'Latest: {RULES.get(latest.rule_key).label if latest.rule_key in RULES else latest.rule_key}, '
                      f'{timezone.localtime(latest.last_seen):%Y-%m-%d %H:%M}',
            'action_url': url + '?status=open', 'action_label': 'Review', 'source_date': latest.last_seen,
        })
    if counts['suspensions']:
        out.append({
            'id': 'vault_suspensions', 'severity': 'medium', 'category': 'vault_security',
            'title': f'Vault disclosures suspended for {counts["suspensions"]} account(s)',
            'detail': 'Suspended by a detection rule in enforce mode; lift from the incident page.',
            'action_url': url, 'action_label': 'Review', 'source_date': None,
        })
    return out


def bell_count(user, ctx=None) -> Optional[int]:
    """Open incidents for the notification bell (security viewers only)."""
    from .models_security import VaultSecurityIncident as Incident
    qs = visible_incidents(user)
    if qs is None:
        return None
    return qs.filter(status=Incident.STATUS_OPEN).count()


def prune(older_than_seconds=86400):
    """Scheduler task vault_detection_prune: counter buckets and customer
    touches older than a day (incidents, suspensions and devices are kept)."""
    return counters.prune(older_than_seconds)


def customer_open_incidents(user, org):
    """Customer 360: open and acknowledged vault incidents of `org` for a
    user holding vault_security_view there, with the filtered list link.
    None when the user may not see them."""
    from django.urls import reverse
    from .models_security import VaultSecurityIncident as Incident
    from .policy_state import can_view_vault_security
    if org is None or not can_view_vault_security(user, org):
        return None
    count = Incident.objects.filter(organization=org,
                                    status__in=(Incident.STATUS_OPEN, Incident.STATUS_ACK)).count()
    from .security_summary import dashboard_link
    return {'count': count,
            'url': reverse('vault:security_incidents') + f'?org={org.pk}&status=open',
            'dashboard_url': dashboard_link(user, org)}
