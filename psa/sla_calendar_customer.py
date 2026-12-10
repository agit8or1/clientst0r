"""A customer's SLA working-hours calendar (roadmap 93.1), chosen on the
customer's SLA page (accounts:organization_sla_overrides)."""
from __future__ import annotations


def _can_choose(request):
    user = request.user
    if user.is_superuser:
        return True
    try:
        from psa.visibility import is_msp_staff
        return bool(is_msp_staff(user))
    except Exception:  # noqa: BLE001
        return False


def calendar_context(request, org):
    """What the customer SLA page shows: the calendars, the customer's own
    choice and what applies without one."""
    from psa.models import CustomerSLACalendar, SLACalendar
    own = CustomerSLACalendar.objects.filter(organization=org).select_related('calendar').first()
    inherited, inherited_from = None, ''
    for anc in getattr(org, 'ancestors', []) or []:
        row = CustomerSLACalendar.objects.filter(organization=anc).select_related('calendar').first()
        if row is not None:
            inherited, inherited_from = row.calendar, f'parent customer "{anc.name}"'
            break
    if inherited is None:
        inherited = SLACalendar.objects.filter(is_default=True).first()
        inherited_from = 'install default' if inherited else ''
    return {
        'can_choose': _can_choose(request),
        'calendars': list(SLACalendar.objects.order_by('name')),
        'current': own.calendar if own else None,
        'inherited': inherited,
        'inherited_from': inherited_from,
    }


def save_customer_calendar(request, org, raw):
    """Set (or clear, for blank) the customer's calendar. Audited. Returns
    True when it changed."""
    from accounts.role_audit import record
    from psa.models import CustomerSLACalendar, SLACalendar
    row = CustomerSLACalendar.objects.filter(organization=org).select_related('calendar').first()
    before = row.calendar.name if row else None
    cal = SLACalendar.objects.filter(pk=int(raw)).first() if str(raw or '').isdigit() else None
    if (cal.pk if cal else None) == (row.calendar_id if row else None):
        return False
    if cal is None:
        row.delete()
    elif row is None:
        CustomerSLACalendar.objects.create(organization=org, calendar=cal, updated_by=request.user)
    else:
        row.calendar, row.updated_by = cal, request.user
        row.save(update_fields=['calendar', 'updated_by', 'updated_at'])
    record('organization.sla_calendar_changed', target_type='organization', target_id=org.pk,
           target_repr=org.name, organization=org, request=request,
           before={'sla_calendar': before}, after={'sla_calendar': cal.name if cal else None},
           description=f'SLA calendar of {org.name} changed')
    return True
