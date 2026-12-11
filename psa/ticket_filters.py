"""
One set of ticket filters (113.18) for the ticket list, saved queues and the
dispatch console, so the same words select the same tickets everywhere.

Parameters (URL query names; each may repeat, e.g. ``?client=3&client=7``):

  client    customer id(s)
  site      site (locations.Location) id(s)
  team      team id(s): an auth group; the ticket's owner is a member
  agroup    access group id(s) (tech_access.TechnicianGroup); the owner is a member
  assigned  owner: ``me``, ``unassigned`` or a user id
  status    status id(s)
  priority  priority id(s)
  sla       SLA state: breached, at_risk, forecast_risk, due_today, on_track,
            paused, no_sla

The SLA states are psa.my_work's buckets (sla_bucket_qs: the next deadline,
first response until one is made, then resolution; a paused status is
"paused") plus ``due_today`` (psa.my_work.due_today_q, the dashboard's "Due
today" figure) and ``forecast_risk`` (93.8, psa.sla_forecast: on track by
the two-hour window but the assignee's queued work ahead exceeds the working
time left). Every SLA state is about live work, so it also restricts to
open tickets.

Nothing here widens access: :func:`apply` only narrows a queryset the caller
has already scoped to the viewer (psa.views._scoped_ticket_qs, or the
dispatch console's tickets_view scope), so a filter, a saved view or a shared
queue never shows a ticket the viewer could not otherwise open. Unknown or
malformed values are dropped, so a bookmark never breaks a page.
"""
from __future__ import annotations

from django.db.models import Q

MULTI_INT = ('client', 'site', 'team', 'agroup', 'status', 'priority')
PARAMS = MULTI_INT + ('assigned', 'sla')
MAX_VALUES = 50

SLA_STATES = {
    'breached': 'Breached',
    'at_risk': 'At risk',
    'forecast_risk': 'Forecast at risk',
    'due_today': 'Due today',
    'on_track': 'On track',
    'paused': 'Paused',
    'no_sla': 'No SLA',
}
# Older dispatch-console bookmarks said "none" for "no due date".
SLA_ALIASES = {'none': 'no_sla'}


def clean_sla(value) -> str:
    value = SLA_ALIASES.get(value or '', value or '')
    return value if value in SLA_STATES else ''


def clean_assigned(value) -> str:
    value = (value or '').strip()
    if value in ('me', 'unassigned') or value.isdigit():
        return value
    return ''


def _ints(values):
    out = []
    for v in values:
        v = str(v).strip()
        if v.isdigit() and int(v) not in out:
            out.append(int(v))
    return out[:MAX_VALUES]


def parse(querydict) -> dict:
    """The shared filters from a QueryDict (or a plain dict of lists/strings)."""
    def getlist(key):
        if hasattr(querydict, 'getlist'):
            return querydict.getlist(key)
        v = querydict.get(key)
        if v is None:
            return []
        return v if isinstance(v, (list, tuple)) else [v]

    out = {k: _ints(getlist(k)) for k in MULTI_INT}
    assigned = getlist('assigned')
    out['assigned'] = clean_assigned(assigned[-1] if assigned else '')
    sla = getlist('sla')
    out['sla'] = clean_sla(sla[-1] if sla else '')
    return out


def is_empty(f: dict) -> bool:
    return not any(f.get(k) for k in PARAMS)


def sla_q(state: str, field: str = 'sla_due_at', now=None) -> Q:
    """Q for one SLA state over a queryset carrying the next deadline as
    ``field`` (psa.my_work.annotate_activity). Open tickets only."""
    from .my_work import due_today_q, open_q, sla_bucket_qs
    state = clean_sla(state)
    if not state:
        return Q()
    if state == 'due_today':
        return open_q() & due_today_q(field, now=now)
    if state == 'forecast_risk':
        # Computed in Python from the technicians' queues (one query); the
        # ids only ever narrow a queryset the caller has already scoped.
        from .sla_forecast import ids as forecast_ids
        return open_q() & Q(pk__in=forecast_ids(now=now))
    return open_q() & sla_bucket_qs(field, now=now)[state]


def owner_q(f: dict, user) -> Q:
    """Owner, team and access-group conditions (all on ``assigned_to``)."""
    q = Q()
    a = f.get('assigned') or ''
    if a == 'me':
        q &= Q(assigned_to=user)
    elif a == 'unassigned':
        q &= Q(assigned_to__isnull=True)
    elif a.isdigit():
        q &= Q(assigned_to_id=int(a))
    if f.get('team'):
        q &= Q(assigned_to__groups__id__in=f['team'])
    if f.get('agroup'):
        q &= Q(assigned_to__technician_groups__id__in=f['agroup'])
    return q


