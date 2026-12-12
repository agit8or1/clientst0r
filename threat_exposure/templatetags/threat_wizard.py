"""Links to the assessment wizard (118.15) and the OPTIONAL AI page (118.26),
rendered only while they are switched on, so no link ever leads to a 404."""
from django import template
from django.urls import reverse
from django.utils.html import format_html, format_html_join

register = template.Library()


@register.simple_tag(takes_context=True)
def threat_wizard_links(context, org):
    from threat_exposure import access
    from threat_exposure.ai import core
    request = context.get('request')
    user = getattr(request, 'user', None)
    if org is None or user is None or not access.has_perm(user, org, 'threat_view_details'):
        return ''
    items = []
    if access.feature_enabled('wizard_enabled'):
        items.append((reverse('threat_exposure:wizard', args=[org.pk]), 'Assessment wizard'))
    if core.assistance_on():
        items.append((reverse('threat_exposure:ai', args=[org.pk]), 'AI assistance (optional)'))
    if not items:
        return ''
    return format_html('<li class="nav-item">{}</li>', format_html_join(
        '</li><li class="nav-item">', '<a class="nav-link" href="{}">{}</a>', items))
