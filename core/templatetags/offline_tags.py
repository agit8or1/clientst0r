"""{% offline_meta %} — the offline state of this page for
static/js/offline_guard.js and static/js/field_mode.js (roadmap 21.1;
core/offline_pages.py). Values only, no user data: whether offline access is
on for this browser, the opaque keys, the retention period, a binding token
for items queued on this page, and the reconnect-check URL."""
from django import template
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag(takes_context=True)
def offline_meta(context):
    request = context.get('request')
    if request is None or not getattr(getattr(request, 'user', None), 'is_authenticated', False):
        return mark_safe('<meta name="clientst0r-offline" data-enabled="0" data-user-key="" '
                         'data-session-key="" data-page-key="anon" data-retention="0">')
    from core import offline_pages
    st = offline_pages.state(request)
    return format_html(
        '<meta name="clientst0r-offline" data-enabled="{}" data-reason="{}" data-user-key="{}" '
        'data-session-key="{}" data-page-key="{}" data-retention="{}" data-binding="{}" data-check-url="{}">',
        '1' if st.enabled else '0', st.reason, st.user_key, st.session_key if st.enabled else '',
        st.page_key if st.enabled else 'anon', st.retention_seconds, offline_pages.issue_binding(request),
        reverse('core:offline_check'))