def apply(qs, f: dict, user, *, sla_field: str = 'sla_due_at'):
    """Narrow an already scoped Ticket queryset by the shared filters. An SLA
    state needs the deadline annotation: pass a queryset from
    psa.my_work.annotate_activity() (or one that has ``sla_field``)."""
    if f.get('client'):
        qs = qs.filter(organization_id__in=f['client'])
    if f.get('site'):
        qs = qs.filter(site_id__in=f['site'])
    if f.get('status'):
        qs = qs.filter(status_id__in=f['status'])
    if f.get('priority'):
        qs = qs.filter(priority_id__in=f['priority'])
    oq = owner_q(f, user)
    if oq:
        qs = qs.filter(oq)
    if f.get('team') or f.get('agroup'):
        qs = qs.distinct()
    if f.get('sla'):
        if sla_field == 'sla_due_at' and 'sla_due_at' not in getattr(qs.query, 'annotations', {}):
            from .my_work import annotate_activity
            qs = annotate_activity(qs)
        qs = qs.filter(sla_q(f['sla'], field=sla_field))
    return qs


def to_query(f: dict, *, keep=PARAMS) -> list:
    """(name, value) pairs for a URL, in PARAMS order."""
    pairs = []
    for k in PARAMS:
        if k not in keep:
            continue
        v = f.get(k)
        if isinstance(v, (list, tuple)):
            pairs.extend((k, str(x)) for x in v)
        elif v:
            pairs.append((k, str(v)))
    return pairs


CHOICES_TTL = 60  # seconds; option lists only (never rows or access)


def _cached(key, build):
    """Filter option lists change rarely; cache them briefly so the list page
    does not pay a query per menu on every load (page budget, 113.7)."""
    from django.core.cache import cache
    try:
        value = cache.get(key)
    except Exception:  # noqa: BLE001 — a cache outage only costs the queries
        value = None
    if value is None:
        value = build()
        try:
            cache.set(key, value, CHOICES_TTL)
        except Exception:  # noqa: BLE001
            pass
    return value


def owner_choices():
    from .visibility import msp_technicians
    return _cached('psa:tf:owners', lambda: [
        (u.pk, u.get_full_name() or u.username)
        for u in msp_technicians().only('id', 'username', 'first_name', 'last_name')[:300]])


def team_choices():
    from django.contrib.auth.models import Group
    return _cached('psa:tf:teams', lambda: list(Group.objects.order_by('name').values_list('id', 'name')[:200]))


def access_group_choices():
    def build():
        from tech_access.models import TechnicianGroup
        return list(TechnicianGroup.objects.order_by('name').values_list('id', 'name')[:200])
    return _cached('psa:tf:agroups', build)


def choices(request):
    """Options for the filters that are not on every page already: owners,
    teams and access groups (MSP staff only). The names are not secret to
    technicians; which tickets match is decided by the viewer's own scope."""
    from .visibility import is_msp_staff
    out = {'teams': [], 'access_groups': [], 'sites': [], 'owners': []}
    if not is_msp_staff(request.user):
        return out
    out['owners'] = owner_choices()
    out['teams'] = team_choices()
    out['access_groups'] = access_group_choices()
    return out


def site_choices(org_ids):
    """Sites for the site filter: those of the given customers (and shared ones)."""
    from locations.models import Location
    if not org_ids:
        return []
    return list(Location.objects.filter(Q(organization_id__in=list(org_ids)) | Q(organization__isnull=True))
                .order_by('name').values_list('id', 'name')[:300])


CHOICE_KEYS = ('psa:tf:owners', 'psa:tf:teams', 'psa:tf:agroups')


def clear_choice_cache(**kwargs):
    from django.core.cache import cache
    try:
        cache.delete_many(CHOICE_KEYS)
    except Exception:  # noqa: BLE001
        pass


def connect_signals():
    """Drop the cached option lists when people, teams or access groups
    change (this process at once; other workers within CHOICES_TTL)."""
    from django.contrib.auth.models import Group, User
    from django.db.models.signals import m2m_changed, post_delete, post_save
    from accounts.models import UserProfile
    from tech_access.models import TechnicianGroup
    for model in (User, UserProfile, Group, TechnicianGroup):
        post_save.connect(clear_choice_cache, sender=model, dispatch_uid=f'psa_tf_save_{model.__name__}')
        post_delete.connect(clear_choice_cache, sender=model, dispatch_uid=f'psa_tf_del_{model.__name__}')
    m2m_changed.connect(clear_choice_cache, sender=User.groups.through, dispatch_uid='psa_tf_m2m_groups')
    m2m_changed.connect(clear_choice_cache, sender=TechnicianGroup.members.through,
                        dispatch_uid='psa_tf_m2m_agroups')
