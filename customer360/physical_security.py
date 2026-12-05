"""116.39 Physical security systems: access rules and read helpers.

Access (the section, the forms and the site sheet go through here):

* Customer 360 rules first (customer360.access): MSP staff only, the customer
  inside the user's reach. Customer users and customers outside reach get 404.
* Reading needs ``assets_view`` at the customer and changing ``assets_edit``,
  like the facility and infrastructure records (customer360.sites): these are
  customer documentation about the customer's buildings.
* Vault references (admin logins, alarm codes, the verbal passcode) are shown
  as the vault entry's title, linked to the vault, and only to users the vault
  allows (vault.permissions.visible_passwords); only non-secret columns are
  read. Others see that a reference exists and that they may not see it.

Query cost is fixed: one query per system kind, one per prefetched relation,
one for the alarm-code links and one for all vault titles — independent of how
many systems, doors and cameras the customer has.
"""
from __future__ import annotations

from django.db.models import Prefetch, Q

from customer360 import sites
from customer360 import verification as V

can_view = sites.can_view
can_edit = sites.can_edit
org_or_404 = sites.org_or_404
require_edit = sites.require_edit


def has_records(org) -> bool:
    """One query: does `org` have any physical security system?"""
    from core.models import Organization
    return Organization.objects.filter(pk=org.pk).filter(
        Q(access_control_systems__isnull=False) | Q(video_systems__isnull=False)
        | Q(alarm_systems__isnull=False)).exists()


def _vendor(prefix):
    return f'{prefix}__vendor'


def _access_qs(org, location=None):
    from assets.models import Asset, Contact
    from customer360.models import AccessControlSystem, AccessDoor
    doors = AccessDoor.objects.select_related('location', 'controller').order_by('name')
    qs = AccessControlSystem.objects.filter(organization=org)
    if location is not None:
        qs = qs.filter(Q(locations=location) | Q(doors__location=location)).distinct()
        doors = doors.filter(location=location)
    return (qs.select_related(_vendor('provider_account'), _vendor('installer_account'),
                              _vendor('monitoring_account'))
            .prefetch_related('locations',
                              Prefetch('controllers', queryset=Asset.objects.only(
                                  'id', 'name', 'asset_type', 'organization_id').order_by('name')),
                              Prefetch('authorized_contacts', queryset=Contact.objects.order_by(
                                  'last_name', 'first_name')),
                              Prefetch('doors', queryset=doors))
            .order_by('name'))


def _video_qs(org, location=None):
    from assets.models import Asset, Contact
    from customer360.models import Camera, VideoSurveillanceSystem
    cameras = Camera.objects.select_related('location', 'asset').order_by('name')
    qs = VideoSurveillanceSystem.objects.filter(organization=org)
    if location is not None:
        qs = qs.filter(Q(locations=location) | Q(cameras__location=location)).distinct()
        cameras = cameras.filter(location=location)
    contacts = Contact.objects.order_by('last_name', 'first_name')
    return (qs.select_related(_vendor('provider_account'), _vendor('installer_account'))
            .prefetch_related('locations',
                              Prefetch('recorders', queryset=Asset.objects.only(
                                  'id', 'name', 'asset_type', 'organization_id').order_by('name')),
                              Prefetch('viewers', queryset=contacts), Prefetch('exporters', queryset=contacts),
                              Prefetch('cameras', queryset=cameras))
            .order_by('name'))


def _alarm_qs(org, location=None):
    from assets.models import Contact
    from customer360.models import IntrusionAlarmSystem
    qs = IntrusionAlarmSystem.objects.filter(organization=org)
    if location is not None:
        qs = qs.filter(locations=location).distinct()
    return (qs.select_related(_vendor('monitoring_account'), _vendor('installer_account'), 'panel_asset')
            .prefetch_related('locations',
                              Prefetch('call_list', queryset=Contact.objects.order_by('last_name', 'first_name')))
            .order_by('name'))


def _vault_titles(user, org, ids):
    """{pk: title} of the referenced entries `user` may see (non-secret columns only)."""
    ids = {i for i in ids if i}
    if not ids:
        return {}
    refs, _hidden = sites.vault_references(user, org, list(ids))
    return {r['pk']: r['title'] for r in refs}


def _refs(ids, titles):
    shown = [{'pk': i, 'title': titles[i]} for i in ids if i in titles]
    shown.sort(key=lambda r: r['title'].lower())
    return shown, len([i for i in ids if i not in titles])


def overview(request, org, location=None):
    """Every physical security system of `org` (only those at `location` when
    given), each as {'obj', 'v', ...vault references}."""
    from customer360.models import IntrusionAlarmSystem
    access_rows = list(_access_qs(org, location))
    video_rows = list(_video_qs(org, location))
    alarm_rows = list(_alarm_qs(org, location))

    codes = {}
    if alarm_rows:
        through = IntrusionAlarmSystem.alarm_codes.through
        for alarm_id, pw_id in through.objects.filter(
                intrusionalarmsystem_id__in=[a.pk for a in alarm_rows]).values_list(
                'intrusionalarmsystem_id', 'password_id'):
            codes.setdefault(alarm_id, []).append(pw_id)
    ids = [r.admin_credential_id for r in access_rows + video_rows]
    ids += [a.passcode_id for a in alarm_rows]
    ids += [pk for lst in codes.values() for pk in lst]
    titles = _vault_titles(request.user, org, ids)

    infos = {}
    for rows in (access_rows, video_rows, alarm_rows):
        if rows:
            infos[rows[0]._meta.model] = V.verifications_for(rows)

    def info(obj):
        return infos.get(type(obj), {}).get(obj.pk)

    def one(pk):
        if not pk:
            return [], 0
        return _refs([pk], titles)

    access = []
    for s in access_rows:
        admin, admin_hidden = one(s.admin_credential_id)
        access.append({'obj': s, 'v': info(s), 'admin': admin, 'admin_hidden': admin_hidden})
    video = []
    for s in video_rows:
        admin, admin_hidden = one(s.admin_credential_id)
        video.append({'obj': s, 'v': info(s), 'admin': admin, 'admin_hidden': admin_hidden})
    alarms = []
    for a in alarm_rows:
        code_refs, code_hidden = _refs(codes.get(a.pk, []), titles)
        passcode, passcode_hidden = one(a.passcode_id)
        alarms.append({'obj': a, 'v': info(a), 'codes': code_refs, 'codes_hidden': code_hidden,
                       'passcode': passcode, 'passcode_hidden': passcode_hidden})
    return {
        'access': access,
        'video': video,
        'alarms': alarms,
        'retention_missing': sum(1 for s in video_rows if s.retention_missing),
        'counts': {
            'access': len(access_rows),
            'doors': sum(len(s.doors.all()) for s in access_rows),
            'video': len(video_rows),
            'cameras': sum(len(s.cameras.all()) for s in video_rows),
            'alarms': len(alarm_rows),
        },
    }


# -- section on the customer page ---------------------------------------------------

def section_visible(request, org):
    if not can_view(request, org):
        return False
    if can_edit(request, org):
        return True
    return has_records(org)


def section_context(request, org):
    data = overview(request, org)
    data.update({'can_edit': can_edit(request, org), 'return_to': request.get_full_path()})
    return data
