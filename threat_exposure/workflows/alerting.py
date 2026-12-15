"""119.17 Intelligence alert rules and escalation (spec section 17).

Rules (`IntelAlertRule`) evaluate a fixed list of conditions over stored rows
(customer impact through workflows.impact, campaigns, gaps, inventory runs and
intelligence sources). Nothing executes an action: an alert is a notification
and a record, never a change in an RMM or on a device, and never a message to
a customer (spec 17.29: there is no customer channel).

Per run (`run`, the ti_alerts task):
  1. every enabled rule produces candidates (dedup key, customer, severity, title, detail);
  2. deduplication: an open alert with the same key only counts the repeat; an acknowledged one is
     re-raised only after the rule's cooldown;
  3. alert-storm guard: at most `max_alerts_per_run` new alerts per rule and RUN_CAP per run; the rest are
     summarized in one alert (counts only);
  4. suppression: an active suppression rule (IntelAlertSuppression: rule, condition, customer and threat
     criteria, a reason and an end date; listed, created and ended on the Suppressions page, audited), or a
     maintenance window of the customer (psa routing AlertMaintenanceWindow covering the whole
     customer, or the rule's own window) suppresses; quiet hours hold the alert (delivered when they end,
     e-mail held for digests) unless it is an emergency, the rule allows the override and "Emergency
     notifications" is on;
  5. delivery through workflows.channels to the rule's recipients who may see the customer (an MSP-wide
     alert only to recipients who see every customer), and projection into the shared event layer
     (events source threat_intel) so the Operations views list it;
  6. escalation: an alert left unacknowledged past `escalate_after_minutes` goes to `escalate_to` (up to
     MAX_ESCALATIONS times);
  7. delivery failures stay on the alert (delivery_log, state failed) and on the channel.

Acknowledgement (`acknowledge`) needs threat_view_details at the customer
(every customer for an MSP-wide alert) and is audited.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from .. import access, audit
from . import channels, impact

VIEW_PERM = access.INTEL_IMPACT_PERM       # threat_view_details
MANAGE_PERM = 'threat_manage_notifications'
SWITCH = 'notifications_enabled'
EMERGENCY_SWITCH = 'intel_emergency_notifications_enabled'
SEVERITY_RANK = {'emergency': 0, 'critical': 1, 'high': 2, 'medium': 3, 'low': 4}
RUN_CAP = 200
MAX_SUPPRESSION_DAYS = 90
MAX_ESCALATIONS = 3
OPEN_STATES = ('pending', 'held', 'sent', 'failed')
VENDOR_KINDS = ('vendor_compromise', 'vendor_breach', 'supply_chain', 'rmm_compromise', 'auth_provider_incident',
                'cloud_incident')

# key -> (label, help, parameters)
CONDITIONS = {
    'kev_internet_facing': ('Known exploited vulnerability on an internet-facing service',
                            'A threat listed as known exploited (or exploited in the wild) affects an '
                            'internet-facing service of the customer.', ()),
    'critical_multi_customer': ('Critical threat affecting several customers',
                                'A critical threat affects at least "min_customers" customers (MSP-wide alert, '
                                'counts only).', ('min_customers',)),
    'overdue_remediation': ('Security update missing after its remediation deadline',
                            'A remediation campaign target or a finding raised from a threat is past its '
                            'deadline and not completed.', ()),
    'vendor_compromise': ('Compromise of a vendor the customer uses',
                          'A vendor, supply-chain, RMM or identity-provider compromise matches the customer.', ()),
    'unassigned_affected': ('Affected asset with no assigned technician',
                            'Items affected by a threat have no responsible technician.', ()),
    'missing_critical_inventory': ('Critical inventory information unavailable',
                                   'High-severity documentation gaps keep threats from being assessed.', ()),
    'sync_failed': ('Failed integration synchronization',
                    'An inventory or evidence adapter run failed for the customer.', ()),
    'source_unavailable': ('Threat intelligence source unavailable',
                           'An enabled intelligence source has failed "min_failures" times in a row (MSP-wide).',
                           ('min_failures',)),
}
MSP_WIDE_CONDITIONS = frozenset({'critical_multi_customer', 'source_unavailable'})


def enabled():
    return access.intel_feature_enabled(SWITCH)


def _cand(key, org_id, severity, title, detail='', threat_id=None, match_id=None, emergency=False):
    return {'key': key, 'org_id': org_id, 'severity': severity, 'title': title[:300], 'detail': detail[:4000],
            'threat_id': threat_id, 'match_id': match_id, 'emergency': emergency}


def _sev(threat):
    return threat.severity if threat.severity in SEVERITY_RANK else 'high'


# --- conditions (each returns candidates; bounded queries) ---------------------------------------------------------

def c_kev_internet_facing(rule, org_ids, now):
    qs = (impact.affected(org_ids).filter(Q(threat__kev_listed=True)
                                          | Q(threat__exploitation_status__in=('active', 'widespread'))
                                          | Q(advisory__exploited=True))
          .select_related('threat', 'organization', 'external_service', 'advisory'))
    per = defaultdict(list)
    for m in qs[:5000]:
        if impact.is_internet_facing(m):
            per[(m.organization_id, m.threat_id)].append(m)
    out = []
    for (org_id, _tid), ms in per.items():
        t = ms[0].threat
        confirmed = any(m.status == 'confirmed_affected' for m in ms)
        items = ', '.join(sorted({m.inventory_label for m in ms}))[:1000]
        out.append(_cand(f'kev:{org_id}:{t.pk}', org_id, 'critical',
                         f'Known exploited {t.canonical_key} on an internet-facing service of {ms[0].organization.name}',
                         f'{t.title}\nAffected: {items}', threat_id=t.pk, match_id=ms[0].pk,
                         emergency=confirmed and t.kev_listed))
    return out


def c_critical_multi_customer(rule, org_ids, now):
    from ..models import Threat
    n = max(int((rule.parameters or {}).get('min_customers') or 2), 2)
    rows = (impact.affected(None).filter(threat__severity='critical').order_by().values('threat_id')
            .annotate(customers=Count('organization', distinct=True), items=Count('pk'))
            .filter(customers__gte=n)[:200])
    threats = Threat.objects.in_bulk([r['threat_id'] for r in rows])
    out = []
    for r in rows:
        t = threats.get(r['threat_id'])
        if t is None:
            continue
        out.append(_cand(f'multi:{t.pk}', None, 'critical',
                         f'Critical {t.canonical_key} affects {r["customers"]} customers',
                         f'{t.title}\n{r["items"]} affected item(s). Consider a remediation campaign.',
                         threat_id=t.pk))
    return out


def c_overdue_remediation(rule, org_ids, now):
    from ..models import CampaignTarget, Finding
    today = timezone.localdate(now)
    out = []
    targets = (CampaignTarget.objects.filter(campaign__status='active', campaign__deadline__lt=today)
               .exclude(status__in=('completed', 'verified', 'not_applicable', 'cancelled'))
               .select_related('campaign', 'organization'))
    if org_ids is not None:
        targets = targets.filter(organization_id__in=org_ids)
    for t in targets[:1000]:
        out.append(_cand(f'overdue:c{t.pk}', t.organization_id, 'high',
                         f'Remediation overdue at {t.organization.name}: {t.campaign.title}',
                         f'Deadline {t.campaign.deadline:%Y-%m-%d}; status {t.get_status_display()}.',
                         threat_id=t.campaign.threat_id))
    findings = (Finding.objects.filter(detection_source='threat_intel', target_date__lt=today)
                .exclude(status__in=('remediated', 'false_positive', 'accepted_risk')).select_related('organization'))
    if org_ids is not None:
        findings = findings.filter(organization_id__in=org_ids)
    for f in findings[:1000]:
        out.append(_cand(f'overdue:f{f.pk}', f.organization_id, 'high',
                         f'Remediation overdue at {f.organization.name}: {f.title}'[:300],
                         f'Target date {f.target_date:%Y-%m-%d}; status {f.get_status_display()}.'))
    return out


def c_vendor_compromise(rule, org_ids, now):
    qs = (impact.current_matches(org_ids).filter(threat__kind__in=VENDOR_KINDS)
          .select_related('threat', 'organization'))
    seen = {}
    for m in qs[:5000]:
        seen.setdefault((m.organization_id, m.threat_id), m)
    return [_cand(f'vendor:{o}:{t}', o, _sev(m.threat),
                  f'{m.threat.get_kind_display()} affecting {m.organization.name}: {m.threat.title or m.threat.canonical_key}',
                  f'Matched on {m.inventory_label}.', threat_id=t, match_id=m.pk) for (o, t), m in seen.items()]


def c_unassigned_affected(rule, org_ids, now):
    qs = (impact.affected(org_ids).filter(Q(finding__isnull=True) | Q(finding__responsible_technician__isnull=True))
          .filter(Q(external_service__isnull=True) | Q(external_service__responsible_technician__isnull=True))
          .order_by().values('organization_id', 'organization__name').annotate(n=Count('pk')))
    return [_cand(f'unassigned:{r["organization_id"]}', r['organization_id'], 'medium',
                  f'{r["n"]} affected item(s) without a technician at {r["organization__name"]}',
                  'Assign a technician from the customer\'s advisory matches or a remediation campaign.')
            for r in qs[:1000]]


def c_missing_critical_inventory(rule, org_ids, now):
    from ..models import DocumentationGap
    qs = DocumentationGap.objects.filter(status='open', severity='high')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    rows = qs.order_by().values('organization_id', 'organization__name').annotate(n=Count('pk'))
    return [_cand(f'gaps:{r["organization_id"]}', r['organization_id'], 'medium',
                  f'{r["n"]} critical documentation gap(s) at {r["organization__name"]}',
                  'Threats cannot be fully assessed until the missing information is recorded.') for r in rows[:1000]]


def c_sync_failed(rule, org_ids, now):
    from ..models import AdapterRun
    qs = AdapterRun.objects.filter(ok=False, ran_at__gte=now - timedelta(days=2)).select_related('organization')
    if org_ids is not None:
        qs = qs.filter(organization_id__in=org_ids)
    return [_cand(f'sync:{r.organization_id}:{r.adapter_key}', r.organization_id, 'medium',
                  f'Synchronization failed at {r.organization.name}: {r.adapter_key}',
                  (r.error or 'The adapter run failed.')[:500]) for r in qs[:1000]]


def c_source_unavailable(rule, org_ids, now):
    from ..models import IntelSource
    n = max(int((rule.parameters or {}).get('min_failures') or 3), 1)
    return [_cand(f'source:{s.pk}', None, 'medium', f'Intelligence source unavailable: {s.label}',
                  f'{s.consecutive_failures} failed run(s) in a row; last success '
                  f'{s.last_success_at:%Y-%m-%d %H:%M}.' if s.last_success_at else
                  f'{s.consecutive_failures} failed run(s) in a row; never succeeded.')
            for s in IntelSource.objects.filter(enabled=True, consecutive_failures__gte=n)[:200]]


EVALUATORS = {
    'kev_internet_facing': c_kev_internet_facing, 'critical_multi_customer': c_critical_multi_customer,
    'overdue_remediation': c_overdue_remediation, 'vendor_compromise': c_vendor_compromise,
    'unassigned_affected': c_unassigned_affected, 'missing_critical_inventory': c_missing_critical_inventory,
    'sync_failed': c_sync_failed, 'source_unavailable': c_source_unavailable,
}


# --- helpers -----------------------------------------------------------------------------------------------------

def _in_quiet_hours(rule, now):
    start, end = rule.quiet_hours_start, rule.quiet_hours_end
    if not start or not end or start == end:
        return False
    t = timezone.localtime(now).time()
    return start <= t < end if start < end else (t >= start or t < end)


def _maintenance(rule, org_id, now):
    from psa.routing.models import AlertMaintenanceWindow
    w = rule.maintenance_window
    if w is not None and not w.is_cancelled and w.starts_at <= now < w.ends_at \
            and (org_id is None or w.organization_id == org_id):
        return w
    if org_id is None:
        return None
    for w in AlertMaintenanceWindow.objects.filter(organization_id=org_id, is_cancelled=False, starts_at__lte=now,
                                                   ends_at__gt=now, device__isnull=True, site_name=''):
        cats = w.categories or []
        if not cats or 'threat_intel' in cats:
            return w
    return None


def resolve_recipients(spec, org_id, now):
    """Users for a recipient list (user ids and "on_call") who may see the
    customer (MSP-wide alerts: only users who see every customer)."""
    from django.contrib.auth import get_user_model
    ids = {int(x) for x in spec or () if str(x).isdigit()}
    if 'on_call' in (spec or ()):
        from psa.routing.models import OnCallShift
        ids |= set(OnCallShift.objects.filter(starts_at__lte=now, ends_at__gt=now).values_list('user_id', flat=True))
    out = []
    for u in get_user_model().objects.filter(pk__in=ids, is_active=True):
        if not (u.is_superuser or access.is_msp_staff(u)):
            continue
        if org_id is None:
            if access.org_ids(u, VIEW_PERM) is None:
                out.append(u)
        elif access.has_perm(u, org_id, VIEW_PERM):
            out.append(u)
    return out


def _link():
    try:
        return reverse('threat_exposure:ti_alerts')
    except Exception:  # noqa: BLE001
        return ''


def _project(event):
    from events.models import SOURCE_THREAT_INTEL
    from events.queue import enqueue
    enqueue(SOURCE_THREAT_INTEL, event.pk)


def deliver(event, rule, now, recipients_spec=None, log_prefix=''):
    """Send one alert on the rule's channels; returns True when any channel worked."""
    users = resolve_recipients(rule.recipients if recipients_spec is None else recipients_spec,
                               event.organization_id, now)
    attempted, log, any_ok = list(event.channels_attempted or []), list(event.delivery_log or []), False
    link = _link()
    from ..models import IntelAlertChannel
    for key in rule.channels or ():
        entry = {'at': now.isoformat(), 'channel': f'{log_prefix}{key}'}
        try:
            if key == 'bell':
                entry.update(ok=True, detail=f'{len(users)} recipient(s) see it in the bell')
            elif key == 'email':
                sent, held = channels.send_email(event, users, link)
                entry.update(ok=bool(sent or held) or not users, detail=f'{sent} sent, {held} held for digests')
            elif key == 'push':
                queued, reached = channels.send_push(event, users, link)
                entry.update(ok=bool(queued) or not users,
                             detail=f'{queued} device(s) queued for {reached} of {len(users)} recipient(s)')
            elif key == 'sms':
                sent, failed, skipped = channels.send_sms(event, users)
                entry.update(ok=bool(sent) or (not users and channels.sms_enabled()),
                             detail=(f'{sent} sent, {failed} failed, {skipped} without a phone'
                                     if channels.sms_enabled() else 'SMS is off in Settings: nothing sent'))
            elif key == 'webhook':
                n = channels.send_webhook(event)
                entry.update(ok=n is None or n > 0, detail='MSP-wide: no customer webhook' if n is None
                             else f'{n} webhook(s) delivered')
            elif key.startswith('channel:') and key[8:].isdigit():
                ch = IntelAlertChannel.objects.filter(pk=int(key[8:]), enabled=True).first()
                if ch is None:
                    entry.update(ok=False, detail='channel removed or disabled')
                else:
                    ok, detail = channels.send_channel(ch, event, link)
                    entry.update(ok=ok, detail=f'{ch.name}: {detail}')
            else:
                entry.update(ok=False, detail='unknown channel')
        except Exception as exc:  # noqa: BLE001 - one failing channel never stops the others
            entry.update(ok=False, detail=type(exc).__name__)
        any_ok = any_ok or entry['ok']
        attempted.append(entry['channel'])
        log.append(entry)
    event.channels_attempted = attempted[-50:]
    event.delivery_log = log[-100:]
    return any_ok or not rule.channels


