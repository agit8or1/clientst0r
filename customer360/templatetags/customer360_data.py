"""116.28 / 116.29 / 116.23 / 116.26: the customer's Customer 360 data pages
navigation, showing only the pages this user may open."""
from django import template

register = template.Library()


def data_nav_flags(request, org):
    from customer360 import access, change_requests as cr, record_types
    manage = cr.may_manage_rules(request, org)
    can_import = any(all(access.can_edit(request, org, p) for p in rt.view_perms)
                     and access.can_edit(request, org, rt.edit_perm) for rt in record_types.writable())
    return {'manage': manage, 'can_import': can_import}


@register.inclusion_tag('customer360/governance/_nav.html', takes_context=True)
def c360_data_nav(context, organization, active=''):
    request = context['request']
    return {'organization': organization, 'active': active, **data_nav_flags(request, organization)}
