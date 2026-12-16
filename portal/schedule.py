"""Today's schedule for customer users (Phase 152.9, customer and portal users).

The one source of what a customer user may see of the MSP's schedule, used by
the portal home (portal.views.ticket_list) and by the dashboard's "Today's
schedule" widget for customer users (core.dashboard_ops.build_schedule).
Only what the portal already shows a customer:

* Ticket appointments and onsite visits (psa.TicketAppointment, scheduled
  only) on tickets the user may see: shared with the client
  (``client_can_view``), in their own organization, and only their own tickets
  unless their portal role sees the organization's
  (psa.visibility.customer_ticket_q, the portal ticket list's rule). The
  appointment's dispatch notes and the technician's name are never shown: the
  portal shows customers no assignee.
* Planned maintenance published on the status page the portal shows the
  customer (statuspage.StatusPage.for_portal_user), only for a user who may
  open that page.

Never: internal scheduled tasks, alert-routing maintenance windows (internal
alert suppression), SLA deadlines (the portal shows no SLA targets), other
customers, internal notes or technician calendars.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from django.utils import timezone

ROWS = 3
MAX_ROWS = 20
SOURCE_LIMIT = 60
NEXT_DAYS = 14
SCOPE_LABELS = {'mine': 'Mine', 'all': 'Everyone'}


def offered_scopes(memberships):
    """('mine', 'all') when one of the memberships sees the organization's
    tickets (portal_tickets_view_org), else ('mine',): no toggle."""
    from psa.visibility import portal_sees_org_tickets
    if any(portal_sees_org_tickets(m) for m in memberships):
        return ('mine', 'all')
    return ('mine',)


def pick_scope(memberships, wanted):
    offered = offered_scopes(memberships)
    if wanted in offered:
        return wanted, offered
    return ('all' if 'all' in offered else 'mine'), offered


def items(user, memberships, tickets, *, scope, start, end, now, ticket_url, maintenance_orgs=(),
          maintenance_url=''):
    """Customer-visible scheduled items overlapping [start, end) that have not
    ended, cancelled ones excluded, sorted by time.

    `tickets` is the caller's own scoped ticket queryset (the portal's or the
    dashboard's); the customer rule is applied again here, whatever is
    passed. `ticket_url(ticket_number)` builds the link. `maintenance_orgs`:
    the organizations whose portal status page this user may open."""
    from psa.models import TicketAppointment
    from psa.visibility import customer_ticket_q, own_tickets_q

    out = []
    org_ids = sorted({m.organization_id for m in memberships})
    if org_ids:
        visible = tickets.filter(customer_ticket_q(user, memberships), organization_id__in=org_ids)
        if scope == 'mine':
            visible = visible.filter(own_tickets_q(user))
        appts = (TicketAppointment.objects
                 .filter(status=TicketAppointment.STATUS_SCHEDULED, start__lt=end, end__gt=max(start, now),
                         organization_id__in=org_ids, ticket__in=visible.values('pk'))
                 .select_related('ticket', 'organization', 'site')
                 .order_by('start', 'pk'))
        for a in appts[:SOURCE_LIMIT]:
            onsite = a.mode == 'onsite'
            out.append({
                'kind': 'visit' if onsite else 'appointment', 'deadline': False,
                'start': a.start, 'end': a.end,
                'title': a.ticket.subject, 'number': a.ticket.ticket_number,
                'label': 'Onsite visit' if onsite else 'Remote appointment',
                'customer': a.organization.name,
                'where': a.site.name if (onsite and a.site_id) else '',
                'who': '',
                'icon': 'fa-location-dot' if onsite else 'fa-headset',
                'url': ticket_url(a.ticket.ticket_number),
            })
    if maintenance_orgs:
        from statuspage.models import MaintenanceWindow, StatusPage
        pages = {}
        for org in maintenance_orgs:
            page = StatusPage.for_portal_user(org)
            if page is not None:
                pages.setdefault(page.pk, org)
        if pages:
            wins = (MaintenanceWindow.objects
                    .filter(page_id__in=list(pages), is_cancelled=False, starts_at__lt=end,
                            ends_at__gt=max(start, now))
                    .prefetch_related('services').order_by('starts_at', 'pk'))
            for w in wins[:SOURCE_LIMIT]:
                names = [s.display_name for s in w.services.all()]
                out.append({
                    'kind': 'maintenance', 'deadline': False, 'start': w.starts_at, 'end': w.ends_at,
                    'title': w.title, 'number': '', 'label': 'Planned maintenance',
                    'customer': pages[w.page_id].name,
                    'where': ', '.join(names) if names else 'All services', 'who': '',
                    'icon': 'fa-screwdriver-wrench', 'url': maintenance_url,
                })
    out.sort(key=lambda i: (i['start'], i['title']))
    return out


def row(item, tz, now, with_day=False):
    """An item with its times in the viewer's timezone (formatted here: the
    template's date filter would convert back to the server's timezone)."""
    start = item['start'].astimezone(tz)
    end = item['end'].astimezone(tz) if item.get('end') else None
    in_progress = bool(end and item['start'] <= now < item['end'])
    return dict(item, start_local=start, end_local=end, in_progress=in_progress, with_day=with_day,
                start_hm=start.strftime('%H:%M'), end_hm=end.strftime('%H:%M') if end else '',
                day_label=start.strftime('%a %-d %b'), iso=start.isoformat())


def build(user, memberships, tickets, *, scope, offered, ticket_url, maintenance_orgs=(),
          maintenance_url='', limit=ROWS):
    """Today's schedule in the user's own timezone (UserProfile.timezone):
    what is still to come today, earliest first; with nothing left today, the
    next item within two weeks."""
    from resourcing.shifts import user_tz
    tz = user_tz(user)
    now = timezone.now()
    local_now = now.astimezone(tz)
    day_start = datetime.combine(local_now.date(), time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    kw = dict(scope=scope, now=now, ticket_url=ticket_url, maintenance_orgs=maintenance_orgs,
              maintenance_url=maintenance_url)
    today = items(user, memberships, tickets, start=day_start, end=day_end, **kw)
    rows = [row(i, tz, now) for i in today[:limit]]
    nxt = None
    if not today:
        later = items(user, memberships, tickets, start=day_end, end=day_end + timedelta(days=NEXT_DAYS), **kw)
        if later:
            nxt = row(later[0], tz, now, with_day=True)
    return {
        'rows': rows, 'total': len(today), 'more': max(0, len(today) - limit),
        'next': nxt, 'scope': scope,
        'scopes': [{'key': k, 'label': SCOPE_LABELS[k], 'current': k == scope} for k in offered]
        if len(offered) > 1 else [],
        'tz_name': str(getattr(tz, 'key', tz)),
        'today': local_now.date(),
        'today_label': local_now.strftime('%A %-d %B'),
        'calendar_url': '',
        'customer_view': True,
    }