# --- the run -----------------------------------------------------------------------------------------------------

def evaluate_rule(rule, now):
    fn = EVALUATORS.get(rule.condition_key)
    if fn is None:
        return []
    org_ids = None if rule.organization_id is None else {rule.organization_id}
    cands = fn(rule, org_ids, now)
    if rule.organization_id is not None:
        cands = [c for c in cands if c['org_id'] == rule.organization_id]
    floor = SEVERITY_RANK.get(rule.min_severity, 2)
    return [c for c in cands if SEVERITY_RANK.get('emergency' if c['emergency'] else c['severity'], 4) <= floor]


def active_suppressions(now):
    """119.17: suppression rules in force at `now` (one query per run)."""
    from ..models import IntelAlertSuppression
    return list(IntelAlertSuppression.objects.filter(ended_at__isnull=True, expires_at__gt=now)[:500])


def _suppressed_by(rule, cand, suppressions):
    for s in suppressions:
        if s.matches(rule, cand):
            return s
    return None


def _emit(rule, cand, now, stats, suppressions=None):
    from ..models import IntelAlertEvent, IntelAlertSuppression
    dedup = f'r{rule.pk}:{cand["key"]}'[:200]
    last = IntelAlertEvent.objects.filter(dedup_key=dedup).order_by('-created_at', '-pk').first()
    if last is not None:
        if last.state in OPEN_STATES or last.state == 'suppressed' and last.created_at > now - timedelta(
                minutes=rule.cooldown_minutes):
            IntelAlertEvent.objects.filter(pk=last.pk).update(occurrences=last.occurrences + 1, last_seen_at=now)
            stats['repeats'] += 1
            return None
        if last.state == 'acknowledged' and (last.acknowledged_at or last.created_at) > now - timedelta(
                minutes=rule.cooldown_minutes):
            stats['cooldown'] += 1
            return None
    ev = IntelAlertEvent(rule=rule, organization_id=cand['org_id'], threat_id=cand['threat_id'],
                         match_id=cand['match_id'], dedup_key=dedup, severity=cand['severity'],
                         is_emergency=cand['emergency'], title=cand['title'], detail=cand['detail'],
                         last_seen_at=now)
    supp = _suppressed_by(rule, cand, active_suppressions(now) if suppressions is None else suppressions)
    window = None if supp is not None else _maintenance(rule, cand['org_id'], now)
    if supp is not None:
        ev.state = 'suppressed'
        ev.delivery_log = [{'at': now.isoformat(), 'channel': '', 'ok': True,
                            'detail': f'suppressed by suppression rule {supp.pk} until {supp.expires_at.isoformat()}'}]
        ev.save()
        IntelAlertSuppression.objects.filter(pk=supp.pk).update(
            suppressed_count=supp.suppressed_count + 1, last_suppressed_at=now)
        supp.suppressed_count += 1
        stats['suppressed'] += 1
    elif window is not None:
        ev.state = 'suppressed'
        ev.delivery_log = [{'at': now.isoformat(), 'channel': '', 'ok': True,
                            'detail': f'suppressed by maintenance window {window.pk}'}]
        ev.save()
        stats['suppressed'] += 1
    elif _in_quiet_hours(rule, now) and not (ev.is_emergency and rule.emergency_override
                                             and access.intel_feature_enabled(EMERGENCY_SWITCH)):
        ev.state = 'held'
        ev.save()
        stats['held'] += 1
    else:
        ev.save()
        ok = deliver(ev, rule, now)
        ev.state, ev.sent_at = ('sent', now) if ok else ('failed', None)
        ev.save(update_fields=['state', 'sent_at', 'channels_attempted', 'delivery_log'])
        stats['sent' if ok else 'failed'] += 1
    _project(ev)
    return ev


