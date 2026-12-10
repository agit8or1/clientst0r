"""Template helpers for the per-provider configuration screens."""
from django import template

register = template.Library()


@register.filter
def lookup(mapping, key):
    """``{{ field_labels|lookup:name }}`` — a dict value by variable key ('' if absent)."""
    try:
        return mapping.get(key, '') if mapping else ''
    except AttributeError:
        return ''


@register.filter
def bound_field(form, name):
    """``{{ form|bound_field:name }}`` — the form's bound field, or None."""
    try:
        return form[name]
    except KeyError:
        return None
