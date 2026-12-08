"""116.23: profile templates and custom sections, configured without code.

Fields of a custom section are written one per line on its settings page:

    name | Label | type | required | choices: A; B; C | show if: other_field = value | help: text

* ``name``   lowercase letters, digits and underscores, unique in the section;
* ``type``   text, textarea, number, date, boolean, choice, url, email or
             credential (a reference to one of the customer's vault entries —
             only its title is ever shown, never a username or secret);
* ``required`` (optional) the field must be filled — when it is shown;
* ``choices:`` the options of a choice field;
* ``show if:`` a conditional field, shown (and validated) only while another
             field of the section has that value (yes / no for a boolean);
* ``help:``  the text under the field.

A custom section applies to a customer when it is marked for every customer
or the customer's profile template includes it. Its records are read with the
section's view permission and changed with its edit permission at the
customer (plus MSP staff and the customer's reach, customer360.access).
"""
from __future__ import annotations

import re

from django import forms

from . import access

FIELD_TYPES = ('text', 'textarea', 'number', 'date', 'boolean', 'choice', 'url', 'email', 'credential')
_NAME_RE = re.compile(r'^[a-z][a-z0-9_]{0,39}$')
MAX_FIELDS = 40


class FieldSpecError(ValueError):
    pass


def parse_fields(text):
    """The field list of a section from its text form (see module doc)."""
    fields, seen = [], set()
    for lineno, line in enumerate((text or '').splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = [p.strip() for p in line.split('|')]
        if len(parts) < 3:
            raise FieldSpecError(f'Line {lineno}: write at least "name | Label | type".')
        name, label, ftype = parts[0].lower(), parts[1], parts[2].lower()
        if not _NAME_RE.match(name):
            raise FieldSpecError(f'Line {lineno}: the name "{parts[0]}" may only use lowercase letters, digits and '
                                 f'underscores, starting with a letter.')
        if name in seen:
            raise FieldSpecError(f'Line {lineno}: "{name}" is used twice.')
        if ftype not in FIELD_TYPES:
            raise FieldSpecError(f'Line {lineno}: unknown type "{parts[2]}"; use one of {", ".join(FIELD_TYPES)}.')
        spec = {'name': name, 'label': label[:120] or name, 'type': ftype, 'required': False, 'choices': [],
                'help': '', 'show_if': None}
        for opt in parts[3:]:
            low = opt.lower()
            if low == 'required':
                spec['required'] = True
            elif low.startswith('choices:'):
                spec['choices'] = [c.strip()[:120] for c in opt.split(':', 1)[1].split(';') if c.strip()]
            elif low.startswith('show if:'):
                cond = opt.split(':', 1)[1]
                if '=' not in cond:
                    raise FieldSpecError(f'Line {lineno}: write "show if: field = value".')
                other, value = (c.strip() for c in cond.split('=', 1))
                spec['show_if'] = {'field': other.lower(), 'equals': value}
            elif low.startswith('help:'):
                spec['help'] = opt.split(':', 1)[1].strip()[:300]
            elif opt:
                raise FieldSpecError(f'Line {lineno}: did not understand "{opt}".')
        if ftype == 'choice' and not spec['choices']:
            raise FieldSpecError(f'Line {lineno}: a choice field needs "choices: A; B".')
        seen.add(name)
        fields.append(spec)
    if not fields:
        raise FieldSpecError('Give the section at least one field.')
    if len(fields) > MAX_FIELDS:
        raise FieldSpecError(f'A section can have at most {MAX_FIELDS} fields.')
    names = {f['name'] for f in fields}
    for f in fields:
        cond = f['show_if']
        if cond and (cond['field'] not in names or cond['field'] == f['name']):
            raise FieldSpecError(f'"{f["name"]}" depends on "{cond["field"]}", which is not another field of '
                                 f'this section.')
    return fields


def fields_to_text(fields):
    lines = []
    for f in fields or []:
        parts = [f['name'], f['label'], f['type']]
        if f.get('required'):
            parts.append('required')
        if f.get('choices'):
            parts.append('choices: ' + '; '.join(f['choices']))
        if f.get('show_if'):
            parts.append(f'show if: {f["show_if"]["field"]} = {f["show_if"]["equals"]}')
        if f.get('help'):
            parts.append('help: ' + f['help'])
        lines.append(' | '.join(parts))
    return '\n'.join(lines)


# -- which sections apply ---------------------------------------------------------------

def _memo(request):
    if request is None:
        return None
    memo = getattr(request, '_c360_custom_memo', None)
    if memo is None:
        memo = {}
        try:
            request._c360_custom_memo = memo
        except AttributeError:
            return None
    return memo


def customer_template(org, request=None):
    """The customer's active profile template or None (memoized per request)."""
    from .models import CustomerTemplate
    memo = _memo(request)
    key = ('template', org.pk)
    if memo is not None and key in memo:
        return memo[key]
    ct = CustomerTemplate.objects.select_related('template').filter(organization=org).first()
    template = ct.template if ct and ct.template.is_active else None
    if memo is not None:
        memo[key] = template
    return template


def applicable_sections(org, request=None):
    from django.db.models import Q
    from .models import CustomSection
    memo = _memo(request)
    key = ('sections', org.pk)
    if memo is not None and key in memo:
        return memo[key]
    template = customer_template(org, request)
    q = Q(applies_to_all=True)
    if template is not None:
        q |= Q(templates=template)
    out = list(CustomSection.objects.filter(q, is_active=True).distinct().order_by('order', 'title'))
    if memo is not None:
        memo[key] = out
    return out


def readable_sections(request, org):
    return [s for s in applicable_sections(org, request) if access.can_edit(request, org, s.view_perm)]


def can_edit_section(request, org, section):
    return access.can_edit(request, org, section.view_perm) and access.can_edit(request, org, section.edit_perm)


def template_tucked(request, org, section_keys):
    """Customer 360 section keys kept under More because the customer's
    profile template does not list them (memoized per request)."""
    template = customer_template(org, request)
    wanted = set(template.sections or []) if template is not None else set()
    if not wanted:
        return set()
    return {k for k in section_keys if k not in wanted and k != 'custom'}


# -- forms ---------------------------------------------------------------------------

def _condition_met(spec, data):
    cond = spec.get('show_if')
    if not cond:
        return True
    value = data.get(cond['field'])
    wanted = (cond.get('equals') or '').strip().lower()
    if isinstance(value, bool):
        return value == (wanted in ('yes', 'true', '1', 'on'))
    return str(value if value is not None else '').strip().lower() == wanted


def credential_choices(user, org):
    from .sites import credential_choices as choices
    return choices(user, org)


class RecordForm(forms.Form):
    def __init__(self, *args, section, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.section = section
        self.organization = organization
        self.user = user
        self.hidden_credentials = {}
        for spec in section.fields or []:
            name = spec['name']
            common = {'label': spec['label'], 'required': False, 'help_text': spec.get('help', '')}
            t = spec['type']
            if t == 'textarea':
                f = forms.CharField(max_length=5000, widget=forms.Textarea(attrs={'rows': 3}), **common)
            elif t == 'number':
                f = forms.DecimalField(max_digits=18, decimal_places=4, **common)
            elif t == 'date':
                f = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'), **common)
            elif t == 'boolean':
                f = forms.BooleanField(**common)
            elif t == 'choice':
                f = forms.ChoiceField(choices=[('', '—')] + [(c, c) for c in spec.get('choices', [])], **common)
            elif t == 'url':
                f = forms.URLField(max_length=500, assume_scheme='https', **common)
            elif t == 'email':
                f = forms.EmailField(max_length=254, **common)
            elif t == 'credential':
                f = forms.ModelChoiceField(queryset=credential_choices(user, organization), **common)
                f.label_from_instance = lambda p: p.title
            else:
                f = forms.CharField(max_length=500, **common)
            css = 'form-check-input' if t == 'boolean' else ('form-select' if t in ('choice', 'credential')
                                                              else 'form-control')
            f.widget.attrs['class'] = css
            if spec.get('show_if'):
                f.widget.attrs['data-c360-show-if'] = spec['show_if']['field']
                f.widget.attrs['data-c360-show-value'] = spec['show_if']['equals']
            self.fields[name] = f

    @classmethod
    def initial_from(cls, section, record, user, organization):
        """Initial values of `record`; a credential the user may not see is
        kept as it is and not offered."""
        data = dict(record.data or {}) if record is not None else {}
        hidden = {}
        visible = set(credential_choices(user, organization).values_list('pk', flat=True))
        for spec in section.fields or []:
            if spec['type'] == 'credential' and data.get(spec['name']):
                if data[spec['name']] not in visible:
                    hidden[spec['name']] = data.pop(spec['name'])
        return data, hidden

    def clean(self):
        cleaned = super().clean()
        out = {}
        for spec in self.section.fields or []:
            name = spec['name']
            if not _condition_met(spec, cleaned):
                continue      # a hidden conditional field keeps no value
            value = cleaned.get(name)
            if spec.get('required') and value in (None, '', False) and name not in self.hidden_credentials:
                self.add_error(name, 'This field is required.')
            out[name] = value
        self.values = out
        return cleaned

    def data_for_storage(self):
        stored = {}
        for spec in self.section.fields or []:
            name = spec['name']
            if name not in self.values:
                continue
            value = self.values[name]
            if spec['type'] == 'credential':
                value = getattr(value, 'pk', None) or self.hidden_credentials.get(name)
            elif spec['type'] == 'number' and value is not None:
                value = str(value.normalize()) if hasattr(value, 'normalize') else value
            elif spec['type'] == 'date' and value is not None:
                value = value.isoformat()
            if value in (None, ''):
                continue
            stored[name] = value
        for name, pk in self.hidden_credentials.items():
            stored.setdefault(name, pk)
        return stored


def display_rows(section, record, user, organization):
    """[{label, value}] of one record for the page. Credentials show their
    vault entry's title when the user may see it, "restricted" otherwise."""
    data = record.data or {}
    cred_ids = [data.get(s['name']) for s in section.fields or [] if s['type'] == 'credential' and data.get(s['name'])]
    titles = {}
    if cred_ids:
        titles = dict(credential_choices(user, organization).filter(pk__in=cred_ids).values_list('pk', 'title'))
    rows = []
    for spec in section.fields or []:
        if not _condition_met(spec, data) or spec['name'] not in data:
            continue
        value = data[spec['name']]
        if spec['type'] == 'credential':
            value = titles.get(value, 'Vault entry (restricted)')
        elif spec['type'] == 'boolean':
            value = 'Yes' if value else 'No'
        rows.append({'label': spec['label'], 'value': value, 'type': spec['type']})
    return rows