def _release_held(now, stats):
    from ..models import IntelAlertEvent
    for ev in IntelAlertEvent.objects.filter(state='held', rule__isnull=False).select_related('rule',
                                                                                              'organization')[:RUN_CAP]:
        if ev.rule.enabled and not _in_quiet_hours(ev.rule, now):
            ok = deliver(ev, ev.rule, now)
            ev.state, ev.sent_at = ('sent', now) if ok else ('failed', None)
            ev.save(update_fields=['state', 'sent_at', 'channels_attempted', 'delivery_log'])
            stats['released'] += 1
            _project(ev)


def _escalate(now, stats):
    from ..models import IntelAlertEvent
    qs = (IntelAlertEvent.objects.filter(state__in=('sent', 'failed'), rule__enabled=True,
                                         rule__escalate_after_minutes__isnull=False,
                                         escalation_level__lt=MAX_ESCALATIONS)
          .select_related('rule', 'organization'))
    for ev in qs[:RUN_CAP]:
        since = ev.escalated_at or ev.sent_at or ev.created_at
        if since > now - timedelta(minutes=ev.rule.escalate_after_minutes):
            continue
        deliver(ev, ev.rule, now, recipients_spec=ev.rule.escalate_to or ['on_call'],
                log_prefix=f'escalation {ev.escalation_level + 1}: ')
        ev.escalation_level += 1
        ev.escalated_at = now
        ev.save(update_fields=['escalation_level', 'escalated_at', 'channels_attempted', 'delivery_log'])
        stats['escalated'] += 1
        _project(ev)


