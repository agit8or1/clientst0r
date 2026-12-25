"""Maintenance window preview (88.2): what a window would suppress, before it
is saved. Dry run only — reads, never writes.

It answers with the same matching the alert policy uses at intake
(`alert_policy.maintenance_for`: customer, site name, device, categories),
so the preview cannot drift from what the window really does:

* suppressed     the customer's RMM devices the window matches, their
                 linked assets, the alert categories, and whether the alert
                 policy is on at all (in legacy mode nothing is suppressed);
* not suppressed what keeps alerting during the window — website monitors
                 of the customer (at the site, or at no site) — and the recurring ticket
                 schedules that run in it;
* dependent      what depends on the matched assets (psa.routing.impact),
                 so a technician sees the knock-on effect of the work.
"""
from __future__ import annotations

from django.db.models import Q

from .impact import impact
from .models import ALERT_CATEGORY_CHOICES, AlertPolicySettings

MAX_ROWS = 100


def _devices(org, site_name, device):
    # The device rows the window's own FK points at; read only (routing never
    # imports the integrations app: tests.SafetyTests).
    from .models import AlertMaintenanceWindow
    device_model = AlertMaintenanceWindow._meta.get_field('device').related_model
    qs = device_model.objects.filter(organization=org).select_related('linked_asset', 'connection')
    if device is not None:
        qs = qs.filter(pk=device.pk)
    if site_name:
        qs = qs.filter(site_name__iexact=site_name.strip())
    return qs.order_by('device_name')


def _monitors(org, site_name):
    from monitoring.models import WebsiteMonitor
    qs = WebsiteMonitor.objects.filter(organization=org, is_enabled=True)
    if site_name:
        # At that site, or not tied to any site.
        qs = qs.filter(Q(site__name__iexact=site_name.strip()) | Q(site__isnull=True))
    return qs.order_by('name')


def _schedules(org, starts, ends):
    from psa.models import RecurringTicketSchedule
    return (RecurringTicketSchedule.objects.filter(client_org=org, is_active=True, next_run_at__gte=starts,
                                                   next_run_at__lt=ends).order_by('next_run_at'))


def _assets(org, devices):
    """Linked assets of the matched devices that belong to this customer."""
    seen, out = set(), []
    for d in devices:
        a = d.linked_asset
        if a is None or a.organization_id != org.pk or a.pk in seen:
            continue
        if d.link_status in (d.LINK_REVIEW, d.LINK_UNLINKED):
            continue
        seen.add(a.pk)
        out.append(a)
    return out


def preview(org, *, site_name='', categories=(), starts, ends, device=None) -> dict:
    s = AlertPolicySettings.load()
    labels = dict(ALERT_CATEGORY_CHOICES)
    dev_qs = _devices(org, site_name, device)
    dev_total = dev_qs.count()
    devices = list(dev_qs[:MAX_ROWS])
    assets = _assets(org, devices)
    deps = impact(org, [('asset', a.pk) for a in assets], depth=s.dependency_depth) if assets else None
    mon_qs, sch_qs = _monitors(org, site_name), _schedules(org, starts, ends)
    return {
        'policy_on': s.mode == 'policy',
        'rmm_sync_covered': s.include_rmm_sync,
        'customer': org,
        'site_name': site_name,
        'starts_at': starts, 'ends_at': ends,
        'categories': [labels.get(c, c) for c in categories] or ['Every alert category'],
        'devices': devices, 'device_total': dev_total, 'devices_truncated': dev_total > len(devices),
        'assets': assets,
        'monitors': list(mon_qs[:MAX_ROWS]), 'monitor_total': mon_qs.count(),
        'schedules': list(sch_qs[:MAX_ROWS]), 'schedule_total': sch_qs.count(),
        'dependent': deps,
    }
