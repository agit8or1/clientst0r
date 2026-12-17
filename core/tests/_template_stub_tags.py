"""Template builtins for core.tests.test_template_pairs (Phase 153.61).

Overrides {% url %} so a page template renders with representative context
objects that need not exist in the database: the tag prints the URL name and
its arguments instead of reversing them. {% url ... as var %} still assigns.
"""
from django import template
from django.template.defaulttags import URLNode

register = template.Library()


class _StubURLNode(URLNode):
    def render(self, context):
        args = [str(a.resolve(context)) for a in self.args]
        kwargs = {k: str(v.resolve(context)) for k, v in self.kwargs.items()}
        url = '/__url__/%s/%s/%s' % (self.view_name.resolve(context), '/'.join(args),
                                      ','.join('%s=%s' % kv for kv in sorted(kwargs.items())))
        if self.asvar:
            context[self.asvar] = url
            return ''
        return url


@register.tag
def url(parser, token):
    node = template.defaulttags.url(parser, token)
    return _StubURLNode(node.view_name, node.args, node.kwargs, node.asvar)