def run(write=lambda m: None, now=None, **_options):
    """The ti_alerts task: evaluate every enabled rule, release held alerts, escalate."""
    from ..models import IntelAlertRule
    now = now or timezone.now()
    stats = defaultdict(int)
    budget = RUN_CAP
    suppressions = active_suppressions(now)
    for rule in IntelAlertRule.objects.filter(enabled=True).select_related('maintenance_window'):
        try:
            cands = evaluate_rule(rule, now)
        except Exception as exc:  # noqa: BLE001 - one broken rule never stops the others
            write(f'rule {rule.pk} failed: {type(exc).__name__}')
            stats['rule_errors'] += 1
            continue
        cands.sort(key=lambda c: (SEVERITY_RANK.get('emergency' if c['emergency'] else c['severity'], 4), c['key']))
        cap = max(min(rule.max_alerts_per_run or 1, budget), 0)
        created = 0
        overflow = []
        for c in cands:
            if created >= cap:
                overflow.append(c)
                continue
            with transaction.atomic():
                if _emit(rule, c, now, stats, suppressions) is not None:
                    created += 1
        budget -= created
        if overflow:
            stats['storm'] += len(overflow)
            stamp = timezone.localtime(now).strftime('%Y%m%d%H')
            customers = len({c['org_id'] for c in overflow if c['org_id']})
            with transaction.atomic():
                _emit(rule, _cand(f'storm:{stamp}', rule.organization_id, 'medium',
                                  f'{len(overflow)} more alerts from "{rule.name}" were combined',
                                  f'The rule produced more than {cap} new alerts in one run (alert-storm guard). '
                                  f'{len(overflow)} were combined here'
                                  + (f' across {customers} customer(s).' if customers else '.')
                                  + ' Review the affected customers in the threat intelligence pages.'), now, stats,
                      suppressions)
    _release_held(now, stats)
    _escalate(now, stats)
    msg = 'intelligence alerts: ' + (', '.join(f'{k} {v}' for k, v in sorted(stats.items())) or 'nothing new')
    write(msg)
    return msg


