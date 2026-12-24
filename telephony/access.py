"""Who may see and do what (roadmap 99.4 / 99.6; customer isolation).

Built on the existing permission keys until dedicated telephony role keys
exist (planned, 99.12):

* manage connections and settings: ``integrations.ownership.can_manage_platform``
  (superuser or a global ``integrations_configure`` grant);
* see a call: MSP staff, and the call's customer is one where the user holds
  ``tickets_view`` org-wide (``orgs_with_perm``), or the call rang / was placed
  by the user. Calls with no customer are visible to their own technician and
  to users with every-customer reach only;
* customer names, contacts and tickets on a call are shown only for customers
  the user holds ``tickets_view`` for; otherwise "a customer you do not have
  access to".
"""
from django.db.models import Q

from accounts.permission_utils import is_msp_staff, orgs_with_perm

from .models import CallRecord, PhoneIndex

VIEW_PERM = 'tickets_view'


def is_staff(user):
    return bool(user and user.is_authenticated and user.is_active and (user.is_superuser or is_msp_staff(user)))


def can_manage(user):
    from integrations.ownership import can_manage_platform
    return bool(user and user.is_authenticated and can_manage_platform(user))


def allowed_orgs(user):
    """None = every customer; otherwise a set of organization ids."""
    return orgs_with_perm(user, VIEW_PERM)


def org_visible(org_id, allowed):
    return org_id is not None and (allowed is None or org_id in allowed)


def visible_calls(user):
    if not is_staff(user):
        return CallRecord.objects.none()
    allowed = allowed_orgs(user)
    qs = CallRecord.objects.select_related('client_org', 'contact', 'user', 'connection', 'ticket')
    if allowed is None:
        return qs
    return qs.filter(Q(client_org_id__in=allowed) | Q(user=user) | Q(requested_by=user))


def can_view_call(user, call):
    return visible_calls(user).filter(pk=call.pk).exists()


def candidates_for(user, call):
    """The match candidates this user may see, plus how many are hidden."""
    from assets.models import Contact
    from core.models import Organization
    allowed = allowed_orgs(user)
    shown, hidden = [], 0
    for c in call.match_candidates or []:
        if not org_visible(c.get('org'), allowed):
            hidden += 1
            continue
        if c.get('kind') == PhoneIndex.KIND_CONTACT:
            obj = Contact.objects.filter(pk=c.get('id'), organization_id=c.get('org')).select_related('organization').first()
            org = obj.organization if obj else None
        else:
            obj = org = Organization.objects.filter(pk=c.get('org')).first()
        if obj is not None:
            shown.append({'kind': c['kind'], 'id': obj.pk, 'org': org, 'label': str(obj)})
    return shown, hidden