def run_task(write, **options):
    """ti_alerts runner (jobs.TI_RUNNERS): alerts need "Notification rules" (checked by the job)."""
    return run(write, **options)


# --- acknowledgement ---------------------------------------------------------------------------------------------

def can_see(user, event):
    if event.organization_id is None:
        return access.org_ids(user, VIEW_PERM) is None
    return access.has_perm(user, event.organization_id, VIEW_PERM)


def acknowledge(event, user, note=''):
    from ..models import IntelAlertEvent
    if not can_see(user, event):
        raise PermissionDenied('You may not see this alert.')
    with transaction.atomic():
        ev = IntelAlertEvent.objects.select_for_update().get(pk=event.pk)
        if ev.state == 'acknowledged':
            return ev
        if ev.state not in OPEN_STATES:
            raise ValidationError('Only an open alert can be acknowledged.')
        before = ev.state
        ev.state, ev.acknowledged_at, ev.acknowledged_by = 'acknowledged', timezone.now(), user
        log = list(ev.delivery_log or [])
        log.append({'at': ev.acknowledged_at.isoformat(), 'channel': '', 'ok': True,
                    'detail': 'acknowledged' + (f': {note.strip()[:300]}' if note.strip() else '')})
        ev.delivery_log = log[-100:]
        ev.save(update_fields=['state', 'acknowledged_at', 'acknowledged_by', 'delivery_log'])
        audit.record(user, 'update', ev, f'Intelligence alert acknowledged: {ev.title}'[:500],
                     event='threat_intel_alert_ack', organization=ev.organization,
                     changes=audit.diff({'state': before}, {'state': 'acknowledged'}),
                     extra={'note': note.strip()[:500]})
    _project(ev)
    return ev


def visible_events(user):
    from ..models import IntelAlertEvent
    allowed = access.org_ids(user, VIEW_PERM)
    qs = IntelAlertEvent.objects.all()
    if allowed is None:
        return qs
    return qs.filter(organization_id__in=allowed)


def bell_count(user):
    """Open alerts the user may see (core.notifications source); None while switched off."""
    if not (getattr(user, 'is_superuser', False) or access.is_msp_staff(user)) or not enabled():
        return None
    return visible_events(user).filter(state__in=OPEN_STATES).count()


# --- 119.17 suppression rules -------------------------------------------------------------------------------------

def create_suppression(user, *, name, reason, expires_at, rule=None, condition_key='', organization=None,
                       threat=None, request=None):
    from ..models import IntelAlertSuppression
    now = timezone.now()
    if not (reason or '').strip():
        raise ValidationError('A suppression needs a reason.')
    if expires_at is None or expires_at <= now:
        raise ValidationError('The end must be in the future.')
    if expires_at > now + timedelta(days=MAX_SUPPRESSION_DAYS):
        raise ValidationError(f'A suppression ends within {MAX_SUPPRESSION_DAYS} days; create a new one after.')
    if condition_key and condition_key not in CONDITIONS:
        raise ValidationError('Unknown condition.')
    s = IntelAlertSuppression.objects.create(
        name=(name or '').strip()[:160] or 'Suppression', reason=reason.strip()[:4000], expires_at=expires_at,
        rule=rule, condition_key=condition_key or '', organization=organization, threat=threat, created_by=user)
    audit.record(user, 'create', s, f'Intelligence alert suppression created: {s.name}', organization=organization,
                 event='threat_intel_alert_suppression', request=request,
                 extra={'rule_id': s.rule_id, 'condition': s.condition_key, 'threat_id': s.threat_id,
                        'expires_at': s.expires_at.isoformat(), 'reason': s.reason[:500]})
    return s


def end_suppression(suppression, user, request=None):
    from ..models import IntelAlertSuppression
    with transaction.atomic():
        s = IntelAlertSuppression.objects.select_for_update().get(pk=suppression.pk)
        if s.ended_at is not None:
            return s
        s.ended_at, s.ended_by = timezone.now(), user
        s.save(update_fields=['ended_at', 'ended_by'])
        audit.record(user, 'update', s, f'Intelligence alert suppression ended: {s.name}',
                     organization=s.organization, event='threat_intel_alert_suppression', request=request,
                     extra={'ended_early': s.expires_at > s.ended_at})
    return s
